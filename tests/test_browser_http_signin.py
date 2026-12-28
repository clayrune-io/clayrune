"""The authenticated retry must stay in the human tab and its challenge origin."""
from queue import Queue
from unittest.mock import Mock

import pytest
from flask import Flask

from mc import browser_http_signin as signin, caller_attribution, state
from mc.blueprints import browser_routes as br


@pytest.mark.parametrize(('header', 'scheme'), [
    ('Basic realm="private"', 'basic'),
    ('Bearer realm="private, Basic option", Digest realm="internal"', 'digest'),
    ('Bearer realm="private, Basic option"', None),
])
def test_supported_http_challenge_is_an_auth_scheme(header, scheme):
    assert signin.challenge_scheme({'WWW-Authenticate': header}) == scheme


def pane():
    return {'status': 'running', 'active_target_id': 'human', 'cmd_queue': Queue(),
            'tabs': {'human': {'session_id': 'human-cdp'},
                     'agent': {'session_id': 'agent-cdp', 'agent_control': True}}}


def test_retry_intercepts_one_human_get_and_releases_fetch():
    session = pane()
    url = 'https://site.test:8443/private?from=browser'
    assert signin.offer(session, 'human', url, 'GET')
    challenge = session['http_signin']['human']
    answer = signin.Answer(challenge, 'test-user', 'test-password')
    session['http_signin_answer'] = answer
    send = Mock(side_effect=iter(range(1, 20)))
    actor = signin.SignIn(session, send)
    actor.start(challenge.id)
    assert send.call_args.args == ('Fetch.enable', {'handleAuthRequests': True, 'patterns': [
        {'urlPattern': r'https://site.test:8443/private\?from=browser', 'resourceType': 'Document',
         'requestStage': 'Request'},
    ]})
    assert send.call_args.kwargs == {'session_id': 'human-cdp'}
    assert actor.event({'id': 1, 'result': {}})
    assert send.call_args.args == ('Page.navigate', {'url': url})
    assert actor.event({'method': 'Fetch.requestPaused', 'sessionId': 'human-cdp', 'params': {
        'requestId': 'fetch', 'frameId': 'human', 'request': {'url': url, 'method': 'GET'},
    }})
    event = {'method': 'Fetch.authRequired', 'sessionId': 'human-cdp', 'params': {
        'requestId': 'fetch', 'frameId': 'human', 'authChallenge': {
            'source': 'Server', 'origin': 'https://other.test:8443', 'scheme': 'basic',
        },
    }}
    assert not actor.event({**event, 'sessionId': 'agent-cdp'})
    assert actor.event(event)
    assert send.call_args.args[1]['authChallengeResponse'] == {'response': 'CancelAuth'}
    event['params']['authChallenge']['origin'] = 'https://site.test:8443'
    assert actor.event(event)
    assert send.call_args.args[1]['authChallengeResponse'] == {
        'response': 'ProvideCredentials', 'username': 'test-user', 'password': 'test-password',
    }
    assert answer.username == answer.password == ''
    assert not actor.trace_allowed('human-cdp')
    assert actor.trace_allowed('agent-cdp')
    assert actor.event(event)
    assert send.call_args.args[1]['authChallengeResponse'] == {'response': 'CancelAuth'}
    assert actor.event({'id': 2, 'result': {}})
    assert send.call_args.args == ('Fetch.disable', {})
    assert actor.attempt is None


def test_dashboard_gate_stale_response_and_post_replay(monkeypatch):
    session = pane()
    monkeypatch.setattr(state, 'browser_sessions', {'pane': session})
    monkeypatch.setattr(state, 'agent_sessions', {})
    monkeypatch.setattr(state, 'tracked_processes', {})
    app = Flask(__name__)
    app.register_blueprint(br.bp)
    client = app.test_client()
    assert not signin.offer(session, 'agent', 'https://site.test', 'GET')
    assert signin.offer(session, 'human', 'https://site.test/form', 'POST')
    public = signin.visible(session, 'human')
    assert public and not public['retryable']
    request = {**public, 'session_id': 'pane', 'action': 'submit', 'username': 'user', 'password': 'test-only'}
    response = client.post('/api/browser/http-signin', json=request)
    assert response.status_code == 409 and response.json['error'] == 'http_signin_request_cannot_retry'
    assert session['cmd_queue'].empty()
    response = client.post('/api/browser/http-signin', json={**request, 'id': 'old', 'action': 'cancel'})
    assert response.status_code == 409 and response.json['error'] == 'http_signin_changed'
    with monkeypatch.context() as agent:
        agent.setattr(caller_attribution, 'request_attribution', lambda *_: caller_attribution.Attribution(
            caller_attribution.ATTRIBUTED, 'test-agent', 1, 'fixture'))
        response = client.post('/api/browser/http-signin', json=request)
    assert response.status_code == 403 and response.json['error'] == 'human_only'
    assert client.post('/api/browser/http-signin', json={**request, 'action': 'cancel'}).status_code == 200
    assert signin.visible(session, 'human') is None
