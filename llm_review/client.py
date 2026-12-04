"""LLM client abstraction.

Three implementations behind one interface:
- MockLLMClient: deterministic, offline. Lets the whole pipeline run and be
  demoed with zero API key and zero network. Use this for your deliverable.
- AnthropicLLMClient: real calls to Claude. Drop in when you have a key.
- OllamaLLMClient: real calls to a locally-running open-weight model (e.g.
  Qwen2.5-Coder) via Ollama. No API key, no internet.

The pipeline depends on the LLMClient protocol, not a concrete provider,
so nothing else changes when you switch -- including to a new provider
entirely (e.g. OpenAI): add a class here with the same complete() method.
"""
from __future__ import annotations

import json
import os
import sys
from functools import lru_cache
from typing import Protocol

from .types import Category

# Constrains Ollama's output to this shape via its `format` request field
# (JSON-Schema-based structured output / constrained decoding -- supported
# regardless of which model is loaded, since it's enforced by the decoding
# grammar, not the model's own training). The category enum is derived
# from Category directly so this can't silently drift from types.py.
# Matches the shape SYSTEM_PROMPT already asks for in prose; this just
# makes it a hard constraint instead of a request the model can ignore.
_FINDING_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": [c.value for c in Category]},
        "line": {"type": "integer"},
        "title": {"type": "string"},
        "explanation": {"type": "string"},
        "suggested_fix": {"type": "string"},
        "relates_to_static_finding_id": {"type": ["string", "null"]},
    },
    "required": [
        "category", "line", "title", "explanation",
        "suggested_fix", "relates_to_static_finding_id",
    ],
}

FINDINGS_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {"type": "array", "items": _FINDING_JSON_SCHEMA},
    },
    "required": ["findings"],
}


class LLMError(Exception):
    """Raised when the LLM call fails or returns unusable output."""


class LLMTimeout(LLMError):
    """Transient failure worth retrying: timeout, rate limit, connection
    error, or a 5xx from the API."""


class LLMConnectionError(LLMTimeout):
    """The endpoint could not be reached at all (e.g. connection refused --
    the server process isn't running), as opposed to being reached but
    responding slowly or with a 5xx. A subclass of LLMTimeout so every
    existing `except LLMTimeout` / `except LLMError` call site still
    catches it unchanged; a caller that needs to tell "unreachable" apart
    from "reached but slow" (e.g. to pick an HTTP status code) can catch
    this specifically instead of inspecting the exception message."""


class LLMPermanentError(LLMError):
    """Non-retryable failure: bad credentials, permission, a malformed
    request, a missing API key, or the SDK not being installed. Retrying
    these wastes latency without any chance of succeeding."""


class LLMClient(Protocol):
    def complete(self, system: str, user: str, *, timeout: float | None = None) -> str:
        """Return the raw text response, expected to be a JSON string.
        `timeout`, if given, caps this call's own wait time -- never
        looser than the client's own configured timeout. Optional: a
        wrapper that only implements complete(system, user) is still a
        valid LLMClient -- review() detects that and falls back to
        calling it without this kwarg (see pipeline._accepts_timeout_kwarg)."""
        ...


