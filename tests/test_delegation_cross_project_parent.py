"""A callback to a parent living in ANOTHER project must be delivered (2026-11-20).

Tobin 8b7efddb0940 (mission_control) was dispatched by Dave 806a6d997103
(clayrune_website). The delivery row carries the CHILD's project, and
_process_inbox_locked compared the live parent's project against it, so the
completion was parked `blocked` ("parent identity/privacy state changed") on the
first attempt, with no retry and nothing shown to the parent.

The guard also stops a dispatch from naming an arbitrary foreign session in
`notify_session`, so cross-project delivery is allowed only to the child's
immutable spawner-of-record. These tests pin both halves: the real parent is
woken under ITS project; a session that merely got named is still refused.
"""
import threading
from contextlib import nullcontext

import pytest
from flask import Flask, jsonify

from mc.blueprints import agent_routes as ar
from mc.delegation_delivery import DeliveryBlocked, DeliveryStore
from mc import delegation_parent_project as dpp
from mc import delegation_settlement as settlement
from mc import delegation_wake as dwk

CHILD_PROJECT = 'mission_control'
PARENT_PROJECT = 'clayrune_website'


class Rig:
    """Store + a fake session table; records which project each hop used."""

    def __init__(self, tmp_path, monkeypatch, *, parent_project=PARENT_PROJECT,
                 child_spawned_by='parent', child_live=True, parent_incognito=False,
                 log_rows=None):
        self.store = DeliveryStore(tmp_path / 'delivery.sqlite3')
        payload = {'event_id': 'child:turn:1', 'child_session_id': 'child', 'who': 'Tobin',
                   'status': 'idle', 'task': 't', 'summary': 's', 'provider': 'claude',
                   'model': '', 'message': 'hello parent'}
        self.store.enqueue('child:turn:1', CHILD_PROJECT, 'parent', payload)
        self.store.accept('child:turn:1', CHILD_PROJECT, 'parent', payload)
        self.row = self.store.claim_inbox()
        assert self.row is not None
        self.managers = []
        self.followups = []
        sessions = {'parent': {'session_id': 'parent', 'project_id': parent_project,
                               'status': 'idle', 'provider': 'claude', 'agent_model': 'sonnet',
                               'incognito': parent_incognito}}
        if child_live:
            sessions['child'] = {'session_id': 'child', 'project_id': CHILD_PROJECT,
                                 '_spawned_by': child_spawned_by, '_notify_session': 'parent'}
        lock = threading.RLock()

        def get_manager(pid):
            self.managers.append(pid)
            return type('M', (), {'lock': lock})()

        def followup(pid):
            self.followups.append(pid)
            return jsonify({'session_id': 'parent'})

        monkeypatch.setattr(ar, '_delivery_store', self.store)
        monkeypatch.setattr(ar, '_delegation_app', Flask('cross-project'))
        monkeypatch.setattr(ar, 'get_manager', get_manager)
        monkeypatch.setattr(ar, 'agent_sessions', sessions)
        monkeypatch.setattr(ar, '_model_quota_blocked', lambda *a: '')
        monkeypatch.setattr(ar, 'agent_followup', followup)
        monkeypatch.setattr(ar, '_load_agent_log',
                            lambda pid: list(log_rows or []) if pid == CHILD_PROJECT else [])

    def deliver(self):
        return ar._process_inbox(self.row)


