"""A dispatched agent parked on a usage limit must tell its spawner, once.

Before this, `hold_completion` made every completion path return before
`_maybe_notify_spawner` could reach the spawner, so a parent whose child waited
for a weekly limit heard nothing for days (competitor watch 2026-12-18).
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mc.state as state  # noqa: E402

state.CONFIG.setdefault('port', 5199)

from mc import limit_resume as lr  # noqa: E402
from mc import limit_resume_dispatch as dispatch  # noqa: E402
from mc.blueprints import agent_routes as ar  # noqa: E402
from mc.delegation_delivery import DeliveryStore  # noqa: E402

RESET = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)
DUE = RESET + timedelta(seconds=120)
CHILD = 'child0123456789'
WAIT_ID = f'{CHILD}:turn:1:limit:{int(RESET.timestamp())}'


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = DeliveryStore(tmp_path / 'delivery.db')
    monkeypatch.setattr(ar, '_delivery_store', s)
    return s


@pytest.fixture
def waits(tmp_path, monkeypatch):
    w = lr.ResumeStore(tmp_path / 'data' / 'limit_resume.json')
    monkeypatch.setattr(lr, '_store', w)
    return w


def _child(**over):
    sess = {'project_id': 'proj', 'session_id': CHILD, '_notify_session': 'parent-1',
            'source': 'agent', 'trigger_type': 'dispatch', 'status': 'error',
            'task': 'fix the cold start', 'provider': 'codex', 'mode': 'B',
            '_delegation_turn': 1, 'log_lines': ['working on it']}
    sess.update(over)
    return sess


def _hit_limit(sess, resets=RESET):
    sess['status'] = 'error'
    lr.observe(sess, {'resets_at': resets.isoformat()})
    return sess


def _outbox(store):
    with store._db() as db:
        return {r['event_id']: json.loads(r['payload'])['payload']
                for r in db.execute('SELECT event_id, payload FROM outbox')}


def _resume(waits, sess, turn):
    """What the scheduler tick and agent_followup do after the reset."""
    claimed = waits.claim(CHILD, datetime(2031, 1, 1, tzinfo=timezone.utc))
    sess['_limit_resume_attempt'] = claimed['attempts']
    lr.new_turn(sess, internal=True)
    sess['_delegation_turn'] = turn
    sess['status'] = 'running'
    assert waits.submitted(CHILD, attempt=claimed['attempts'])


def test_park_tells_the_spawner_once(store, waits):
    sess = _hit_limit(_child())
    ar._maybe_notify_spawner(sess, 'partial')
    ar._maybe_notify_spawner(sess, 'partial')       # the second completion path

    sent = _outbox(store)
    assert list(sent) == [WAIT_ID]
    msg = sent[WAIT_ID]['message']
    assert msg.startswith('[dispatched agent is waiting for a usage limit] ')
    assert CHILD[:12] in msg and 'codex' in msg and 'fix the cold start' in msg
    assert '2030-01-01 12:00 UTC' in msg and '2030-01-01 12:02 UTC' in msg
    assert 'by itself' in msg and 'answer still arrives' in msg
    assert sent[WAIT_ID]['status'] == 'waiting_for_reset'
    assert not sess.get('_notify_session_sent')


def test_process_exit_path_tells_the_spawner_too(store, waits):
    ar._log_agent_completion(_hit_limit(_child()))
    assert list(_outbox(store)) == [WAIT_ID]


def test_final_answer_still_arrives_after_the_resume(store, waits):
    sess = _hit_limit(_child())
    ar._maybe_notify_spawner(sess, 'partial')
    _resume(waits, sess, 2)
    sess['status'] = 'completed'
    ar._maybe_notify_spawner(sess, 'done, persisted the cache')

    sent = _outbox(store)
    assert set(sent) == {WAIT_ID, f'{CHILD}:turn:2'}
    assert sent[f'{CHILD}:turn:2']['message'].startswith('[dispatched agent finished]')
    assert 'persisted the cache' in sent[f'{CHILD}:turn:2']['message']
    assert sess['_notify_session_sent'] is True


@pytest.mark.parametrize('shift, messages', [
    (timedelta(0), 1), (timedelta(minutes=3), 1), (timedelta(hours=5), 2)])
def test_retry_of_the_same_limit_is_quiet_a_later_one_is_not(store, waits, shift, messages):
    sess = _hit_limit(_child())
    ar._maybe_notify_spawner(sess, 'partial')
    _resume(waits, sess, 2)
    _hit_limit(sess, RESET + shift)
    ar._maybe_notify_spawner(sess, 'partial')
    assert sess['status'] == 'waiting_for_reset'
    assert len(_outbox(store)) == messages


def test_restart_does_not_repeat_the_message(store, waits, monkeypatch):
    ar._maybe_notify_spawner(_hit_limit(_child()), 'partial')
    monkeypatch.setattr(lr, '_store', lr.ResumeStore(waits.path))
    rebuilt = dict(lr.store().get(CHILD)['snapshot'], status='waiting_for_reset')
    ar._maybe_notify_spawner(rebuilt, 'partial')
    assert len(_outbox(store)) == 1


def test_crash_between_enqueue_and_mark_does_not_repeat(store, waits, monkeypatch):
    sess = _hit_limit(_child())
    monkeypatch.setattr(waits, 'mark_told', lambda *a: (_ for _ in ()).throw(OSError('disk')))
    ar._maybe_notify_spawner(sess, 'partial')
    monkeypatch.undo()
    monkeypatch.setattr(ar, '_delivery_store', store)
    monkeypatch.setattr(lr, '_store', waits)
    ar._maybe_notify_spawner(sess, 'partial')
    assert list(_outbox(store)) == [WAIT_ID]
    assert waits.get(CHILD)['told_resets_at'] == RESET.isoformat()


def test_failed_enqueue_never_raises_and_the_tick_retries(store, waits, monkeypatch):
    sess = _hit_limit(_child())
    real = store.enqueue
    monkeypatch.setattr(store, 'enqueue', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db')))
    ar._maybe_notify_spawner(sess, 'partial')
    assert sess['status'] == 'waiting_for_reset' and _outbox(store) == {}
    monkeypatch.setattr(store, 'enqueue', real)
    monkeypatch.setitem(ar.agent_sessions, CHILD, sess)
    monkeypatch.setitem(ar.state.CONFIG, 'scheduler_paused', True)   # telling is not resuming
    dispatch.tick(now=DUE)
    dispatch.tick(now=DUE)
    assert list(_outbox(store)) == [WAIT_ID]
    assert waits.get(CHILD)['phase'] == 'waiting'


@pytest.mark.parametrize('over', [
    {'_notify_session': ''}, {'_notify_session': CHILD}, {'incognito': True},
    {'_notify_session_sent': True}, {'_turn_owner': 'human'}])
def test_nobody_to_tell(store, waits, over):
    ar._maybe_notify_spawner(_hit_limit(_child(**over)), 'partial')
    assert not [e for e in _outbox(store) if ':limit:' in e]


def test_desk_sinks_are_skipped(store, waits):
    from mc.desk_dispatch_owner import CAMPAIGN_SINK, PIECE_SINK
    for sink in (CAMPAIGN_SINK, PIECE_SINK):
        ar._maybe_notify_spawner(_hit_limit(_child(_notify_session=sink + 'x')), 'partial')
    assert not [e for e in _outbox(store) if ':limit:' in e]


def test_no_delivery_store_does_not_raise(waits, monkeypatch):
    monkeypatch.setattr(ar, '_delivery_store', None)
    sess = _hit_limit(_child())
    ar._maybe_notify_spawner(sess, 'partial')
    assert sess['status'] == 'waiting_for_reset'


def test_the_message_is_never_read_as_the_persons_words():
    from mc import agent_mail_conversation_line, desk_voice_seed, scribe_user_turn
    prefix = '[dispatched agent is waiting for a usage limit]'
    assert prefix in agent_mail_conversation_line._MACHINE_PREFIXES
    assert prefix in desk_voice_seed._DROP_WHOLE
    assert prefix in scribe_user_turn.CUT_MARKERS