class MockLLMClient:
    """Deterministic offline client for development and demos.

    Returns a canned-but-plausible review keyed off what's in the prompt,
    so the pipeline produces real-looking output without a network call.
    """

    def __init__(
        self,
        *,
        fail: bool = False,
        garbage: bool = False,
        permanent_fail: bool = False,
        bad_shape: bool = False,
    ) -> None:
        # fail/garbage/permanent_fail/bad_shape let you exercise the
        # fallback and retry paths in tests.
        self.fail = fail
        self.garbage = garbage
        self.permanent_fail = permanent_fail
        self.bad_shape = bad_shape
        self.call_count = 0  # lets retry tests assert how many attempts ran

    def complete(self, system: str, user: str, *, timeout: float | None = None) -> str:
        # Instant and offline -- nothing to cap. Accepted only so this
        # class advertises full LLMClient support, same as the two real
        # clients below.
        self.call_count += 1
        if self.permanent_fail:
            raise LLMPermanentError("mock: simulated permanent failure (e.g. bad API key)")
        if self.fail:
            raise LLMTimeout("mock: simulated timeout")
        if self.garbage:
            return "Sure! Here is your review: (not json at all)"
        if self.bad_shape:
            # Valid JSON, wrong shape: "findings" isn't a list of dicts.
            return json.dumps({"findings": None})

        findings = []
        # Cheap heuristics so the mock reacts to the prompt content.
        if "SELECT" in user and ("f\"" in user or "format" in user):
            findings.append({
                "category": "security",
                "line": _static_line_for(user, "injection"),
                "title": "Possible SQL injection in query",
                "explanation": "User input appears to be interpolated into the "
                               "SQL string, which allows injection.",
                "suggested_fix": "Use a parameterized query with placeholders "
                                 "instead of string interpolation.",
                "relates_to_static_finding_id": _static_id_for(user, "injection"),
            })
        if "db.connect" in user or "connect(" in user:
            findings.append({
                "category": "bug",
                "line": 44,
                "title": "Missing error handling on connection",
                "explanation": "The connection call can raise; there is no "
                               "try/except, so a failure crashes the request.",
                "suggested_fix": "Wrap the connection in try/except and return a "
                                 "handled error.",
                "relates_to_static_finding_id": None,
            })
        if not findings:
            findings.append({
                "category": "missing_docs",
                "line": 1,
                "title": "Add a docstring to the changed function",
                "explanation": "The new/modified function has no docstring, making "
                               "intent harder to review.",
                "suggested_fix": "Add a short docstring describing parameters and "
                                 "return value.",
                "relates_to_static_finding_id": None,
            })
        return json.dumps({"findings": findings})


