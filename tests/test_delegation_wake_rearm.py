"""An inbox-delivered wake re-arms a spawner-owned chain's callback (2026-12-11).

Tilda 7a81d656d053 (spawner 8c446066bcce): turn 2 ended "I'll be woken when the
job finishes" and sent its callback; the job finished, `_process_inbox_locked`
woke her through `agent_followup`, which started the turn HUMAN-owned and left
`_notify_session_sent` set -- so her real final answer logged 'callback
suppressed ... latch already set' and the spawner never heard it.

Sequence under test, through the real `_process_inbox` -> `agent_followup`:
  turn ends, callback sent -> job completes -> inbox wake -> wake turn ends
  -> the spawner gets a SECOND callback (spawner-owned chain), none (human-owned).
"""
import threading
from types import SimpleNamespace

import pytest

from mc import delegation_wake_rearm as wr
from mc.delegation_delivery import DeliveryStore


# ── the pure decision ───────────────────────────────────────────────────────

@pytest.mark.parametrize('session,sender,expected', [
    ({'session_id': 'c', '_notify_session': 'dave'}, 'job:1', True),                # owner absent => spawner's
    ({'session_id': 'c', '_notify_session': 'dave', '_turn_owner': 'spawner'}, 'job:1', True),
    ({'session_id': 'c', '_notify_session': 'dave', '_turn_owner': 'spawner'}, 'grandchild', True),
    ({'session_id': 'c', '_notify_session': 'dave', '_turn_owner': 'human'}, 'job:1', False),  # MC-970
    ({'session_id': 'c', '_notify_session': 'dave', '_turn_owner': 'spawner'}, 'dave', False),  # echo
    ({'session_id': 'c', '_notify_session': ' dave '}, 'dave', False),
    ({'session_id': 'c', '_notify_session': ''}, 'job:1', False),                   # no spawner
    ({'session_id': 'c'}, 'job:1', False),
    ({'session_id': 'c', '_notify_session': 'c'}, 'job:1', False),                  # self
    ({'session_id': 'c', '_notify_session': 'dave'}, None, True),
])
def test_should_rearm_decision(session, sender, expected):
    assert wr.should_rearm(session, sender) is expected


# ── end to end through the inbox ────────────────────────────────────────────