def test_parent_that_dispatched_the_child_is_woken_under_its_own_project(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    result = rig.deliver()
    assert rig.followups == [PARENT_PROJECT]
    assert set(rig.managers) == {PARENT_PROJECT}  # never the child's lock: no cross-lock nesting
    assert result['parent_session_id'] == 'parent'


def test_spawner_is_read_from_the_log_when_the_child_is_no_longer_live(tmp_path, monkeypatch):
    rows = [{'session_id': 'child', 'ts': '1', 'dispatched_by_session_id': 'parent'}]
    rig = Rig(tmp_path, monkeypatch, child_live=False, log_rows=rows)
    rig.deliver()
    assert rig.followups == [PARENT_PROJECT]


def test_a_foreign_session_that_was_only_named_is_still_blocked(tmp_path, monkeypatch):
    """notify_session in a body can name any session; only the dispatcher counts."""
    rig = Rig(tmp_path, monkeypatch, child_spawned_by='somebody-else')
    with pytest.raises(DeliveryBlocked):
        rig.deliver()
    assert rig.followups == []


def test_unknown_spawner_is_blocked_not_assumed(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch, child_live=False, log_rows=[])
    with pytest.raises(DeliveryBlocked):
        rig.deliver()
    assert rig.followups == []


def test_legacy_re_armable_field_does_not_authorize_a_cross_project_wake(tmp_path, monkeypatch):
    """spawned_by_session_id is overwritten by any send with notify_session (MC-970)."""
    rows = [{'session_id': 'child', 'ts': '1', 'spawned_by_session_id': 'parent',
             'trigger_type': 'dispatch'}]
    rig = Rig(tmp_path, monkeypatch, child_live=False, log_rows=rows)
    with pytest.raises(DeliveryBlocked):
        rig.deliver()
    assert rig.followups == []


def test_incognito_cross_project_parent_is_still_blocked(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch, parent_incognito=True)
    with pytest.raises(DeliveryBlocked):
        rig.deliver()
    assert rig.followups == []


def test_same_project_parent_is_unchanged(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch, parent_project=CHILD_PROJECT, child_spawned_by='')
    rig.deliver()
    assert rig.followups == [CHILD_PROJECT]
    assert set(rig.managers) == {CHILD_PROJECT}


# ── the pure resolver, without Flask ──────────────────────────────────────────

ROW = {'project_id': 'a', 'parent_session_id': 'p', 'event_id': 'c:turn:2'}


def test_resolver_returns_the_row_project_for_a_parent_not_in_memory():
    assert dpp.delivery_project(ROW, {}, {}, lambda *_: 'p') == 'a'


def test_resolver_derives_the_child_id_from_the_event_id_when_the_payload_has_none():
    asked = []
    sessions = {'p': {'project_id': 'b'}}
    out = dpp.delivery_project(ROW, {}, sessions, lambda c, proj: asked.append((c, proj)) or 'p')
    assert out == 'b' and asked == [('c', 'a')]


def test_resolver_does_not_consult_the_spawner_when_the_projects_match():
    def boom(*_):
        raise AssertionError('same-project delivery must not look up the spawner')
    assert dpp.delivery_project(ROW, {}, {'p': {'project_id': 'a'}}, boom) == 'a'


# ── a parent that is NOT in memory (every cross-project parent after a restart) ─

def _cold_rig(tmp_path, monkeypatch, *, spawner='parent', logs=None):
    """Child in CHILD_PROJECT, parent absent from memory, `logs` = {project: rows}."""
    rig = Rig(tmp_path, monkeypatch, child_live=False,
              log_rows=[{'session_id': 'child', 'ts': '1', 'dispatched_by_session_id': spawner}])
    logs = logs if logs is not None else {PARENT_PROJECT: [{'session_id': 'parent', 'ts': '1'}]}
    for pid in logs:
        (tmp_path / f'{pid}_agent_log.json').write_text('[]')
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(ar, '_load_agent_log', lambda pid: (
        [{'session_id': 'child', 'ts': '1', 'dispatched_by_session_id': spawner}]
        if pid == CHILD_PROJECT else list(logs.get(pid, []))))
    ar.agent_sessions.pop('parent', None)
    revived = []
    monkeypatch.setattr(ar, '_revive_parent_for_delegation',
                        lambda pid, sid, msg, p, from_session_id='':
                        revived.append(pid) or {'revived': True, 'parent_session_id': sid})
    return rig, revived


def test_parent_not_in_memory_is_revived_under_the_project_whose_log_holds_it(tmp_path, monkeypatch):
    rig, revived = _cold_rig(tmp_path, monkeypatch)
    rig.deliver()
    assert revived == [PARENT_PROJECT]
    assert set(rig.managers) == {PARENT_PROJECT}


def test_cold_parent_that_was_only_named_is_not_looked_up(tmp_path, monkeypatch):
    rig, revived = _cold_rig(tmp_path, monkeypatch, spawner='somebody-else')
    rig.deliver()
    assert revived == [CHILD_PROJECT]  # old behaviour: revive under the row's project, which blocks


def test_cold_parent_with_unknown_spawner_stays_under_the_row_project(tmp_path, monkeypatch):
    rig, revived = _cold_rig(tmp_path, monkeypatch, spawner='')
    rig.deliver()
    assert revived == [CHILD_PROJECT]


def test_cold_parent_found_in_two_projects_is_ambiguous_and_stays_put(tmp_path, monkeypatch):
    row = [{'session_id': 'parent', 'ts': '1'}]
    rig, revived = _cold_rig(tmp_path, monkeypatch, logs={PARENT_PROJECT: row, 'other': row})
    rig.deliver()
    assert revived == [CHILD_PROJECT]


def test_cold_parent_in_no_log_stays_under_the_row_project(tmp_path, monkeypatch):
    rig, revived = _cold_rig(tmp_path, monkeypatch, logs={PARENT_PROJECT: []})
    rig.deliver()
    assert revived == [CHILD_PROJECT]


def test_resolver_cold_parent_needs_spawner_proof_before_the_durable_lookup():
    def boom(*_):
        raise AssertionError('no durable lookup without spawner proof')
    assert dpp.delivery_project(ROW, {}, {}, lambda *_: 'someone', boom) == 'a'
    assert dpp.delivery_project(ROW, {}, {}, lambda *_: '', boom) == 'a'
    assert dpp.delivery_project(ROW, {}, {}, lambda *_: 'p', lambda sid, home: 'b') == 'b'


# ── the wake: a turn-end in the parent's project re-arms its refused report ───

@pytest.mark.parametrize('dispatched,state', [(True, 'pending'), (False, 'blocked')])
def test_only_the_dispatching_parent_wakes_a_row_of_another_project(tmp_path, monkeypatch,
                                                                    dispatched, state):
    rig = Rig(tmp_path, monkeypatch)
    rig.store.finish_inbox('child:turn:1', rig.row['fence_token'],
                           dwk.parent_status_block_message('error'), state='blocked')
    asked = []
    waker = dwk.ParentWaker()
    for _ in range(3):
        waker.tick(rig.store, ar.agent_sessions,
                   lambda r: asked.append(r['event_id']) or dispatched)
    assert rig.store.status('inbox', 'child:turn:1', CHILD_PROJECT)['state'] == state
    assert asked == ['child:turn:1']  # the log is read once, not on every tick


def test_a_no_from_the_look_up_is_asked_again_after_a_minute(tmp_path, monkeypatch):
    """`_load_agent_log` answers [] when a read fails, so a no can be a misread."""
    rig = Rig(tmp_path, monkeypatch)
    rig.store.finish_inbox('child:turn:1', rig.row['fence_token'],
                           dwk.parent_status_block_message('error'), state='blocked')
    clock, answers, asked = [1000.0], [False, True], []
    monkeypatch.setattr(rig.store, 'clock', lambda: clock[0])
    waker = dwk.ParentWaker()

    def look_up(row):
        asked.append(clock[0])
        return answers.pop(0)

    def state_at(t):
        clock[0] = t
        waker.tick(rig.store, ar.agent_sessions, look_up)
        return rig.store.status('inbox', 'child:turn:1', CHILD_PROJECT)['state']

    assert [state_at(t) for t in (1000.0, 1001.0, 1059.0)] == ['blocked'] * 3
    assert asked == [1000.0]                 # not on every tick
    assert state_at(1060.0) == 'pending'     # the second answer frees the report
    assert asked == [1000.0, 1060.0]


def test_settlement_holds_the_lock_of_the_parents_own_project(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    held = []
    monkeypatch.setattr(settlement, 'evaluate', lambda row, parent: ('delivered', None))
    row = {**rig.row, 'state': 'uncertain'}
    try:
        settlement.settle(rig.store, row, ar.agent_sessions,
                          lambda pid: held.append(pid) or nullcontext())
    except ValueError:
        pass  # only the lock is looked at here
    assert held == [PARENT_PROJECT]
