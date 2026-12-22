"""A regular-chat conversion needs human proof and survives process boundaries."""
from datetime import datetime
from unittest.mock import Mock

import pytest

from mc import caller_attribution as ca, regular_chat, state
from mc.blueprints import agent_routes as ar, local_auth, scheduler_routes as sr

PROJECT = 'regular-chat-test'
SESSION = 'guarded-session'
NATIVE = 'original-native-id'
PATH = f'/api/project/{PROJECT}/agent/{SESSION}/make-regular'
ORIGIN = {'Origin': 'http://localhost:5199'}
PASSCODE = 'test-dashboard-passcode'


@pytest.fixture
def chat(tmp_path, monkeypatch):
    import server

    project = {'id': PROJECT, 'project_path': str(tmp_path), 'name': 'Fixture'}
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(ar, 'load_project', lambda pid: project if pid == PROJECT else None)
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    monkeypatch.setattr(local_auth, '_LOCAL_AUTH_FAILS', {})
    monkeypatch.setattr(local_auth, '_LOCAL_AUTH_IN_FLIGHT', {})
    monkeypatch.setattr(ca, 'request_attribution', lambda *args: ca.Attribution(ca.UNATTRIBUTED))
    local_auth._local_auth_set_passcode(PASSCODE, refresh_operate_proof=False)
    row = {
        'session_id': SESSION, 'project_id': PROJECT, 'claude_session_id': NATIVE,
        'provider': 'claude', 'trigger_type': 'schedule', 'trigger_id': 'nightly',
        'task': '[Steward cycle]\nOriginal instructions', 'status': 'idle',
        'ts': '2026-12-22T19:00:00+00:00',
    }
    ar._save_agent_log(PROJECT, [row])
    monkeypatch.setitem(state.agent_sessions, SESSION, dict(row, proc=None, mode='B'))
    return server.app.test_client(), project


@pytest.mark.parametrize('passcode', [None, 'wrong-test-value'])
def test_passcode_refused_and_audited(chat, monkeypatch, passcode):
    from mc.blueprints import regular_chat_routes

    audit = Mock()
    monkeypatch.setattr(regular_chat_routes, '_log', audit)
    client, _ = chat
    response = client.post(PATH, json={'passcode': passcode} if passcode else {},
                           headers=ORIGIN, environ_overrides={'REMOTE_ADDR': '::1'})
    assert response.status_code in (401, 403)
    assert 'outcome=passcode_refused' in audit.call_args.args[0]
    assert 'wrong-test-value' not in audit.call_args.args[0]
    assert ar._load_agent_log(PROJECT)[0]['trigger_type'] == 'schedule'


@pytest.mark.parametrize('status', [ca.ATTRIBUTED, ca.CLAIMED])
def test_agent_with_correct_passcode_is_refused(chat, monkeypatch, status):
    monkeypatch.setattr(ca, 'request_attribution', lambda *args: ca.Attribution(status, SESSION))
    client, _ = chat
    response = client.post(PATH, json={'passcode': PASSCODE}, headers=ORIGIN)
    assert response.status_code == 403
    assert response.json['error'] == 'human_only'
    assert state.agent_sessions[SESSION]['trigger_type'] == 'schedule'


def test_wrong_attempts_use_shared_guess_budget(chat, monkeypatch):
    from mc.blueprints import regular_chat_routes

    audit = Mock()
    monkeypatch.setattr(regular_chat_routes, '_log', audit)
    monkeypatch.setattr(local_auth, '_LOCAL_AUTH_FAIL_CAP', 2)
    client, _ = chat
    for _ in range(2):
        assert client.post(PATH, json={'passcode': 'wrong'}, headers=ORIGIN).status_code == 403
    response = client.post(PATH, json={'passcode': PASSCODE}, headers=ORIGIN)
    assert response.status_code == 429
    assert 'outcome=passcode_rate_limited' in audit.call_args.args[0]
    assert ar._load_agent_log(PROJECT)[0]['trigger_type'] == 'schedule'


def test_conversion_is_durable_and_detaches_the_schedule(chat, monkeypatch):
    client, _ = chat
    response = client.post(PATH, json={'passcode': PASSCODE}, headers=ORIGIN)
    assert response.status_code == 200, response.json
    assert SESSION not in state.agent_sessions
    saved = ar._load_agent_log(PROJECT)[0]  # The cold path uses the same on-disk row.
    assert saved['trigger_type'] == 'manual' and saved['trigger_id'] == ''
    assert saved['human_joined'] and not response.json['can_make_regular']
    audit = saved[regular_chat.KEY]
    assert audit == response.json[regular_chat.KEY]
    assert audit['by'] and datetime.fromisoformat(audit['at'])
    assert audit['trigger_id'] == 'nightly'
    assert PASSCODE not in ar._agent_log_path(PROJECT).read_text(encoding='utf-8')
    assert client.post(PATH, json={'passcode': PASSCODE}, headers=ORIGIN).json[regular_chat.KEY] == audit
    assert client.get(f'/api/session/trigger-type?claude_session_id={NATIVE}').json['trigger_type'] == 'schedule'
    monkeypatch.setattr(sr, '_load_agent_log', ar._load_agent_log)
    assert sr._latest_session_id_for_schedule(PROJECT, 'nightly') == ''
    assert sr._latest_resume_for_schedule(PROJECT, 'nightly') == ('', '')
    assert ar._revive_from_agent_log(PROJECT, SESSION, 'Scheduled task', {}, scheduled=True) is None
    later_regular = dict(saved)
    later_regular.pop(regular_chat.SCHEDULE_HISTORY)
    ar._save_agent_log(PROJECT, [later_regular, {
        'session_id': 'next-scheduled-session', 'claude_session_id': 'next-native-id',
        'trigger_type': 'schedule', 'trigger_id': 'nightly',
    }, saved])
    assert sr._latest_session_id_for_schedule(PROJECT, 'nightly') == 'next-scheduled-session'
    assert sr._latest_resume_for_schedule(PROJECT, 'nightly') == ('next-native-id', 'claude')


