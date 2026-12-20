"""A server restart that cuts off a dispatched child must tell its parent.

The boot reconcile flips in_progress agent_log rows to 'interrupted'; before
this, only a live session's end path ever notified the spawner, so a parent
that dispatched with notify_session waited forever. The reconcile now notes each
eligible row and mc/delegation_restart_notice.py puts one notice on the durable
delegation outbox (after the store exists and owed completions are replayed).
"""
import pytest

from mc import agent_shim_completion
from mc.delegation_delivery import WAKE_NOT_OWED_KEY, DeliveryStore


def _note_module():
    from mc import delegation_restart_notice
    return delegation_restart_notice


@pytest.fixture()
def env(monkeypatch, tmp_path):
    import server
    from mc.blueprints import agent_routes as ar
    store = DeliveryStore(tmp_path / 'delivery.db')
    monkeypatch.setattr(ar, '_delivery_store', store)
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path / 'projects')
    (tmp_path / 'projects').mkdir()
    monkeypatch.setattr(agent_shim_completion, 'is_owed', lambda sid, root=None: False)
    monkeypatch.setattr(server, 'load_projects', lambda: [{'id': 'p1'}])
    logs = _Log(ar)
    notice = _note_module()
    notice._pending.clear()
    yield server, ar, store, logs
    notice._pending.clear()


class _Log:
    """The real agent log file of one project, read and written as a list."""

    def __init__(self, ar):
        self.ar = ar

    def __setitem__(self, pid, rows):
        def put(log):
            log[:] = rows
        self.ar._update_agent_log(pid, put)

    def __getitem__(self, pid):
        return self.ar._load_agent_log(pid)


def _row(sid, parent='', **kw):
    r = {'session_id': sid, 'status': 'in_progress', 'task': 'build the thing',
         'spawned_by_session_id': parent, 'provider': 'claude',
         'claude_session_id': 'native-' + sid}
    r.update(kw)
    return r


def _outbox(store):
    with store._db() as db:
        return [dict(r) for r in db.execute(
            'SELECT event_id,parent_session_id,payload FROM outbox')]


def test_row_with_parent_gets_one_notice(env):
    server, ar, store, logs = env
    logs['p1'] = [_row('child1', 'parent1')]
    server._reconcile_pending_agent_log_entries()
    assert logs['p1'][0]['status'] == 'interrupted'
    _note_module().deliver()
    rows = _outbox(store)
    assert len(rows) == 1
    assert rows[0]['parent_session_id'] == 'parent1'
    assert rows[0]['event_id'] == 'child1:turn:1'
    assert 'restarted' in rows[0]['payload'] and 'agent/send' in rows[0]['payload']
    assert 'build the thing' in rows[0]['payload'] and 'native-child1' in rows[0]['payload']


def test_second_boot_does_not_redeliver(env):
    server, ar, store, logs = env
    logs['p1'] = [_row('child1', 'parent1')]
    server._reconcile_pending_agent_log_entries()
    _note_module().deliver()
    server._reconcile_pending_agent_log_entries()   # row is 'interrupted' now
    _note_module().deliver()
    assert len(_outbox(store)) == 1


def test_self_spawned_none(env):
    server, ar, store, logs = env
    logs['p1'] = [_row('same', 'same')]
    server._reconcile_pending_agent_log_entries()
    _note_module().deliver()
    assert _outbox(store) == []


def test_no_parent_none(env):
    server, ar, store, logs = env
    logs['p1'] = [_row('orphan', '')]
    server._reconcile_pending_agent_log_entries()
    _note_module().deliver()
    assert logs['p1'][0]['status'] == 'interrupted'
    assert _outbox(store) == []


def test_workflow_step_none(env):
    server, ar, store, logs = env
    logs['p1'] = [_row('step1', 'parent1', trigger_type='workflow', trigger_id='run1:stepa')]
    server._reconcile_pending_agent_log_entries()
    _note_module().deliver()
    assert logs['p1'][0]['status'] == 'interrupted'
    assert _outbox(store) == []


