"""A server restart that cuts off a dispatched child must tell its parent.

The boot reconcile flips in_progress agent_log rows to 'interrupted'; before
this, only a live session's end path ever notified the spawner, so a parent
that dispatched with notify_session waited forever. The reconcile now queues a
notice per eligible row and _deliver_restart_interrupt_notices enqueues it on
the durable delegation outbox (after the store exists).
"""
import pytest

from mc.delegation_delivery import DeliveryStore


@pytest.fixture()
def env(monkeypatch, tmp_path):
    import server
    from mc.blueprints import agent_routes as ar
    store = DeliveryStore(tmp_path / 'delivery.db')
    monkeypatch.setattr(ar, '_delivery_store', store)
    logs = {'p1': []}
    monkeypatch.setattr(server, 'load_projects', lambda: [{'id': 'p1'}])
    monkeypatch.setattr(server, '_load_agent_log', lambda pid: logs[pid])
    monkeypatch.setattr(server, '_save_agent_log', lambda pid, log: None)
    server._restart_interrupt_notices.clear()
    yield server, ar, store, logs
    server._restart_interrupt_notices.clear()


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
    server._deliver_restart_interrupt_notices()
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
    server._deliver_restart_interrupt_notices()
    server._reconcile_pending_agent_log_entries()   # row is 'interrupted' now
    server._deliver_restart_interrupt_notices()
    assert len(_outbox(store)) == 1


def test_self_spawned_none(env):
    server, ar, store, logs = env
    logs['p1'] = [_row('same', 'same')]
    server._reconcile_pending_agent_log_entries()
    server._deliver_restart_interrupt_notices()
    assert _outbox(store) == []


def test_no_parent_none(env):
    server, ar, store, logs = env
    logs['p1'] = [_row('orphan', '')]
    server._reconcile_pending_agent_log_entries()
    server._deliver_restart_interrupt_notices()
    assert logs['p1'][0]['status'] == 'interrupted'
    assert _outbox(store) == []


def test_workflow_step_none(env):
    server, ar, store, logs = env
    logs['p1'] = [_row('step1', 'parent1', trigger_type='workflow', trigger_id='run1:stepa')]
    server._reconcile_pending_agent_log_entries()
    server._deliver_restart_interrupt_notices()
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
    server._deliver_restart_interrupt_notices()   # must not raise
    assert [r['status'] for r in logs['p1']] == ['interrupted', 'interrupted']
    assert calls == ['c1', 'c2']   # one failure does not stop the next row
