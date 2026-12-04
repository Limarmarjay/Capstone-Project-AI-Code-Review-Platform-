"""RemoteLLMClient <-> llm_review/api.py, end to end over real HTTP, plus
the api.py additions it relies on (format="review_findings", /health)."""
import io
import json
import threading

import pytest
from werkzeug.serving import make_server

from llm_review import api as llm_api
from llm_review import client as llm_client
from llm_review.client import (
    FINDINGS_RESPONSE_SCHEMA,
    FallbackLLMClient,
    LLMConnectionError,
    LLMPermanentError,
    LLMTimeout,
    OllamaLLMClient,
    RemoteLLMClient,
    build_llm_client,
    check_ollama_available,
    get_llm_client,
)

API_KEY = "remote-test-key"
FINDINGS = json.dumps({"findings": []})


class FakeOllama:
    def __init__(self, *, text=FINDINGS, exc=None):
        self.text, self.exc = text, exc
        self.model = "qwen2.5-coder:7b"
        self.host = "http://fake-ollama"
        self.calls = []

    def complete(self, system, user, *, json_schema=None):
        self.calls.append({"system": system, "user": user, "json_schema": json_schema})
        if self.exc:
            raise self.exc
        return self.text


@pytest.fixture()
def server(monkeypatch):
    """The real llm_review.api app on an ephemeral localhost port."""
    monkeypatch.setenv("LLM_API_KEY", API_KEY)
    app = llm_api.create_app()
    fake = FakeOllama()
    app.config["LLM_CLIENT"] = fake
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield {"url": f"http://127.0.0.1:{srv.server_port}", "app": app, "fake": fake}
    srv.shutdown()


@pytest.fixture()
def clean_env(monkeypatch):
    for name in ("REMOTE_LLM_API_URL", "REMOTE_LLM_API_KEY", "REMOTE_LLM_TIMEOUT_SECONDS",
                 "OLLAMA_HOST", "LLM_CLIENT"):
        monkeypatch.delenv(name, raising=False)
    get_llm_client.cache_clear()
    yield monkeypatch
    get_llm_client.cache_clear()


# ---- api.py: format + health ---------------------------------------------

def test_generate_without_format_is_still_free_text(server):
    import urllib.request
    req = urllib.request.Request(
        f"{server['url']}/api/llm/generate",
        data=json.dumps({"prompt": "hi"}).encode(),
        headers={"Content-Type": "application/json", "X-LLM-API-Key": API_KEY},
    )
    urllib.request.urlopen(req).read()
    assert server["fake"].calls[-1]["json_schema"] is None


def test_generate_rejects_unknown_format(server):
    flask_client = server["app"].test_client()
    resp = flask_client.post("/api/llm/generate", json={"prompt": "hi", "format": "yaml"},
                             headers={"X-LLM-API-Key": API_KEY})
    assert resp.status_code == 400


def test_health_requires_auth(server):
    assert server["app"].test_client().get("/api/llm/health").status_code == 401