def test_delivery_raising_does_not_break_reconcile_or_boot(env, monkeypatch):
    server, ar, store, logs = env
    logs['p1'] = [_row('c1', 'parent1'), _row('c2', 'parent2')]
    calls = []

    def boom(*a, **k):
        calls.append(a[2]['session_id'])
        raise RuntimeError('store down')
    monkeypatch.setattr(ar, '_notify_agent_spawner', boom)
    server._reconcile_pending_agent_log_entries()
    _note_module().deliver()   # must not raise
    assert [r['status'] for r in logs['p1']] == ['interrupted', 'interrupted']
    assert calls == ['c1', 'c2']   # one failure does not stop the next row


def test_boot_runs_the_notice_after_the_replay_of_owed_completions():
    import inspect

    import server
    src = inspect.getsource(server.boot)
    assert (src.index("'delegation delivery'") < src.index("'replay pending completions'")
            < src.index("'restart interrupt notices'") < src.index("'workflow run adoption'"))


def _boot(server):
    server._reconcile_pending_agent_log_entries()
    return _note_module().deliver()


def test_a_turn_the_human_typed_is_not_reported(env):
    # MC-970: the spawner got its callback for turn 1; turn 2 is Ron's own.
    server, ar, store, logs = env
    session = {'session_id': 'child1', 'project_id': 'p1', 'status': 'running', 'task': 'x',
               'provider': 'claude', '_notify_session': 'parent1', '_delegation_turn': 2,
               '_notify_session_sent': True}
    ar._log_agent_dispatch_pending(session)
    assert logs['p1'][0][WAKE_NOT_OWED_KEY] is True
    assert _boot(server) == 0 and _outbox(store) == []


def test_the_dispatched_turn_itself_is_reported(env):
    server, ar, store, logs = env
    ar._log_agent_dispatch_pending(
        {'session_id': 'child1', 'project_id': 'p1', 'status': 'running', 'task': 'x',
         'provider': 'claude', '_notify_session': 'parent1', '_delegation_turn': 1})
    assert WAKE_NOT_OWED_KEY not in logs['p1'][0]
    assert _boot(server) == 1 and len(_outbox(store)) == 1


def test_a_turn_that_already_reported_is_left_alone(env):
    # A live Claude chat keeps its in_progress row while it sits idle between turns.
    server, ar, store, logs = env
    logs['p1'] = [_row('child1', 'parent1')]
    child = {'session_id': 'child1', 'status': 'idle', 'provider': 'claude', '_delegation_turn': 1}
    assert ar._notify_agent_spawner('p1', 'parent1', child, 'all done')
    before = _outbox(store)
    assert _boot(server) == 0 and _outbox(store) == before


@pytest.mark.parametrize('why', ['replayed', 'owed', 'waiting_for_reset'])
def test_a_child_that_is_picked_up_at_boot_is_not_reported(env, monkeypatch, why):
    server, ar, store, logs = env
    logs['p1'] = [_row('child1', 'parent1')]
    server._reconcile_pending_agent_log_entries()
    if why == 'replayed':
        logs['p1'] = [dict(logs['p1'][0], status='completed')]
    elif why == 'owed':
        monkeypatch.setattr(agent_shim_completion, 'is_owed', lambda sid, root=None: sid == 'child1')
    else:
        monkeypatch.setitem(ar.agent_sessions, 'child1', {'status': 'waiting_for_reset'})
    assert _note_module().deliver() == 0 and _outbox(store) == []


def test_a_desk_job_keeps_its_one_result(env):
    from mc.desk_dispatch_owner import CAMPAIGN_SINK
    server, ar, store, logs = env
    logs['p1'] = [_row('child1', CAMPAIGN_SINK + 'c1')]
    assert _boot(server) == 0 and _outbox(store) == []
