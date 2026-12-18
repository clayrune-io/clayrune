from flask import Flask, jsonify, request
import pytest

from mc import voice_gemini
from mc.blueprints import voice_routes as voice
from mc.triggered_turns import user_turn_line


BASE = '/api/project/voice_test/voice'
HEADERS = {'Origin': 'http://localhost', 'Sec-Fetch-Site': 'same-origin'}


@pytest.fixture
def rig(monkeypatch, tmp_path):
    project = {'name': 'Voice Test', 'project_path': str(tmp_path)}
    session = {'project_id': 'voice_test', 'status': 'idle', 'log_lines': []}
    sessions = {'test-chat': session, 'real-chat': {'project_id': 'real', 'status': 'idle'}}
    minted, sent = [], []
    monkeypatch.setattr(voice, 'refuse_non_human', lambda _action: None)
    monkeypatch.setattr(voice.project_routes, 'load_project', lambda _pid: project)
    monkeypatch.setattr(voice, 'mutate_project', lambda _pid, fn: fn(project))
    monkeypatch.setattr(voice.state, 'agent_sessions', sessions)
    monkeypatch.setattr(voice.agent_routes, 'agent_sessions', sessions)
    for name in ('_resolve_conversation_owner', '_mark_human_joined', '_observe_habit_cue'):
        monkeypatch.setattr(voice.agent_routes, name, lambda *_args: None)
    monkeypatch.setattr(voice.agent_routes, 'load_project', lambda _pid: project)
    monkeypatch.setattr(voice_gemini, 'mint_session', lambda pid: (
        minted.append(pid) or {'token': 'auth_tokens/fixture', 'setup': voice_gemini.SETUP}))

    def followup(pid):
        sent.append((pid, dict(request.get_json())))
        session['status'] = 'running'
        return jsonify(ok=True, session_id='test-chat')

    monkeypatch.setattr(voice.agent_routes, 'agent_followup', followup)
    app = Flask(__name__)
    app.testing = True
    app.register_blueprint(voice.create_blueprint(tmp_path))

    def post(path, body=None, headers=HEADERS):
        return app.test_client().post(BASE + path, json=body, headers=headers)

    return post, project, session, minted, sent


def enable(post):
    assert post('/settings', {'enabled': True, 'free_tier_confirmed': True}).json == {'enabled': True}


def open_call(post):
    return '/call/' + post('/session', {'session_id': 'test-chat'}).json['call_id']


def test_off_by_default_same_origin_and_one_test_project(rig):
    post, project, _, minted, _ = rig
    assert post('/settings').json == {'eligible': True, 'enabled': False}
    assert post('/session', {'session_id': 'test-chat'}).status_code == 403
    assert post('/settings', {'enabled': True}).status_code == 400
    enable(post)
    assert post('/session', {'session_id': 'real-chat'}).status_code == 404
    assert post('/session', {'session_id': 'test-chat'}, headers={}).status_code == 403
    assert minted == []
    result = post('/session', {'session_id': 'test-chat'})
    assert result.status_code == 200
    assert result.headers['Cache-Control'] == 'no-store'
    assert result.json['token'] == 'auth_tokens/fixture'
    assert minted == ['voice_test']
    project['project_path'] += '-moved'
    assert post('/settings').json == {'eligible': True, 'enabled': False}


def test_real_send_route_transcript_and_scoped_result(rig):
    post, _, session, _, sent = rig
    enable(post)
    call = open_call(post)
    request_body = {'call_id': 'request-1', 'message': 'Count the fixture stars.',
                    'session_id': 'real-chat', 'notify_session': 'unrelated'}
    event = {'id': 'utterance-1', 'role': 'speaker', 'text': 'Count the stars.'}
    assert post(call + '/transcript', event).status_code == 200
    assert post(call + '/transcript', event).status_code == 200
    assert post(call + '/relay', request_body).json == {'ok': True, 'status': 'started'}
    assert sent == [('voice_test', {'session_id': 'test-chat', 'send_mode': 'queue',
                                    'message': voice.WORK_PREFIX + '\nCount the fixture stars.'})]
    assert post(call + '/relay', request_body).json == {'ok': True, 'status': 'started'}
    assert len(sent) == 1
    session['log_lines'].append('[tool: Read] C:/private/not-sent.txt')
    assert post(call + '/updates', {}).json == {'kind': 'progress', 'steps': 1}
    session['log_lines'] += ['The fixture shows five stars.', 'Source: C:/private folder/not-sent.txt',
                             'Relative paths such as docs/not-sent.md stay on screen.',
                             user_turn_line('User', 'A separate task'), 'Unrelated reply']
    session['status'] = 'idle'
    assert post(call + '/updates', {}).json == {
        'kind': 'final', 'text': 'The fixture shows five stars.'}
    rows = post('/history/test-chat', {}).json['turns']
    assert [(r['role'], r['text']) for r in rows] == [
        ('speaker', 'Count the stars.'), ('relay', 'Count the fixture stars.')]
    assert post(call + '/stop', {}).json == {'ok': True}


def test_pending_approvals_and_refused_send(rig, monkeypatch):
    post, _, session, _, sent = rig
    enable(post)
    call = open_call(post)
    request_body = {'call_id': 'request-1', 'message': 'Go ahead'}
    session['waiting_for_plan_approval'] = True
    assert post(call + '/relay', request_body).status_code == 409
    assert sent == []
    session['waiting_for_plan_approval'] = False
    monkeypatch.setattr(voice.agent_routes, 'agent_followup',
                        lambda _pid: (jsonify(error='refused'), 409))
    assert post(call + '/relay', request_body).status_code == 409
    assert post('/history/test-chat', {}).json == {'turns': []}


def test_vendor_token_uses_key_only_as_header(monkeypatch):
    secret = 'long-lived-fixture-value'
    monkeypatch.setattr(voice_gemini.secrets_store, 'get_secret_value', lambda *_a, **_kw: secret)

    def mint(url, *, headers, json, **kwargs):
        assert url == voice_gemini.TOKEN_URL
        assert headers == {'x-goog-api-key': secret}
        assert kwargs['allow_redirects'] is False
        assert json['uses'] == 1
        assert json['bidiGenerateContentSetup']['model'] == 'models/gemini-live-1'
        return type('Reply', (), {'status_code': 200,
                                  'json': lambda _self: {'name': 'auth_tokens/fixture', 'extra': secret}})()

    monkeypatch.setattr(voice_gemini.requests, 'post', mint)
    result = voice_gemini.mint_session('voice_test')
    assert result['token'] == 'auth_tokens/fixture'
    assert secret not in str(result)