class AnthropicLLMClient:
    """Real client. Requires the `anthropic` package and ANTHROPIC_API_KEY.

    Kept import-lazy so the module loads (and the mock works) even when the
    SDK isn't installed.
    """

    def __init__(
        self,
        model: str = "claude-sonnet-4-6",
        timeout: float = 30.0,
        *,
        api_key: str | None = None,
    ) -> None:
        self.model = model
        self.timeout = timeout
        # A key supplied per request (e.g. pasted by the user in the
        # Dashboard). None means "read $ANTHROPIC_API_KEY at call time",
        # the original behavior. Kept private and out of any repr/log.
        self._api_key = api_key

    def complete(self, system: str, user: str, *, timeout: float | None = None) -> str:
        try:
            import anthropic  # lazy
        except ImportError as e:  # pragma: no cover
            raise LLMPermanentError("anthropic SDK not installed") from e

        api_key = self._api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise LLMPermanentError("ANTHROPIC_API_KEY not set")

        effective_timeout = self.timeout if timeout is None else min(self.timeout, timeout)

        try:
            client = anthropic.Anthropic(api_key=api_key, timeout=effective_timeout)
            resp = client.messages.create(
                model=self.model,
                max_tokens=1500,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.APITimeoutError as e:
            raise LLMTimeout(str(e)) from e
        except anthropic.RateLimitError as e:
            raise LLMTimeout(str(e)) from e
        except anthropic.APIConnectionError as e:
            # Broader network failures; APITimeoutError (a subclass) is
            # caught above so it isn't swallowed here.
            raise LLMTimeout(str(e)) from e
        except anthropic.AuthenticationError as e:
            raise LLMPermanentError(str(e)) from e
        except anthropic.PermissionDeniedError as e:
            raise LLMPermanentError(str(e)) from e
        except anthropic.NotFoundError as e:
            raise LLMPermanentError(str(e)) from e
        except anthropic.BadRequestError as e:
            raise LLMPermanentError(str(e)) from e
        except anthropic.APIStatusError as e:
            # Any other HTTP-status error (e.g. a 5xx not covered above):
            # treat server errors as transient, other status codes as
            # permanent, since retrying a non-5xx status is unlikely to help.
            if e.status_code >= 500:
                raise LLMTimeout(str(e)) from e
            raise LLMPermanentError(str(e)) from e
        except Exception as e:
            # Constructor failures and anything else unclassified: fail
            # fast rather than assume it's safe to retry.
            raise LLMPermanentError(str(e)) from e

        # Concatenate text blocks. Checking block.type directly (not via
        # getattr) lets the type checker narrow the union to TextBlock.
        text = "".join(
            block.text for block in resp.content if block.type == "text"
        )
        if not text.strip():
            raise LLMError("empty response")
        return text


class OllamaLLMClient:
    """Local inference via Ollama's REST API -- no API key, no network
    egress beyond localhost. Requires `ollama serve` to already be running
    with the model pulled (e.g. `ollama pull qwen2.5-coder:7b`); this
    client only calls the already-running server, it doesn't manage it.

    Uses only the standard library (urllib) so llm_review doesn't gain a
    new dependency just to support a second provider.
    """

    def __init__(
        self,
        model: str = "qwen2.5-coder:7b",
        host: str = "http://localhost:11434",
        timeout: float = 300.0,
        temperature: float | None = None,
        seed: int | None = None,
    ) -> None:
        self.model = model
        self.host = host.rstrip("/")
        self.timeout = timeout
        # None means "don't send it, let Ollama use its own default" --
        # existing callers that don't pass these get an unchanged payload.
        self.temperature = temperature
        self.seed = seed

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_schema: dict | None = FINDINGS_RESPONSE_SCHEMA,
        timeout: float | None = None,
    ) -> str:
        import urllib.error
        import urllib.request

        effective_timeout = self.timeout if timeout is None else min(self.timeout, timeout)

        payload_dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
        }
        # Defaults to the findings schema so every existing caller (the
        # review pipeline, eval runner, check_llm.py) is unaffected; pass
        # json_schema=None for free-text output with no shape constraint
        # (e.g. a plain-prompt API that isn't asking for a review).
        if json_schema is not None:
            payload_dict["format"] = json_schema
        options = {}
        if self.temperature is not None:
            options["temperature"] = self.temperature
        if self.seed is not None:
            options["seed"] = self.seed
        if options:
            payload_dict["options"] = options

        payload = json.dumps(payload_dict).encode("utf-8")
        req = urllib.request.Request(
            f"{self.host}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=effective_timeout) as resp:
                body = resp.read()
        except TimeoutError as e:
            raise LLMTimeout(f"Ollama request timed out after {effective_timeout}s") from e
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")
            if e.code == 404:
                # Either the API path is wrong or, far more likely, the
                # model hasn't been pulled -- retrying won't fix either.
                raise LLMPermanentError(
                    f"Ollama returned 404 for model {self.model!r} -- is it "
                    f"pulled? Try: ollama pull {self.model}. Detail: {detail}"
                ) from e
            if e.code >= 500:
                raise LLMTimeout(f"Ollama server error {e.code}: {detail}") from e
            raise LLMPermanentError(f"Ollama rejected the request ({e.code}): {detail}") from e
        except urllib.error.URLError as e:
            # Most commonly: `ollama serve` isn't running at all. Treated
            # as transient for consistency with AnthropicLLMClient's
            # APIConnectionError handling, even though a fully-down local
            # server won't come back up between this attempt and the next.
            raise LLMConnectionError(f"Could not reach Ollama at {self.host}: {e.reason}") from e

        try:
            parsed = json.loads(body)
        except ValueError as e:
            raise LLMError(f"Ollama returned non-JSON response: {e}") from e

        text = parsed.get("message", {}).get("content", "")
        if not text.strip():
            raise LLMError("empty response from Ollama")
        return text


class RemoteLLMClient:
    """Qwen via the authenticated llm_review/api.py running on the Mac
    that has Ollama -- for a backend (e.g. Vercel) that can't reach Ollama
    itself. Talks only to that app's /api/llm/generate, never to Ollama's
    port, and asks for format="review_findings" so output is constrained
    to the same findings JSON OllamaLLMClient gets locally.

    Configured by $REMOTE_LLM_API_URL (the app's public base URL, e.g. a
    Tailscale Funnel or ngrok address for port 5100) and
    $REMOTE_LLM_API_KEY (that app's LLM_API_KEY). Standard library only.
    """

    def __init__(self, base_url: str, api_key: str, timeout: float = 55.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._api_key = api_key  # private; never in repr or error messages
        self.model = "remote"

    def _request(self, path: str, *, payload: dict | None, timeout: float):
        import urllib.request

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=None if payload is None else json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-LLM-API-Key": self._api_key},
            method="GET" if payload is None else "POST",
        )
        return urllib.request.urlopen(req, timeout=timeout)

    def complete(self, system: str, user: str, *, timeout: float | None = None) -> str:
        import urllib.error

        effective_timeout = self.timeout if timeout is None else min(self.timeout, timeout)
        payload = {"system": system, "prompt": user, "format": "review_findings"}
        try:
            with self._request("/api/llm/generate", payload=payload,
                               timeout=effective_timeout) as resp:
                body = resp.read()
        except TimeoutError as e:
            raise LLMTimeout(f"Remote LLM API timed out after {effective_timeout}s") from e
        except urllib.error.HTTPError as e:
            code = e.code
            if code in (401, 403):
                raise LLMPermanentError("Remote LLM API rejected the API key") from e
            if code == 413:
                raise LLMPermanentError("Prompt too large for the remote LLM API") from e
            if code == 429:
                raise LLMTimeout("Remote LLM API rate limit reached") from e
            if code == 504:
                raise LLMTimeout("Remote LLM API timed out waiting for the model") from e
            if code == 502:
                # The app is up but Ollama behind it isn't.
                raise LLMConnectionError("Remote LLM API reports the model is unavailable") from e
            if code >= 500:
                raise LLMTimeout(f"Remote LLM API server error {code}") from e
            raise LLMPermanentError(f"Remote LLM API rejected the request ({code})") from e
        except urllib.error.URLError as e:
            raise LLMConnectionError(f"Could not reach the remote LLM API: {e.reason}") from e

        try:
            text = json.loads(body).get("text", "")
        except (ValueError, AttributeError) as e:
            raise LLMError("Remote LLM API returned a non-JSON response") from e
        if not isinstance(text, str) or not text.strip():
            raise LLMError("empty response from remote LLM API")
        return text

    def is_available(self, timeout: float = 3.0) -> bool:
        try:
            with self._request("/api/llm/health", payload=None, timeout=timeout) as resp:
                return bool(json.loads(resp.read()).get("ok"))
        except Exception:
            return False


def _remote_llm_from_env() -> RemoteLLMClient | None:
    url = os.environ.get("REMOTE_LLM_API_URL", "").strip()
    if not url:
        return None
    key = os.environ.get("REMOTE_LLM_API_KEY", "").strip()
    if not key:
        print("Warning: REMOTE_LLM_API_URL is set but REMOTE_LLM_API_KEY is not; "
              "ignoring the remote LLM API.", file=sys.stderr)
        return None
    kwargs = {}
    raw = os.environ.get("REMOTE_LLM_TIMEOUT_SECONDS", "").strip()
    if raw:
        try:
            kwargs["timeout"] = float(raw)
        except ValueError:
            print(f"Warning: REMOTE_LLM_TIMEOUT_SECONDS={raw!r} is not a valid "
                  f"number; using the default.", file=sys.stderr)
    return RemoteLLMClient(url, key, **kwargs)


def _qwen_client_from_env() -> LLMClient:
    """The client behind the "ollama" (Qwen) choice: the remote API when
    $REMOTE_LLM_API_URL/_KEY are set, else Ollama directly."""
    return _remote_llm_from_env() or OllamaLLMClient(**_ollama_kwargs_from_env())


@lru_cache(maxsize=1)
def get_llm_client() -> LLMClient:
    """App-level factory: builds the LLMClient to use based on
    $LLM_CLIENT ('ollama' | 'anthropic' | 'mock', case-insensitive),
    defaulting to 'ollama' when unset. Fails fast -- raises ValueError,
    never falls back silently -- on any other value, so a typo in
    deployment config surfaces immediately instead of silently running
    a different client than intended.

    Ollama's model uses OllamaLLMClient's own constructor default
    (LLM_API_MODEL/LLM_API_HOST are scoped to the standalone
    llm_review/api.py app, a different path). Its host reads
    $OLLAMA_HOST when set (e.g. a deployment pointing at an Ollama
    server reachable over Tailscale), else localhost. Its timeout reads $OLLAMA_TIMEOUT_SECONDS, the
    same variable run_review.py and eval/run_eval.py already read --
    parsed independently here (not imported from run_review.py, which
    already imports FROM this module and would create a circular
    import) with the same "warn and use the default" fallback. An
    invalid OLLAMA_TIMEOUT_SECONDS only warns; it never raises the way
    an invalid LLM_CLIENT does, since it degrades to a sensible default
    rather than picking the wrong client entirely.

    Cached after the first call via lru_cache: every call after the
    first returns the SAME instance, so a caller (e.g. a Flask route)
    can call this inline on every request without rebuilding a client
    each time. lru_cache's own internal lock makes the first,
    cache-populating call safe under concurrent callers. Every instance
    this factory can return is itself safe to share across concurrent
    requests too: MockLLMClient/AnthropicLLMClient/OllamaLLMClient all
    hold only construction-time config (model/host/timeout/etc.), never
    mutate it inside complete(), and AnthropicLLMClient/OllamaLLMClient
    build a fresh per-call request locally rather than reusing any
    shared state. (The one exception, MockLLMClient.call_count, is a
    debug counter with no effect on review correctness even if a count
    is occasionally lost to a race under concurrent mock-mode use.)

    Tests: call get_llm_client.cache_clear() before changing $LLM_CLIENT
    within the same process -- otherwise this keeps returning the first
    call's cached result regardless of the env var's new value.
    """
    choice = os.environ.get("LLM_CLIENT", "ollama").strip().lower()

    if choice == "ollama":
        return _qwen_client_from_env()

    if choice == "anthropic":
        return AnthropicLLMClient()

    if choice == "mock":
        return MockLLMClient()

    raise ValueError(
        f"Unknown LLM_CLIENT={choice!r}; expected one of: ollama, anthropic, mock."
    )


# ---- Per-review provider choice -----------------------------------------

LLM_PROVIDERS = ("ollama", "anthropic", "mock")


class LLMSelectionError(ValueError):
    """The provider options a caller asked for can't be honored (unknown
    provider, or Claude chosen without an API key). The message is safe
    to show the end user -- it never contains the key itself."""


def _ollama_kwargs_from_env() -> dict:
    """OllamaLLMClient kwargs from $OLLAMA_HOST / $OLLAMA_TIMEOUT_SECONDS.
    Unset or blank values are left out so the constructor's own defaults
    apply; an invalid timeout warns and falls back rather than raising."""
    kwargs: dict = {}
    host = os.environ.get("OLLAMA_HOST", "").strip()
    if host:
        if "://" not in host:
            # Ollama's own CLI accepts a bare host:port here; urllib doesn't.
            host = f"http://{host}"
        kwargs["host"] = host
    raw_timeout = os.environ.get("OLLAMA_TIMEOUT_SECONDS", "").strip()
    if raw_timeout:
        try:
            kwargs["timeout"] = float(raw_timeout)
        except ValueError:
            print(
                f"Warning: OLLAMA_TIMEOUT_SECONDS={raw_timeout!r} is not "
                f"a valid number; using OllamaLLMClient's own default.",
                file=sys.stderr,
            )
    return kwargs


class FallbackLLMClient:
    """Tries `primary`; if it fails with any LLMError, answers the same
    call with `fallback` instead. Built for "use my local Qwen, but if
    Ollama isn't reachable from here, use Claude with my key."

    Once the primary is known to be unusable (unreachable, or a permanent
    error such as the model not being pulled), later calls in the same
    review skip it, so a multi-file diff doesn't pay a connection failure
    per file. A plain timeout doesn't mark it down -- that can be load.

    One instance per review (build_llm_client builds a fresh one every
    request), so the small bit of state here is never shared between
    users. `fallback_used` records whether the fallback ever answered.
    """

    def __init__(self, primary: LLMClient, fallback: LLMClient) -> None:
        self.primary = primary
        self.fallback = fallback
        self.primary_down = False
        self.fallback_used = False

    def complete(self, system: str, user: str, *, timeout: float | None = None) -> str:
        if not self.primary_down:
            try:
                return _call_with_optional_timeout(self.primary, system, user, timeout)
            except (LLMConnectionError, LLMPermanentError) as e:
                self.primary_down = True
                print(f"Primary LLM unavailable ({type(e).__name__}); using fallback.",
                      file=sys.stderr)
            except LLMError as e:
                print(f"Primary LLM failed ({type(e).__name__}); using fallback.",
                      file=sys.stderr)
        self.fallback_used = True
        return _call_with_optional_timeout(self.fallback, system, user, timeout)


def _call_with_optional_timeout(client: LLMClient, system: str, user: str,
                                timeout: float | None) -> str:
    if timeout is None:
        return client.complete(system, user)
    return client.complete(system, user, timeout=timeout)


def build_llm_client(
    provider: str,
    *,
    anthropic_api_key: str | None = None,
    fallback_to_anthropic: bool = False,
) -> LLMClient:
    """Per-review client for a provider the USER picked (unlike
    get_llm_client(), which reads the server's $LLM_CLIENT once and is
    cached). Never cached: it may carry that user's own API key.

    - "anthropic" requires `anthropic_api_key` -- the user's own key.
      $ANTHROPIC_API_KEY is deliberately NOT used here, so nobody's
      review silently runs on the server owner's key.
    - "ollama" with fallback_to_anthropic=True wraps Ollama in
      FallbackLLMClient, falling back to Claude with that same key.
    Raises LLMSelectionError on anything it can't honor.
    """
    choice = (provider or "").strip().lower()
    key = (anthropic_api_key or "").strip() or None

    if choice not in LLM_PROVIDERS:
        raise LLMSelectionError(
            f"Unknown llm_provider {provider!r}; expected one of: {', '.join(LLM_PROVIDERS)}."
        )

    if choice == "mock":
        return MockLLMClient()

    if choice == "anthropic":
        if not key:
            raise LLMSelectionError("Claude needs your Anthropic API key.")
        return AnthropicLLMClient(api_key=key)

    ollama = _qwen_client_from_env()
    if not fallback_to_anthropic:
        return ollama
    if not key:
        raise LLMSelectionError("Falling back to Claude needs your Anthropic API key.")
    return FallbackLLMClient(ollama, AnthropicLLMClient(api_key=key))


def check_ollama_available(timeout: float = 2.0) -> bool:
    """Quick probe: can Qwen be used right now? Asks the remote API's
    /api/llm/health when $REMOTE_LLM_API_URL is set, else checks that
    Ollama is reachable with the model pulled. Used only to tell the UI
    whether to offer Qwen; never raises."""
    import urllib.request

    remote = _remote_llm_from_env()
    if remote is not None:
        return remote.is_available()

    kwargs = _ollama_kwargs_from_env()
    probe = OllamaLLMClient(**{k: v for k, v in kwargs.items() if k == "host"})
    try:
        with urllib.request.urlopen(f"{probe.host}/api/tags", timeout=timeout) as resp:
            tags = json.loads(resp.read())
    except Exception:
        return False
    names = {m.get("name") for m in tags.get("models", []) if isinstance(m, dict)}
    return probe.model in names


def _static_id_for(text: str, keyword: str) -> str | None:
    """Find the [sf_...] id on the static-findings line mentioning keyword,
    so the mock references the SAME finding the real static tool reported."""
    import re
    for line in text.splitlines():
        if keyword.lower() in line.lower():
            m = re.search(r"\[(sf_[0-9a-zA-Z_]+)\]", line)
            if m:
                return m.group(1)
    return None


def _static_line_for(text: str, keyword: str) -> int:
    """Find the 'line N' reported on the matching static-findings line."""
    import re
    for line in text.splitlines():
        if keyword.lower() in line.lower():
            m = re.search(r"line (\d+)", line)
            if m:
                return int(m.group(1))
    return 0
