"""The wake must not replay old child reports as fresh news (Quill, 2026-10-07).

At 09:57:44Z the delegation-wake (289f3a2c) moved three reports from blocked
to pending when parent 5b3e16fd4715 came back to idle: 8b37cedbb088:turn:4 and
:turn:5 (accepted 10-03) and 23646f628ad3:turn:4 (accepted 10-05). Both
children had a LATER turn already submitted to that parent (turn:6 on 10-03,
turn:7 on 10-05), and the message carried no time, so it read as fresh and
told the parent to "continue the work it was part of".

(a) a blocked report with a later turn from the same child already handed to
    the same parent is not replayed;
(b) a blocked report older than AUTO_RETRY_MAX_AGE_S is not replayed;
(c) a report handed over long after it was accepted says when it was queued;
and the once-only retry survives a restart.
"""
import calendar
import re
import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import delegation_delivery as dwd  # noqa: E402
from mc import delegation_wake as dwk  # noqa: E402
from mc.delegation_delivery import (DeliveryBlocked, DeliveryDeferred,  # noqa: E402
                                    DeliveryStore, callback_payload, drain_once)

HOUR = 3600.0


def _ts(y, mo, d, h, mi):
    return float(calendar.timegm((y, mo, d, h, mi, 0, 0, 0, 0)))


class Env:
    def __init__(self, tmp_path, now=1_000_000.0):
        self.now = now
        self.store = DeliveryStore(tmp_path / 'delivery.db', clock=lambda: self.now)
        self.sessions = {'parentA': {'project_id': 'p', 'status': 'error',
                                     'last_status_change_time': 1.0},
                         'parentB': {'project_id': 'p', 'status': 'idle',
                                     'last_status_change_time': 1.0}}
        self.waker = dwk.ParentWaker()
        self.handed = []

    def add(self, event_id, parent='parentA', state=None):
        payload = {'event_id': event_id, 'child_session_id': event_id.split(':turn:')[0],
                   'message': f'report {event_id}'}
        self.store.enqueue(event_id, 'p', parent, payload)
        self.store.accept(event_id, 'p', parent, payload)
        if state:
            self.set(event_id, state=state)

    def set(self, event_id, **cols):
        sets = ','.join(f'{k}=?' for k in cols)
        with sqlite3.connect(self.store.path) as db:
            db.execute(f'UPDATE inbox SET {sets} WHERE event_id=?', (*cols.values(), event_id))

    def block(self, event_id):
        self.set(event_id, state='blocked',
                 last_error=dwk.parent_status_block_message('error'))

    def gate(self, row):
        s = self.sessions[row['parent_session_id']]
        if s['status'] == 'running':
            raise DeliveryDeferred('parent is busy; completion remains pending')
        if s['status'] not in ('idle', 'completed'):
            raise DeliveryBlocked(dwk.parent_status_block_message(s['status']))
        self.handed.append(row['event_id'])
        return {'stdin_write_ack': 'written'}

    def cycle(self, advance=0.0, waker=None):
        self.now += advance
        drain_once(self.store, send_outbox=lambda r: None, process_inbox=self.gate)
        return (waker or self.waker).tick(self.store, self.sessions)

    def parent(self, status, sid='parentA'):
        s = self.sessions[sid]
        s['status'] = status
        s['last_status_change_time'] += 1.0

    def idle_after_a_turn(self, waker=None):
        """A person runs a turn on the errored parent and it ends."""
        self.cycle(waker=waker)          # first sight of every row
        self.parent('running')
        self.cycle(waker=waker)
        self.parent('idle')
        self.cycle(waker=waker)          # the wake decides
        self.cycle(waker=waker)          # the drain hands over whatever it moved

    def row(self, event_id):
        with sqlite3.connect(self.store.path) as db:
            db.row_factory = sqlite3.Row
            return dict(db.execute('SELECT * FROM inbox WHERE event_id=?',
                                   (event_id,)).fetchone())


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


# ── (a) superseded ───────────────────────────────────────────────────────────
@pytest.mark.parametrize('later_state', ['submitted', 'processed'])
def test_blocked_report_with_a_later_turn_already_handed_is_not_replayed(env, later_state):
    env.add('c1:turn:1')
    env.block('c1:turn:1')
    env.add('c1:turn:2', state=later_state)
    env.idle_after_a_turn()
    r = env.row('c1:turn:1')
    assert env.handed == []
    assert r['state'] == 'blocked'
    assert r['last_error'].startswith('superseded by c1:turn:2')
    assert 'a person can still retry it' in r['last_error']


