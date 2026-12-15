"""Request-level tests for the feedback context endpoint."""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import state
from mc.blueprints.feedback_routes import DEFAULT_WORKER_URL


@pytest.fixture()
def client():
    import server
    server.app.config['TESTING'] = True
    return server.app.test_client()


def test_context_returns_prefill_and_default_worker(client, monkeypatch):
    monkeypatch.delitem(state.CONFIG, 'feedback_worker_url', raising=False)
    r = client.get('/api/feedback/context')
    assert r.status_code == 200
    context = r.get_json()
    assert context['version']
    assert context['os']
    assert context['worker_url'] == DEFAULT_WORKER_URL


@pytest.mark.parametrize('url', ['https://feedback.example.com/submit', ''])
def test_context_returns_configured_worker_or_mailto_only(client, monkeypatch, url):
    monkeypatch.setitem(state.CONFIG, 'feedback_worker_url', url)
    assert client.get('/api/feedback/context').get_json()['worker_url'] == url


def test_no_local_feedback_send_route(client):
    r = client.post('/api/feedback', json={'message': 'hi'})
    assert r.status_code == 404
