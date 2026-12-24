"""MC-1071: the reroute record survives the chat, and only a rerouted chat shows it.

Real dispatch route, runtime dispatch, agent-log writers, revive and Floor
figure builder. Only the model process and the usage reading are fake.
"""

from datetime import datetime, timedelta, timezone

import pytest

from mc import engine_pace_dispatch as adapter
from mc import pace_route_record as record_mod
from mc.blueprints import floor_routes
from tests.test_revive_notify_carry import CSID, ar, _project  # noqa: F401
from tests.test_runtime_completion_log import env, _log_rows  # noqa: F401
import mc.agent_runtime as agent_runtime_mod

RECORD = {'from': 'global:builder', 'from_name': 'Tobin',
          'to': 'global:alternate', 'to_name': 'Sol_Tobin',
          'reason': 'claude weekly usage 88% exceeds the 85% ceiling'}
LINE = ('Asked for Tobin, moved to Sol_Tobin: '
        'Claude weekly usage 88% exceeds the 85% ceiling')
ALTERNATE = {'scope': 'global', 'name': 'alternate', 'agent_name': 'Sol_Tobin'}


def _characters(tmp_path, monkeypatch, original='claude'):
    from mc import characters
    monkeypatch.setattr(characters, 'GLOBAL_AGENTS_DIR', tmp_path / 'characters')
    characters.write_character('global', 'builder', 'Build', 'Original persona',
                               engine={'provider': original}, agent_name='Tobin')
    characters.write_character('global', 'alternate', 'Build', 'Alternate persona',
                               engine={'provider': 'codex'}, agent_name='Sol_Tobin')