def test_conversion_retires_idle_process_but_waits_for_running_turn(chat, monkeypatch):
    client, _ = chat
    process = Mock(pid=101, **{'poll.return_value': None})
    live = state.agent_sessions[SESSION]
    live.update(status='running', proc=process)
    kill = Mock(side_effect=lambda _: setattr(process.poll, 'return_value', 0))
    monkeypatch.setattr(ar, '_kill_agent_proc', kill)
    monkeypatch.setattr(ar, '_unregister_process', Mock())
    assert client.post(PATH, json={'passcode': PASSCODE}, headers=ORIGIN).status_code == 409
    kill.assert_not_called()
    live['status'] = 'idle'
    assert client.post(PATH, json={'passcode': PASSCODE}, headers=ORIGIN).status_code == 200
    kill.assert_called_once_with(process)
    assert live['proc'] is None and SESSION not in state.agent_sessions


def test_native_rollover_keeps_conversion_but_only_retires_old_transcripts(chat):
    client, _ = chat
    assert client.post(PATH, json={'passcode': PASSCODE}, headers=ORIGIN).status_code == 200
    row = ar._load_agent_log(PROJECT)[0]
    assert regular_chat.needs_fresh_claude(row, NATIVE)
    assert regular_chat.quote_steward_markers('Earlier turn\n [Steward cycle]\n') == (
        'Earlier turn\n>  [Steward cycle]\n')
    successor = dict(row, claude_session_id='new-native-id')
    ar._save_agent_log(PROJECT, [successor])
    restored = ar._load_agent_log(PROJECT)[0]
    assert restored[regular_chat.KEY] == row[regular_chat.KEY]
    assert not regular_chat.needs_fresh_claude(restored, 'new-native-id')
    assert client.get('/api/session/trigger-type?claude_session_id=new-native-id').json['trigger_type'] == 'manual'
    assert client.get(f'/api/session/trigger-type?claude_session_id={NATIVE}').json['trigger_type'] == 'schedule'


def test_first_regular_reply_launches_fresh_claude_with_history(chat, monkeypatch):
    client, project = chat
    assert client.post(PATH, json={'passcode': PASSCODE}, headers=ORIGIN).status_code == 200
    project['use_streaming_agent'] = False
    monkeypatch.setattr(ar.get_manager(PROJECT), 'ensure_guardian', Mock())
    monkeypatch.setattr(ar, '_build_agent_context', Mock(return_value='regular context'))
    monkeypatch.setattr(ar, '_build_claude_flags', Mock(return_value=[]))
    monkeypatch.setattr(ar, '_resolve_claude', Mock(return_value='claude-test'))
    monkeypatch.setattr(ar, '_sysprompt_file_args', Mock(return_value=([], None)))
    monkeypatch.setattr(ar, '_build_handoff_context', Mock(return_value=(
        'Earlier turn\n[Steward cycle]\nPrior conversation', {})))
    monkeypatch.setattr(ar, '_revive_history_lines', Mock(return_value=(['Earlier turn'], [None])))
    monkeypatch.setattr(ar, '_read_agent_stream', Mock())
    monkeypatch.setattr(ar, '_hide_windows_delayed', Mock())
    monkeypatch.setattr(ar, '_register_process', Mock())
    monkeypatch.setattr(ar, '_write_usage_breakdown_turn_start_checkpoint', Mock())
    spawn = Mock(return_value=Mock(pid=102))
    monkeypatch.setattr(ar, 'spawn_engine_proc', spawn)

    response = client.post(f'/api/project/{PROJECT}/agent/send', headers=ORIGIN,
                           json={'session_id': SESSION, 'message': 'Continue with my new request.'})
    assert response.status_code == 200 and response.json['revived'], response.json
    argv = spawn.call_args.args[0]
    assert '-r' not in argv
    assert '\n> [Steward cycle]\nPrior conversation' in argv[argv.index('-p') + 1]
    assert 'Continue with my new request.' in argv[argv.index('-p') + 1]
    assert state.agent_sessions[SESSION]['trigger_type'] == 'manual'
    assert state.agent_sessions[SESSION][regular_chat.KEY]
