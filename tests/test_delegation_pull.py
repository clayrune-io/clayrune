"""Server turn boundaries pull every safe report for that parent, oldest first."""
import threading

import pytest

from mc import delegation_pull, stdin_ack_owner
from mc.delegation_delivery import DeliveryDeferred, DeliveryStore, drain_once
from mc.delegation_wake import UNSETTLED_STDIN_BLOCK
from test_mc1216_stdin_ack_late_write import SlowStdin, _idle_parent_harness
from test_runtime_completion_log import _LiveModeBProc, _result_line


def _accept(store, event, *, project='p', parent='parent'):
    payload = {'message': event, 'child_session_id': event.split(':')[0]}
    store.enqueue(event, project, parent, payload)
    store.accept(event, project, parent, payload)
    sent = store.claim_outbox()
    assert sent['event_id'] == event
    store.ack_outbox(event, sent['fence_token'])


def _park(store, event, state, error, *, check_status='no_boundary', boundary=''):
    with store._db() as db:
        db.execute('UPDATE inbox SET state=?,last_error=?,check_status=?,handoff_boundary=? '
                   'WHERE event_id=?', (state, error, check_status, boundary, event))


def test_mode_b_result_pulls_all_waiting_reports_through_one_real_handoff(tmp_path, monkeypatch):
    import server  # noqa: F401  (wires agent_routes)

    stdin = SlowStdin()
    stdin.release.set()
    ar, parent, _ = _idle_parent_harness(monkeypatch, tmp_path, stdin)
    monkeypatch.setattr(ar, '_delivery_shutdown_requested', threading.Event())
    monkeypatch.setattr(ar, '_log_agent_completion', lambda _: None)
    monkeypatch.setattr(ar, '_unregister_process', lambda _: None)
    turns = delegation_pull.TurnEnds()
    monkeypatch.setattr(delegation_pull, '_turn_ends', turns)
    clock = [1000.0]
    store = DeliveryStore(tmp_path / 'delivery.db', clock=lambda: clock[0])
    monkeypatch.setattr(ar, '_delivery_store', store)
    _accept(store, 'ambiguous:turn:1')
    _park(store, 'ambiguous:turn:1', 'uncertain', 'parent stdin write acknowledgment is unknown')
    _accept(store, 'elsewhere:turn:1', parent='other-parent')
    _accept(store, 'otherproject:turn:1', project='other-project')
    clock[0] += 1
    _accept(store, 'oldest:turn:1')
    _park(store, 'oldest:turn:1', 'blocked', UNSETTLED_STDIN_BLOCK)
    clock[0] += 1
    _accept(store, 'newer:turn:1')
    parent.update(session_id='parent', status='running', _delivery_attempt_id='old-turn')
    checked = []

    def after_result():
        assert parent['status'] == 'idle'
        assert stdin_ack_owner.FLAG not in parent
        assert stdin_ack_owner.OWNER not in parent
        ended = turns.wait(0)
        assert ended is not None

        def claim():
            return ended.claim(store, ar.agent_sessions)

        assert drain_once(store, send_outbox=lambda _: None, process_inbox=ar._process_inbox,
                          claim_inbox=claim) == 2
        assert store.status('inbox', 'oldest:turn:1', 'p')['state'] == 'submitted'
        assert store.status('inbox', 'ambiguous:turn:1', 'p')['state'] == 'uncertain'
        assert store.status('inbox', 'newer:turn:1', 'p')['state'] == 'submitted'
        assert store.status('inbox', 'elsewhere:turn:1', 'p')['state'] == 'pending'
        assert store.status('inbox', 'otherproject:turn:1', 'other-project')['state'] == 'pending'
        assert len(stdin.writes) == 1
        assert 0 < stdin.writes[0].index('oldest:turn:1') < stdin.writes[0].index('newer:turn:1')
        checked.append(True)

    proc = _LiveModeBProc([_result_line()], after_result)
    proc.stdin = stdin
    parent['proc'] = proc
    parent[stdin_ack_owner.FLAG] = True
    parent[stdin_ack_owner.OWNER] = 'previous-pipe'
    ar._read_agent_stream_b(proc, parent)
    assert checked == [True], parent['log_lines']


def test_pull_skips_uncertain_and_handed_off_rows_and_overrides_pending_backoff(tmp_path):
    store = DeliveryStore(tmp_path / 'delivery.db', clock=lambda: 1000.0)
    parent = {'project_id': 'p', 'session_id': 'parent', 'status': 'completed'}
    turns = delegation_pull.TurnEnds()
    turns.offer(parent)
    ended = turns.wait(0)
    sessions = {'parent': parent}
    _accept(store, 'ambiguous:turn:1')
    _park(store, 'ambiguous:turn:1', 'uncertain', UNSETTLED_STDIN_BLOCK)
    _accept(store, 'boundary:turn:1')
    _park(store, 'boundary:turn:1', 'blocked', UNSETTLED_STDIN_BLOCK, boundary='{}')
    assert ended.claim(store, sessions) is None

    _accept(store, 'pending:turn:1')
    with store._db() as db:
        db.execute("UPDATE inbox SET next_attempt=2000 WHERE event_id='pending:turn:1'")
    assert store.claim_inbox() is None
    assert ended.claim(store, sessions)['event_id'] == 'pending:turn:1'
    assert ended.claim(store, sessions) is None
    assert store.claim_inbox() is None


def test_pull_claim_cannot_start_on_a_superseding_turn(tmp_path, monkeypatch):
    from mc.blueprints import agent_routes as ar

    store = DeliveryStore(tmp_path / 'delivery.db')
    parent = {'project_id': 'p', 'session_id': 'parent', 'status': 'completed',
              '_delivery_attempt_id': 'ended-turn'}
    monkeypatch.setattr(ar, 'agent_sessions', {'parent': parent})
    monkeypatch.setattr(ar, '_delivery_store', store)
    monkeypatch.setattr(ar, '_delivery_shutdown_requested', threading.Event())
    _accept(store, 'child:turn:1')
    turns = delegation_pull.TurnEnds()
    turns.offer(parent)
    claim = turns.wait(0).claim(store, ar.agent_sessions)
    parent['_delivery_attempt_id'] = 'new-turn'
    with pytest.raises(DeliveryDeferred, match='parent turn changed'):
        ar._process_inbox(claim)
    assert not store.status('inbox', 'child:turn:1', 'p')['handoff_boundary']


def test_ack_timeout_from_a_finished_turn_cannot_restore_the_flag():
    proc = object()
    parent = {'proc': proc}
    old_write = stdin_ack_owner.AckOwnership(parent, proc)
    stdin_ack_owner.note_turn_complete(parent)
    assert old_write.ack_timed_out()
    assert stdin_ack_owner.FLAG not in parent
    new_write = stdin_ack_owner.AckOwnership(parent, proc)
    assert new_write.ack_timed_out()
    assert parent[stdin_ack_owner.FLAG]