def _dispatch(env, monkeypatch, percent, original='claude', **body):
    """POST the real dispatch route; returns (session_id, runtime handle)."""
    import server
    ar_ = env['ar']
    _characters(env['tmp_path'], monkeypatch, original)
    env['runtime'].name = 'codex'
    agent_runtime_mod.register_runtime(env['runtime'])
    monkeypatch.setattr(ar_, '_allowance_refusal', lambda *a, **k: None)
    monkeypatch.setattr(ar_, '_model_quota_blocked', lambda *a, **k: None)
    monkeypatch.setattr(ar_, '_maybe_isolate_worktree',
                        lambda *a: (str(env['tmp_path']), False))
    monkeypatch.setitem(ar_.state.CONFIG, 'engine_pace_enabled', True)
    monkeypatch.setitem(ar_.state.CONFIG, 'engine_pace_alternates',
                        {'global:builder': 'global:alternate'})
    reading = {'utilization': percent,
               'resets_at': (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}
    # The alternate's vendor (codex) has room; only the requested one is ahead.
    monkeypatch.setattr(adapter, 'provider_usage', lambda provider: {
        provider: reading if provider == original else dict(reading, utilization=10)})
    with server.app.test_client() as client:
        response = client.post('/api/project/proj1/agent/dispatch', json=dict(
            {'task': 'Build the ticket', 'character': 'global:builder'}, **body))
    assert response.status_code == 200, response.get_json()
    sid = response.get_json()['session_id']
    handle = agent_runtime_mod.SessionHandle(
        mc_session_id=sid, provider='codex', mode='A',
        project_path=str(env['tmp_path']), project_id='proj1',
        session_dict=env['sessions'][sid],
        meta={'callbacks': env['runtime'].dispatch_callbacks or {}})
    return sid, handle


def test_reroute_is_saved_and_survives_completion_and_restart(env, monkeypatch):
    sid, handle = _dispatch(env, monkeypatch, 90)
    session = env['sessions'][sid]
    expected = dict(RECORD, reason='claude weekly usage 90% exceeds the 85% ceiling')
    assert session['pace_route'] == expected
    assert _log_rows(env)[0]['pace_route'] == expected

    env['runtime'].run_turn(handle, ['Done.'])
    [row] = _log_rows(env)
    assert row['status'] == 'completed'
    assert row['pace_route'] == expected

    # A server restart keeps only the row; the revived dict has no record.
    revived = {'session_id': sid, 'project_id': 'proj1', 'status': 'idle',
               'provider': 'codex', 'character': row['character']}
    figure = floor_routes._figure(revived)
    assert figure['pace_route']['line'] == (
        'Asked for Tobin, moved to Sol_Tobin: '
        'Claude weekly usage 90% exceeds the 85% ceiling')


# On pace keeps the original agent, so it needs an engine the fake runtime serves.
@pytest.mark.parametrize('percent,original,body', [
    (10, 'codex', {}), (90, 'claude', {'incognito': True})])
def test_on_pace_and_incognito_chats_record_nothing(env, monkeypatch, percent, original, body):
    sid, handle = _dispatch(env, monkeypatch, percent, original, **body)
    env['runtime'].run_turn(handle, ['Done.'])
    assert 'pace_route' not in env['sessions'][sid]
    assert all('pace_route' not in row for row in _log_rows(env))
    assert 'pace_route' not in floor_routes._figure(env['sessions'][sid])


def test_a_revived_claude_chat_keeps_the_line_and_rewrites_the_record(ar, tmp_path, monkeypatch):
    _characters(tmp_path, monkeypatch)
    rows = [{'session_id': 's1', 'claude_session_id': CSID, 'character': ALTERNATE,
             'pace_route': dict(RECORD), 'ts': '2026-12-23T00:00:00Z'}]
    monkeypatch.setattr(ar, '_load_agent_log', lambda pid, **kwargs: rows)
    # The `ar` fixture stubs the persona lookup to None; a real row names one.
    monkeypatch.setattr(ar, '_prior_character', lambda *a, **k: 'global:alternate')

    session = ar._revive_from_agent_log('p1', 's1', 'carry on', _project(tmp_path))

    assert floor_routes._figure(session)['pace_route']['line'] == LINE
    entry = {}
    record_mod.carry_to_row(entry, session, [])
    assert entry['pace_route'] == RECORD


def _chat(**over):
    return dict({'session_id': 'new-sid', 'project_id': 'p1', 'character': ALTERNATE}, **over)


def test_record_follows_the_conversation_and_only_its_agent():
    rows = [{'session_id': 'old-sid', 'claude_session_id': CSID, 'pace_route': RECORD}]
    assert record_mod.find(_chat(_resume_id=CSID), rows) == RECORD
    assert record_mod.find(_chat(claude_session_id=CSID), rows) == RECORD
    assert record_mod.find(_chat(), rows) is None            # another conversation
    assert record_mod.find(_chat(_resume_id=CSID, incognito=True), rows) is None
    other = {'scope': 'global', 'name': 'builder'}
    assert record_mod.find(_chat(_resume_id=CSID, character=other), rows) is None


def test_incognito_row_is_never_stamped():
    entry = {}
    record_mod.carry_to_row(entry, _chat(incognito=True, pace_route=RECORD), [])
    assert entry == {}


def test_floor_reads_the_log_once_for_a_chat_that_was_not_rerouted(monkeypatch):
    reads = []
    monkeypatch.setattr(record_mod, '_saved_rows', lambda pid: reads.append(pid) or [])
    session = _chat()
    for _ in range(3):
        assert record_mod.figure_fields(session) == {}
    assert reads == ['p1']


def test_a_failed_log_read_is_logged_and_retried(monkeypatch):
    logs = []
    monkeypatch.setattr(record_mod, '_log', lambda message, **kw: logs.append(message))

    def fail(pid):
        raise OSError('locked')

    monkeypatch.setattr(record_mod, '_saved_rows', fail)
    session = _chat()
    assert record_mod.figure_fields(session) == {}
    assert 'locked' in logs[0]
    monkeypatch.setattr(record_mod, '_saved_rows',
                        lambda pid: [{'session_id': 'new-sid', 'pace_route': RECORD}])
    assert record_mod.figure_fields(session)['pace_route']['line'] == LINE
