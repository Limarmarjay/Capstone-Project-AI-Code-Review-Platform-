"""Per-review provider choice: build_llm_client, FallbackLLMClient,
$OLLAMA_HOST, and the per-request Anthropic key."""
import os

import pytest

from llm_review.client import (
    AnthropicLLMClient,
    FallbackLLMClient,
    LLMConnectionError,
    LLMError,
    LLMPermanentError,
    LLMSelectionError,
    LLMTimeout,
    MockLLMClient,
    OllamaLLMClient,
    build_llm_client,
    get_llm_client,
)


class _Fails:
    def __init__(self, exc):
        self.exc = exc
        self.calls = 0

    def complete(self, system, user, *, timeout=None):
        self.calls += 1
        raise self.exc


class _Answers:
    def __init__(self, text='{"findings": []}'):
        self.text = text
        self.calls = 0
        self.timeouts = []

    def complete(self, system, user, *, timeout=None):
        self.calls += 1
        self.timeouts.append(timeout)
        return self.text


@pytest.fixture()
def clean_env(monkeypatch):
    for name in ("OLLAMA_HOST", "OLLAMA_TIMEOUT_SECONDS", "ANTHROPIC_API_KEY", "LLM_CLIENT"):
        monkeypatch.delenv(name, raising=False)
    get_llm_client.cache_clear()
    yield monkeypatch
    get_llm_client.cache_clear()


# ---- build_llm_client ----------------------------------------------------

def test_build_mock(clean_env):
    assert isinstance(build_llm_client("mock"), MockLLMClient)


def test_build_is_case_and_space_insensitive(clean_env):
    assert isinstance(build_llm_client("  Mock "), MockLLMClient)


def test_build_ollama_plain(clean_env):
    assert isinstance(build_llm_client("ollama"), OllamaLLMClient)


def test_build_anthropic_uses_the_users_key(clean_env):
    client = build_llm_client("anthropic", anthropic_api_key="sk-ant-user")
    assert isinstance(client, AnthropicLLMClient)
    assert client._api_key == "sk-ant-user"


def test_build_anthropic_without_key_is_rejected_even_if_server_has_one(clean_env):
    clean_env.setenv("ANTHROPIC_API_KEY", "sk-ant-server")
    with pytest.raises(LLMSelectionError):
        build_llm_client("anthropic")
    with pytest.raises(LLMSelectionError):
        build_llm_client("anthropic", anthropic_api_key="   ")


def test_build_ollama_with_fallback(clean_env):
    client = build_llm_client("ollama", anthropic_api_key="k", fallback_to_anthropic=True)
    assert isinstance(client, FallbackLLMClient)
    assert isinstance(client.primary, OllamaLLMClient)
    assert isinstance(client.fallback, AnthropicLLMClient)


def test_build_fallback_without_key_is_rejected(clean_env):
    with pytest.raises(LLMSelectionError):
        build_llm_client("ollama", fallback_to_anthropic=True)


def test_build_unknown_provider(clean_env):
    with pytest.raises(LLMSelectionError):
        build_llm_client("openai")


def test_build_is_not_cached(clean_env):
    assert build_llm_client("mock") is not build_llm_client("mock")


def test_selection_error_never_contains_the_key(clean_env):
    with pytest.raises(LLMSelectionError) as info:
        build_llm_client("nope", anthropic_api_key="sk-ant-secret")
    assert "sk-ant-secret" not in str(info.value)


# ---- $OLLAMA_HOST ---------------------------------------------------------

def test_ollama_host_env_applies_to_both_factories(clean_env):
    clean_env.setenv("OLLAMA_HOST", "http://100.64.0.5:11434/")
    assert build_llm_client("ollama").host == "http://100.64.0.5:11434"
    clean_env.setenv("LLM_CLIENT", "ollama")
    assert get_llm_client().host == "http://100.64.0.5:11434"


def test_ollama_host_without_scheme_gets_http(clean_env):
    clean_env.setenv("OLLAMA_HOST", "mymac.tailnet.ts.net:11434")
    assert build_llm_client("ollama").host == "http://mymac.tailnet.ts.net:11434"


def test_ollama_host_unset_keeps_localhost(clean_env):
    assert build_llm_client("ollama").host == "http://localhost:11434"


# ---- AnthropicLLMClient key ---------------------------------------------

def test_anthropic_default_still_reads_env_key(clean_env):
    # Unchanged server-default path: no per-request key -> env var.
    client = AnthropicLLMClient()
    with pytest.raises(LLMPermanentError, match="ANTHROPIC_API_KEY not set"):
        client.complete("s", "u")


def test_anthropic_repr_does_not_leak_key():
    assert "sk-ant-hidden" not in repr(AnthropicLLMClient(api_key="sk-ant-hidden"))


# ---- FallbackLLMClient ----------------------------------------------------

def test_fallback_not_used_when_primary_works():
    primary, fallback = _Answers("primary"), _Answers("fallback")
    client = FallbackLLMClient(primary, fallback)
    assert client.complete("s", "u") == "primary"
    assert fallback.calls == 0 and client.fallback_used is False


@pytest.mark.parametrize("exc", [
    LLMConnectionError("refused"), LLMPermanentError("not pulled"),
    LLMTimeout("slow"), LLMError("empty"),
])
def test_fallback_answers_when_primary_fails(exc):
    client = FallbackLLMClient(_Fails(exc), _Answers("fallback"))
    assert client.complete("s", "u") == "fallback"
    assert client.fallback_used is True


def test_unreachable_primary_is_skipped_for_rest_of_review():
    primary = _Fails(LLMConnectionError("refused"))
    client = FallbackLLMClient(primary, _Answers())
    for _ in range(3):
        client.complete("s", "u")
    assert primary.calls == 1


def test_timed_out_primary_is_retried_next_call():
    primary = _Fails(LLMTimeout("slow"))
    client = FallbackLLMClient(primary, _Answers())
    client.complete("s", "u")
    client.complete("s", "u")
    assert primary.calls == 2


def test_fallback_errors_propagate():
    client = FallbackLLMClient(_Fails(LLMConnectionError("x")), _Fails(LLMPermanentError("bad key")))
    with pytest.raises(LLMPermanentError):
        client.complete("s", "u")


def test_fallback_passes_timeout_through():
    fallback = _Answers()
    FallbackLLMClient(_Fails(LLMConnectionError("x")), fallback).complete("s", "u", timeout=12.5)
    assert fallback.timeouts == [12.5]


def test_fallback_works_with_two_arg_clients():
    class TwoArg:
        def complete(self, system, user):
            return "ok"
    assert FallbackLLMClient(_Fails(LLMConnectionError("x")), TwoArg()).complete("s", "u") == "ok"
