"""Per-review model choice on /api/submission and /api/submission/llm-options."""
import json

from app.db import db
from app.routes import submission as submission_route
from llm_review.client import AnthropicLLMClient, OllamaLLMClient

PYTHON_DIFF = (
    "diff --git a/hello.py b/hello.py\n"
    "new file mode 100644\n"
    "--- /dev/null\n"
    "+++ b/hello.py\n"
    "@@ -0,0 +1,2 @@\n"
    "+def hello():\n"
    "+    return 'hi'\n"
)


def _post(client, auth, **extra):
    body = {'submission_type': 'patch', 'filename': 'hello.patch', 'content': PYTHON_DIFF, **extra}
    return client.post('/api/submission', json=body, headers=auth['headers'])


def test_no_choice_keeps_server_default_and_response_shape(client, auth):
    resp = _post(client, auth)
    assert resp.status_code == 201
    data = resp.get_json()
    assert 'llm_provider' not in data and 'llm_fallback_used' not in data


def test_user_can_pick_mock(client, auth):
    resp = _post(client, auth, llm_provider='mock')
    assert resp.status_code == 201
    data = resp.get_json()
    assert data['llm_provider'] == 'mock'
    assert data['llm_fallback_used'] is False
    assert data['review']['llm_status'] == 'success'


def test_claude_without_key_is_400_and_nothing_is_stored(client, auth):
    resp = _post(client, auth, llm_provider='anthropic')
    assert resp.status_code == 400
    assert 'API key' in resp.get_json()['error']
    assert db['submission'].count_documents({}) == 0


def test_unknown_provider_is_400(client, auth):
    resp = _post(client, auth, llm_provider='gpt')
    assert resp.status_code == 400


def test_bad_field_types_are_400(client, auth):
    assert _post(client, auth, llm_provider=5).status_code == 400
    assert _post(client, auth, llm_provider='mock', anthropic_api_key=123).status_code == 400
    assert _post(client, auth, llm_provider='ollama', llm_fallback='yes').status_code == 400


def test_users_key_reaches_claude_and_is_never_stored_or_returned(client, auth, monkeypatch):
    seen = {}

    def fake_complete(self, system, user, *, timeout=None):
        seen['key'] = self._api_key
        return json.dumps({'findings': []})

    monkeypatch.setattr(AnthropicLLMClient, 'complete', fake_complete)
    resp = _post(client, auth, llm_provider='anthropic', anthropic_api_key='sk-ant-user-secret')
    assert resp.status_code == 201
    assert seen['key'] == 'sk-ant-user-secret'
    assert 'sk-ant-user-secret' not in resp.get_data(as_text=True)
    for name in ('submission', 'review', 'findings'):
        for doc in db[name].find({}):
            assert 'sk-ant-user-secret' not in str(doc)


def test_ollama_unreachable_falls_back_to_claude(client, auth, monkeypatch):
    from llm_review.client import LLMConnectionError

    def ollama_down(self, system, user, **kwargs):
        raise LLMConnectionError('connection refused')

    def claude_ok(self, system, user, *, timeout=None):
        return json.dumps({'findings': []})

    monkeypatch.setattr(OllamaLLMClient, 'complete', ollama_down)
    monkeypatch.setattr(AnthropicLLMClient, 'complete', claude_ok)
    resp = _post(client, auth, llm_provider='ollama', llm_fallback=True, anthropic_api_key='k')
    assert resp.status_code == 201
    data = resp.get_json()
    assert data['llm_provider'] == 'ollama'
    assert data['llm_fallback_used'] is True
    assert data['review']['llm_status'] == 'success'


def test_llm_options_requires_auth(client):
    assert client.get('/api/submission/llm-options').status_code == 401


def test_llm_options_reports_availability(client, auth, monkeypatch):
    monkeypatch.setattr(submission_route, 'check_ollama_available', lambda: False)
    resp = client.get('/api/submission/llm-options', headers=auth['headers'])
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['providers']['ollama'] == {'available': False, 'requires_key': False}
    assert data['providers']['anthropic'] == {'available': True, 'requires_key': True}
    assert data['providers']['mock']['available'] is True
    assert data['server_default'] == 'mock'  # conftest sets LLM_CLIENT=mock