@pytest.fixture
def rig(monkeypatch, tmp_path):
    import tempfile
    import server  # noqa: F401 -- wires the blueprint's global-scope deps
    from flask import Flask
    from mc.blueprints import agent_routes as ar
    # `_wake` registers a live spawner-owned chat. Left behind, it makes every later
    # test in this process look like an unattended caller (403s, MC-1298).
    live = dict(ar.agent_sessions)
    monkeypatch.setattr(ar, '_delegation_app', Flask('test-wake-rearm'))
    monkeypatch.setattr(ar, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(ar, '_model_quota_blocked', lambda *a: '')
    monkeypatch.setattr(ar, 'load_project', lambda pid: {
        'id': pid, 'project_path': tempfile.gettempdir()})
    monkeypatch.setattr(ar, 'get_manager', lambda pid: SimpleNamespace(lock=threading.RLock()))
    monkeypatch.setattr(ar, '_log_agent_activity', lambda *a: None)

    class Runtime:
        def write_followup(self, handle, message):
            handle.session_dict['provider_session_id'] = 'thread'
    monkeypatch.setattr(ar._agent_runtime, 'get_runtime', lambda provider: Runtime())
    store = DeliveryStore(tmp_path / 'delivery.db')
    monkeypatch.setattr(ar, '_delivery_store', store)
    sent = []
    monkeypatch.setattr(ar, '_notify_agent_spawner',
                        lambda pid, nsid, child, summary: sent.append(
                            (nsid, child.get('_delegation_turn', 1), summary)) or True)
    yield ar, store, sent
    ar.agent_sessions.clear()
    ar.agent_sessions.update(live)


def _wake(ar, store, parent, event_id, body):
    """Deliver one inbox row to `parent`, exactly as the delivery loop does."""
    store.enqueue(event_id, 'p', 'child', body)
    store.accept(event_id, 'p', 'child', body)
    row = store.claim_inbox()
    assert row
    ar.agent_sessions['child'] = parent
    ar._process_inbox(row)
    # The turn the wake started is running; nothing else touches it here.
    return parent


def _child(**extra):
    s = {'project_id': 'p', 'session_id': 'child', 'status': 'idle', 'mode': 'A',
         'provider': 'codex', 'agent_model': 'gpt-5.6-luna', 'incognito': False,
         'log_lines': [], '_notify_session': 'dave', 'task': 't'}
    s.update(extra)
    return s


def _job_body():
    return {'message': '[background job finished] job j1 exited (exit code 0)'}


def test_job_wake_after_a_sent_callback_sends_a_second_callback(rig):
    """The bug: turn 1 ended and sent; the job-finished wake turn's end was silent."""
    ar, store, sent = rig
    child = _child()
    ar._allocate_delegation_turn(child)                # turn 1, as dispatch did
    ar._maybe_notify_spawner(child, "I'll be woken when the job finishes")
    assert [s for _, _, s in sent] == ["I'll be woken when the job finishes"]
    assert child['_notify_session_sent'] is True

    _wake(ar, store, child, 'job:j1', _job_body())

    assert not child.get('_notify_session_sent')       # re-armed for the wake turn
    assert child['_turn_owner'] == 'spawner'
    ar._maybe_notify_spawner(child, 'final answer, commit 8350beee')
    assert [s for _, _, s in sent] == ["I'll be woken when the job finishes",
                                        'final answer, commit 8350beee']
    assert sent[1][1] > sent[0][1]                     # fresh durable turn, not deduped


def test_job_wake_on_a_human_owned_chain_stays_silent(rig):
    """MC-970: a job Ron's follow-up started does not announce itself to Dave."""
    ar, store, sent = rig
    child = _child(_turn_owner='human', _notify_session_sent=True)
    ar._allocate_delegation_turn(child)

    _wake(ar, store, child, 'job:j1', _job_body())

    assert child['_notify_session_sent'] is True
    assert child['_turn_owner'] == 'human'
    ar._maybe_notify_spawner(child, 'human-owned answer')
    assert sent == []


def test_grandchild_report_wake_after_a_sent_callback_sends_a_second_callback(rig):
    """Same gap, other inbox source: a child's own child reports into it."""
    ar, store, sent = rig
    child = _child(_notify_session_sent=True)
    ar._allocate_delegation_turn(child)
    body = {'event_id': 'gc:turn:1', 'child_session_id': 'gc', 'who': 'w',
            'status': 'completed', 'task': 't', 'summary': 's',
            'provider': 'codex', 'model': 'm', 'message': 'grandchild done'}

    _wake(ar, store, child, 'gc:turn:1', body)

    assert not child.get('_notify_session_sent')
    ar._maybe_notify_spawner(child, 'merged the grandchild result')
    assert [s for _, _, s in sent] == ['merged the grandchild result']


def test_report_from_its_own_spawner_does_not_rearm(rig):
    """Backlog 95592335 still holds: no ping-pong between mutual spawners."""
    ar, store, sent = rig
    child = _child(_notify_session_sent=True)
    ar._allocate_delegation_turn(child)
    body = {'event_id': 'dave:turn:1', 'child_session_id': 'dave', 'who': 'w',
            'status': 'completed', 'task': 't', 'summary': 's',
            'provider': 'codex', 'model': 'm', 'message': 'callback from dave'}

    _wake(ar, store, child, 'dave:turn:1', body)

    assert child['_notify_session_sent'] is True
    ar._maybe_notify_spawner(child, 'reply to dave')
    assert sent == []


def test_wake_into_a_session_with_no_spawner_arms_nothing(rig):
    ar, store, sent = rig
    child = _child(_notify_session='')
    ar._allocate_delegation_turn(child)

    _wake(ar, store, child, 'job:j1', _job_body())

    ar._maybe_notify_spawner(child, 'answer')
    assert sent == []