def test_superseded_names_the_newest_handed_turn_and_compares_turns_as_numbers(env):
    env.add('c1:turn:9')
    env.block('c1:turn:9')
    env.add('c1:turn:10', state='submitted')       # '10' < '9' as text
    env.add('c1:turn:12', state='processed')
    env.idle_after_a_turn()
    assert env.row('c1:turn:9')['last_error'].startswith('superseded by c1:turn:12')
    assert env.handed == []


@pytest.mark.parametrize('case', ['other_child', 'other_parent', 'later_not_handed',
                                  'earlier_handed', 'prefix_child'])
def test_only_a_later_handed_turn_of_the_same_child_to_the_same_parent_supersedes(env, case):
    env.add('c1:turn:2')
    env.block('c1:turn:2')
    if case == 'other_child':
        env.add('c2:turn:5', state='submitted')
    elif case == 'other_parent':
        env.add('c1:turn:5', parent='parentB', state='submitted')
    elif case == 'later_not_handed':
        env.add('c1:turn:5', state='uncertain')
    elif case == 'earlier_handed':
        env.add('c1:turn:1', state='processed')
    elif case == 'prefix_child':                    # 'xc1' and 'c1_' must not match 'c1'
        env.add('xc1:turn:5', state='submitted')
        env.add('c1_:turn:5', state='submitted')
    env.idle_after_a_turn()
    assert env.handed == ['c1:turn:2']
    assert env.row('c1:turn:2')['state'] == 'submitted'


def test_superseded_row_is_not_reconsidered_after_a_restart(env):
    env.add('c1:turn:1')
    env.block('c1:turn:1')
    env.add('c1:turn:2', state='submitted')
    env.idle_after_a_turn()
    fresh = dwk.ParentWaker()                        # server restart
    env.idle_after_a_turn(waker=fresh)
    assert env.handed == []
    assert env.row('c1:turn:1')['state'] == 'blocked'


def test_a_person_can_still_retry_a_superseded_report(env):
    env.add('c1:turn:1')
    env.block('c1:turn:1')
    env.add('c1:turn:2', state='submitted')
    env.idle_after_a_turn()
    env.store.retry('inbox', 'c1:turn:1', 'p')
    env.cycle()
    assert env.handed == ['c1:turn:1']


def test_quills_2026_10_07_replay_is_refused(tmp_path):
    """The three rows of the incident, at their real times."""
    env = Env(tmp_path, now=_ts(2026, 10, 3, 10, 47))
    env.add('8b37cedbb088:turn:4')
    env.block('8b37cedbb088:turn:4')
    env.now = _ts(2026, 10, 3, 10, 59)
    env.add('8b37cedbb088:turn:5')
    env.block('8b37cedbb088:turn:5')
    env.now = _ts(2026, 10, 3, 19, 43)
    env.add('8b37cedbb088:turn:6', state='submitted')
    env.now = _ts(2026, 10, 5, 11, 58)
    env.add('23646f628ad3:turn:4')
    env.block('23646f628ad3:turn:4')
    env.now = _ts(2026, 10, 5, 12, 40)
    env.add('23646f628ad3:turn:7', state='submitted')
    env.now = _ts(2026, 10, 7, 9, 57)
    env.idle_after_a_turn()
    assert env.handed == []
    for e, by in (('8b37cedbb088:turn:4', '8b37cedbb088:turn:6'),
                  ('8b37cedbb088:turn:5', '8b37cedbb088:turn:6'),
                  ('23646f628ad3:turn:4', '23646f628ad3:turn:7')):
        r = env.row(e)
        assert r['state'] == 'blocked' and r['last_error'].startswith(f'superseded by {by}'), r


# ── (b) age bound ────────────────────────────────────────────────────────────
def test_blocked_report_older_than_the_window_is_not_replayed(env):
    env.add('c1:turn:1')
    env.block('c1:turn:1')
    env.now += dwk.AUTO_RETRY_MAX_AGE_S + 60
    env.idle_after_a_turn()
    r = env.row('c1:turn:1')
    assert env.handed == []
    assert r['state'] == 'blocked'
    assert 'older than the 12 h auto-retry window' in r['last_error']
    assert r['last_error'].startswith('queued since ')


def test_blocked_report_inside_the_window_is_still_replayed_once(env):
    env.add('c1:turn:1')
    env.block('c1:turn:1')
    env.now += dwk.AUTO_RETRY_MAX_AGE_S - 60
    env.idle_after_a_turn()
    assert env.handed == ['c1:turn:1']


def test_the_window_is_twelve_hours():
    assert dwk.AUTO_RETRY_MAX_AGE_S == 12 * HOUR


# ── once-only retry survives a restart ───────────────────────────────────────
def _block_again(row):
    raise DeliveryBlocked(dwk.parent_status_block_message('error'))


