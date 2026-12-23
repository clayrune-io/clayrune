"""Reports that queued up for a busy chat are handed over in one turn
(mc/delegation_batch.py). The pull at a real turn end is covered in
test_delegation_pull.py; here: what may share a turn, and what every row says
afterwards."""
import threading

import pytest

from mc import delegation_batch as batch
from mc.delegation_delivery import DeliveryStore, drain_once
from test_mc1216_stdin_ack_late_write import SlowStdin, _idle_parent_harness


def _report(child, text='done'):
    return (f'[dispatched agent finished] {child} (session {child}) ended with '
            f'status=completed. [event {child}:turn:1]\n\n{text}')


@pytest.fixture
def rig(tmp_path, monkeypatch):
    import server  # noqa: F401  (wires agent_routes)
    stdin = SlowStdin()
    stdin.release.set()
    ar, parent, _ = _idle_parent_harness(monkeypatch, tmp_path, stdin)
    monkeypatch.setattr(ar, '_delivery_shutdown_requested', threading.Event())
    parent['session_id'] = 'parent'
    clock = [1000.0]
    store = DeliveryStore(tmp_path / 'delivery.db', clock=lambda: clock[0])
    monkeypatch.setattr(ar, '_delivery_store', store)

    class Rig:
        def add(self, child, message=None, parent_sid='parent'):
            event = f'{child}:turn:1'
            payload = {'message': message or _report(child), 'child_session_id': child}
            store.enqueue(event, 'p', parent_sid, payload)
            store.accept(event, 'p', parent_sid, payload)
            sent = store.claim_outbox()
            store.ack_outbox(event, sent['fence_token'])
            clock[0] += 1

        def drain(self):
            return drain_once(store, send_outbox=lambda _: None, process_inbox=ar._process_inbox)

        def row(self, child):
            return store.status('inbox', f'{child}:turn:1', 'p')
    r = Rig()
    r.ar, r.parent, r.stdin, r.store = ar, parent, stdin, store
    return r


def test_agent_and_job_reports_share_one_message_and_each_row_is_settled(rig):
    rig.add('a')
    rig.add('job1', '[background job finished] build, exit 0')
    rig.add('b')
    rig.add('other', parent_sid='someone-else')
    assert rig.drain() == 3
    assert len(rig.stdin.writes) == 1
    for child in ('a', 'job1', 'b'):
        assert rig.row(child)['state'] == 'submitted'
    assert rig.row('other')['state'] == 'pending'
    # Agent reports each get their own receipt boundary; a job notice has none.
    assert rig.row('a')['handoff_boundary'] and rig.row('b')['handoff_boundary']
    assert not rig.row('job1')['handoff_boundary']
    # The turn's end is recorded for both reports, each under its own token.
    rig.store.record_turn_completion(rig.parent)
    with rig.store._db() as db:
        rows = db.execute("SELECT fence_token, turn_completion FROM inbox "
                          "WHERE event_id IN ('a:turn:1','b:turn:1')").fetchall()
    assert len(rows) == 2 and all(r['fence_token'] in r['turn_completion'] for r in rows)


def test_first_line_of_every_report_stays_a_line_of_its_own():
    messages = [_report('a'), _report('b'), '[background job finished] x']
    lines = batch.join(messages).splitlines()
    assert lines[0] == messages[0].splitlines()[0]
    assert all(m.splitlines()[0] in lines for m in messages)
    assert batch.join(messages[:1]) == messages[0]


def test_the_spawners_report_never_shares_a_turn_with_another_senders(rig):
    rig.parent['_notify_session'] = 'boss'
    rig.add('a')
    rig.add('boss')
    rig.add('b')
    assert rig.drain() == 2
    assert [rig.row(c)['state'] for c in ('a', 'boss', 'b')] == ['submitted', 'pending', 'submitted']
    assert not rig.parent.get('_notify_session_sent')
    rig.parent['status'] = 'completed'
    assert rig.drain() == 1
    assert rig.row('boss')['state'] == 'submitted'
    assert rig.parent['_notify_session_sent'] is True


def test_the_size_limit_keeps_the_order_and_leaves_the_rest_waiting(rig, monkeypatch):
    monkeypatch.setattr(batch, 'MAX_CHARS', 1500)
    rig.add('a')
    rig.add('big', _report('big', 'x' * 2000))
    rig.add('b')
    assert rig.drain() == 1
    assert [rig.row(c)['state'] for c in ('a', 'big', 'b')] == ['submitted', 'pending', 'pending']
    rig.parent['status'] = 'completed'
    assert rig.drain() == 1      # too long for any batch, still delivered alone
    assert rig.row('big')['state'] == 'submitted'


def test_a_failed_handover_marks_every_row_it_took(rig, monkeypatch):
    def boom(_project):
        raise RuntimeError('provider went away')
    monkeypatch.setattr(rig.ar, 'agent_followup', boom)
    rig.add('a')
    rig.add('b')
    assert rig.drain() == 0
    assert rig.stdin.writes == []
    for child in ('a', 'b'):
        row = rig.row(child)
        assert row['state'] == 'uncertain' and 'provider went away' in row['last_error']


def test_a_busy_chat_takes_none_of_them(rig):
    rig.parent['status'] = 'running'
    rig.add('a')
    rig.add('b')
    assert rig.drain() == 0
    assert [rig.row(c)['state'] for c in ('a', 'b')] == ['pending', 'pending']
