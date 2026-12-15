"""MC-1245 covers parked callbacks without a live store or provider."""
import json

import pytest
from flask import Flask

from mc import delegation_waiting
from mc.blueprints import agent_routes as ar
from mc.delegation_delivery import DeliveryStore, DeliveryUncertain, drain_once
from mc.delegation_settlement import REVIEW_NEEDED, UNCERTAIN_CHECK_SECONDS
from mc.delegation_transcript_reconcile import TranscriptReconciler
from mc.delegation_wake import ABSENT_PARENT_BLOCK, ParentWaker, parent_status_block_message


PROJECT = 'p'
PARENT = 'parent'
FIRST = 'child:turn:1'
LATER = 'child:turn:2'


@pytest.fixture
def setup(tmp_path, monkeypatch):
    now = [1000.0]
    store = DeliveryStore(tmp_path / 'delivery.db', clock=lambda: now[0])
    reconciler = TranscriptReconciler(projects_home=tmp_path / 'profiles')
    monkeypatch.setattr(ar, '_delivery_store', store)
    monkeypatch.setattr(delegation_waiting, '_db_path', store.path)
    return store, reconciler, now


def queue(store, event=FIRST, project=PROJECT):
    payload = {'message': f'[dispatched agent finished] worker [event {event}]\nRESULT BODY',
               'who': 'worker', 'child_session_id': 'child'}
    assert store.enqueue(event, project, PARENT, payload)
    assert store.accept(event, project, PARENT, payload)


def inbox(store, event=FIRST):
    return store.status('inbox', event, PROJECT)


def lose_ack(_row):
    raise DeliveryUncertain('parent stdin write acknowledgment is unknown')


def drain(store, process):
    return drain_once(store, send_outbox=lambda _: None, process_inbox=process)


@pytest.mark.parametrize('legacy', [False, True])
def test_uncertain_callback_expires_to_review_after_evidence_checks(setup, legacy):
    store, reconciler, now = setup
    queue(store)
    drain(store, lose_ack)
    if legacy:
        with store._db() as db:
            db.execute('UPDATE inbox SET next_attempt=3593440144')
        now[0] += UNCERTAIN_CHECK_SECONDS
    else:
        now[0] += UNCERTAIN_CHECK_SECONDS - 1
        assert inbox(store)['next_attempt'] == now[0] + 1
        assert reconciler.tick(store, {}, lambda _: {}, lambda _: []) == 0
        assert inbox(store)['state'] == 'uncertain'
        now[0] += 1

    # The deadline triggers a last check before the ordinary full-scan gate.
    assert reconciler.tick(store, {}, lambda _: {}, lambda _: []) == 1
    parked = inbox(store)
    assert (parked['state'], parked['check_status'], parked['next_attempt']) == (
        'recovery_required', REVIEW_NEEDED, now[0])
    assert parked['attempts'] == 1
    assert reconciler.tick(store, {}, lambda _: {}, lambda _: []) == 0
    assert store.claim_inbox() is None
    assert inbox(store) == parked


def test_parked_callback_does_not_delay_the_next_event_for_the_same_parent(setup):
    store, _, _ = setup
    queue(store)
    drain(store, lose_ack)
    queue(store, LATER)
    handed = []

    def process(row):
        handed.append(row['event_id'])
        assert row['parent_session_id'] == PARENT
        return {'stdin_write_ack': 'written'}

    drain(store, process)
    assert handed == [LATER]
    assert inbox(store, LATER)['state'] == 'submitted'
    assert inbox(store)['state'] == 'uncertain'


def test_saved_chat_gets_review_and_delivery_failure_without_a_live_parent(setup, monkeypatch):
    store, reconciler, now = setup
    queue(store)
    drain(store, lose_ack)
    now[0] += UNCERTAIN_CHECK_SECONDS
    reconciler.tick(store, {}, lambda _: {}, lambda _: [])
    queue(store, LATER)
    claim = store.claim_inbox()
    store.finish_inbox(LATER, claim['fence_token'], parent_status_block_message('error'), state='blocked')
    queue(store, 'foreign:turn:1', project='foreign')
    monkeypatch.setattr(ar, 'agent_sessions', {})
    monkeypatch.setattr(ar, 'load_project', lambda project: {'id': project})
    monkeypatch.setattr(ar, '_get_condense_status', lambda _: {})
    app = Flask(__name__)
    app.register_blueprint(ar.bp)
    client = app.test_client()

    result = client.get('/api/project/p/agent/status').get_json()
    assert result['sessions'] == []
    reports = result['reports_waiting_by_parent'][PARENT]
    assert [r['event_id'] for r in reports] == [FIRST, LATER]
    assert [(r['stage'], r['retry_action']) for r in reports] == [('review', ''), ('failed', 'retry')]
    assert 'RESULT BODY' not in json.dumps(result)
    assert store.mark_handled(FIRST, PROJECT)
    result = client.get('/api/project/p/agent/status').get_json()
    assert [r['event_id'] for r in result['reports_waiting_by_parent'][PARENT]] == [LATER]


def test_only_proven_pre_handoff_failures_rearm_and_require_a_live_parent(setup, monkeypatch):
    store, reconciler, now = setup
    queue(store)
    drain(store, lose_ack)
    now[0] += UNCERTAIN_CHECK_SECONDS
    reconciler.tick(store, {}, lambda _: {}, lambda _: [])
    queue(store, LATER)
    claim = store.claim_inbox()
    with store._db() as db:
        db.execute('UPDATE inbox SET attempts=? WHERE event_id=?', (store.max_attempts - 1, LATER))
    store.finish_inbox(LATER, claim['fence_token'], 'parent durable outcome is ambiguous: stopped')
    assert inbox(store, LATER)['state'] == 'recovery_required'

    sessions = {}
    monkeypatch.setattr(ar, 'agent_sessions', sessions)
    monkeypatch.setattr(ar, '_revive_parent_for_delegation',
                        lambda *_args, **_kw: pytest.fail('recovery must never cold-revive the parent'))
    waker = ParentWaker()
    assert waker.tick(store, sessions) == 0
    sessions[PARENT] = {'project_id': PROJECT, 'status': 'running'}
    assert waker.tick(store, sessions) == 0
    sessions[PARENT]['status'] = 'idle'
    assert waker.tick(store, sessions) == 1
    assert inbox(store)['state'] == 'recovery_required'
    assert inbox(store, LATER)['live_parent_only'] == 1

    # The parent can disappear after the re-arm, even across a store reopen.
    sessions.clear()
    reopened = DeliveryStore(store.path, clock=store.clock)
    monkeypatch.setattr(ar, '_delivery_store', reopened)
    drain(reopened, ar._process_inbox)
    assert inbox(reopened, LATER)['last_error'] == ABSENT_PARENT_BLOCK
    assert inbox(reopened, LATER)['state'] == 'blocked'
    assert waker.tick(reopened, sessions) == 0

    sessions[PARENT] = {'project_id': PROJECT, 'status': 'completed'}
    assert waker.tick(reopened, sessions) == 1
    drain(reopened, lambda row: {'stdin_write_ack': 'written'})
    assert inbox(reopened, LATER)['state'] == 'submitted'
    assert inbox(reopened)['state'] == 'recovery_required'