def test_the_once_only_retry_is_not_reset_by_a_restart(env):
    env.add('c1:turn:1')
    env.block('c1:turn:1')
    env.cycle()
    env.parent('idle')
    env.cycle()                                      # wake -> pending
    assert env.row('c1:turn:1')['state'] == 'pending'
    env.gate, gate = _block_again, env.gate
    env.cycle()                                      # drain -> blocked again
    env.gate = gate
    assert env.row('c1:turn:1')['state'] == 'blocked'
    fresh = dwk.ParentWaker()                        # server restart
    env.idle_after_a_turn(waker=fresh)
    env.idle_after_a_turn(waker=fresh)
    assert env.handed == []
    assert env.row('c1:turn:1')['state'] == 'blocked'


def test_an_old_row_waiting_for_review_is_left_alone_with_its_cause(env):
    cause = next(p for p, _, never in dwd._UNCERTAIN_CAUSES if never)
    for event, age in (('c1:turn:1', 0), ('c2:turn:1', dwk.AUTO_RETRY_MAX_AGE_S + 60)):
        env.add(event)
        env.set(event, state='recovery_required', last_error=cause,
                accepted_at=env.now - age)
    env.parent('idle')
    assert env.waker.tick(env.store, env.sessions) == 1
    assert env.row('c1:turn:1')['state'] == 'pending'
    old = env.row('c2:turn:1')
    assert (old['state'], old['last_error']) == ('recovery_required', cause)


# ── (c) queued note ──────────────────────────────────────────────────────────
_FINISHED_RE = re.compile(  # static/js/triggered-collapse.js _FINISHED_RE
    r'^\[dispatched agent finished\]\s+(.+?)\s+\(session\s+[\w-]+\)\s+ended with status=([\w-]+)')


def _real_message():
    child = {'session_id': '8b37cedbb088aaaa', 'status': 'completed', 'task': 'probe',
             'character': {'agent_name': 'Dave'}}
    return callback_payload(child, 'final words', '8b37cedbb088aaaa:turn:4')['message']


def test_fresh_report_is_handed_over_unchanged():
    msg = _real_message()
    accepted = _ts(2026, 10, 7, 9, 0)
    assert dwk.delivery_message(msg, accepted, accepted + dwk.QUEUED_NOTE_AFTER_S) == msg


def test_late_report_says_when_it_was_queued():
    msg = _real_message()
    out = dwk.delivery_message(msg, _ts(2026, 10, 3, 10, 47), _ts(2026, 10, 7, 9, 57))
    first, second, rest = out.split('\n', 2)
    assert first == msg.split('\n', 1)[0]
    assert second == ('[queued since 2026-10-03 10:47Z, delivered 3 d 23 h later. The child '
                      'may have reported again since; check that before acting on this.]')
    assert rest == msg.split('\n', 1)[1]
    assert _FINISHED_RE.match(out)                   # the chat still collapses it


@pytest.mark.parametrize('waited,span', [(6 * 60, '6 min'), (2 * HOUR + 300, '2 h 5 min')])
def test_queued_note_spans(waited, span):
    out = dwk.delivery_message('one line', 1000.0, 1000.0 + waited)
    assert out == f'one line\n[queued since 1970-01-01 00:16Z, delivered {span} later. ' \
                  'The child may have reported again since; check that before acting on this.]'


@pytest.mark.parametrize('accepted', [None, 0, 'x'])
def test_unknown_accept_time_leaves_the_message_alone(accepted):
    assert dwk.delivery_message('m\nn', accepted, 10_000_000.0) == 'm\nn'


def test_process_inbox_hands_the_parent_the_labelled_message(tmp_path, monkeypatch):
    import server  # noqa: F401  (wires agent_routes)
    from mc.blueprints import agent_routes as ar
    now = [_ts(2026, 10, 3, 10, 47)]
    store = DeliveryStore(tmp_path / 'delivery.db', clock=lambda: now[0])
    payload = {'message': '[dispatched agent finished] x (session abc) ended with status=completed.\n\nbody'}
    store.enqueue('c1:turn:1', 'p', 'gone-parent', payload)
    store.accept('c1:turn:1', 'p', 'gone-parent', payload)
    now[0] = _ts(2026, 10, 7, 9, 57)
    row = store.claim_inbox()
    seen = {}
    monkeypatch.setattr(ar, '_delivery_store', store)
    monkeypatch.setattr(dwk.time, 'time', lambda: now[0])
    monkeypatch.setattr(ar, '_revive_parent_for_delegation',
                        lambda pid, sid, message, project, **kw: {'m': seen.setdefault('m', message)})
    ar.agent_sessions.pop('gone-parent', None)
    ar._process_inbox(row)
    assert seen['m'].split('\n')[1].startswith('[queued since 2026-10-03 10:47Z, delivered 3 d 23 h')