def test_health_reports_model_ready_or_not(server, monkeypatch):
    def fake_urlopen(url, timeout=None):
        return io.BytesIO(json.dumps({"models": [{"name": "qwen2.5-coder:7b"}]}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    flask_client = server["app"].test_client()
    resp = flask_client.get("/api/llm/health", headers={"X-LLM-API-Key": API_KEY})
    assert resp.status_code == 200 and resp.get_json() == {"ok": True, "model": "qwen2.5-coder:7b"}

    def down(url, timeout=None):
        raise OSError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", down)
    resp = flask_client.get("/api/llm/health", headers={"X-LLM-API-Key": API_KEY})
    assert resp.status_code == 503 and resp.get_json()["ok"] is False


# ---- RemoteLLMClient over real HTTP ---------------------------------------

def test_remote_client_round_trip_requests_findings_format(server):
    client = RemoteLLMClient(server["url"], API_KEY)
    assert client.complete("sys", "review this") == FINDINGS
    call = server["fake"].calls[-1]
    assert call["system"] == "sys" and call["user"] == "review this"
    assert call["json_schema"] == FINDINGS_RESPONSE_SCHEMA


def test_remote_client_bad_key_is_permanent(server):
    with pytest.raises(LLMPermanentError):
        RemoteLLMClient(server["url"], "wrong").complete("s", "u")


def test_remote_client_model_down_is_connection_error(server):
    server["fake"].exc = LLMConnectionError("ollama down")
    with pytest.raises(LLMConnectionError):
        RemoteLLMClient(server["url"], API_KEY).complete("s", "u")


def test_remote_client_model_timeout_is_transient(server):
    server["fake"].exc = LLMTimeout("slow")
    with pytest.raises(LLMTimeout) as info:
        RemoteLLMClient(server["url"], API_KEY).complete("s", "u")
    assert not isinstance(info.value, LLMConnectionError)


def test_remote_client_oversized_prompt_is_permanent(server):
    with pytest.raises(LLMPermanentError):
        RemoteLLMClient(server["url"], API_KEY).complete("s", "x" * (llm_api.MAX_INPUT_CHARS + 1))


def test_remote_client_rate_limit_is_transient(server):
    client = RemoteLLMClient(server["url"], API_KEY)
    for _ in range(llm_api.RATE_LIMIT_PER_MINUTE):
        client.complete("s", "u")
    with pytest.raises(LLMTimeout):
        client.complete("s", "u")


def test_remote_client_unreachable_is_connection_error():
    with pytest.raises(LLMConnectionError):
        RemoteLLMClient("http://127.0.0.1:9", API_KEY, timeout=2).complete("s", "u")


def test_remote_client_never_leaks_key_in_errors(server):
    with pytest.raises(LLMPermanentError) as info:
        RemoteLLMClient(server["url"], "sk-wrong-secret").complete("s", "u")
    assert "sk-wrong-secret" not in str(info.value)
    assert "sk-wrong-secret" not in repr(RemoteLLMClient(server["url"], "sk-wrong-secret"))


def test_remote_is_available_uses_health(server, monkeypatch):
    client = RemoteLLMClient(server["url"], API_KEY)
    # Real HTTP to our app; its own Ollama probe (fake host) fails -> not ready.
    assert client.is_available() is False
    assert RemoteLLMClient("http://127.0.0.1:9", API_KEY).is_available(timeout=1) is False


# ---- env selection ---------------------------------------------------------

def test_qwen_choice_uses_remote_when_configured(clean_env, server):
    clean_env.setenv("REMOTE_LLM_API_URL", server["url"] + "/")
    clean_env.setenv("REMOTE_LLM_API_KEY", API_KEY)
    remote = build_llm_client("ollama")
    assert isinstance(remote, RemoteLLMClient) and remote.base_url == server["url"]
    clean_env.setenv("LLM_CLIENT", "ollama")
    assert isinstance(get_llm_client(), RemoteLLMClient)
    fb = build_llm_client("ollama", anthropic_api_key="k", fallback_to_anthropic=True)
    assert isinstance(fb, FallbackLLMClient) and isinstance(fb.primary, RemoteLLMClient)


def test_remote_url_without_key_is_ignored(clean_env):
    clean_env.setenv("REMOTE_LLM_API_URL", "https://example.test")
    assert isinstance(build_llm_client("ollama"), OllamaLLMClient)


def test_remote_timeout_env(clean_env):
    clean_env.setenv("REMOTE_LLM_API_URL", "https://example.test")
    clean_env.setenv("REMOTE_LLM_API_KEY", "k")
    clean_env.setenv("REMOTE_LLM_TIMEOUT_SECONDS", "40")
    assert build_llm_client("ollama").timeout == 40.0


def test_check_available_asks_remote_when_configured(clean_env, monkeypatch):
    clean_env.setenv("REMOTE_LLM_API_URL", "https://example.test")
    clean_env.setenv("REMOTE_LLM_API_KEY", "k")
    monkeypatch.setattr(RemoteLLMClient, "is_available", lambda self, timeout=3.0: True)
    assert check_ollama_available() is True


def test_fallback_to_claude_when_remote_mac_is_off(clean_env):
    class Claude:
        def complete(self, system, user, *, timeout=None):
            return FINDINGS
    remote = RemoteLLMClient("http://127.0.0.1:9", API_KEY, timeout=2)
    client = FallbackLLMClient(remote, Claude())
    assert client.complete("s", "u") == FINDINGS and client.fallback_used and client.primary_down
