"""Wake a child's queued report when its parent's turn ends (MC-1063 follow-up).

`_process_inbox` defers a report while the parent is `running` and the store
retries it after 1, 2, 4 ... 128 s, then 300 s. The retry clock cannot see the
parent: a turn that ends one second after a deferral still leaves the report
waiting out the rest of the backoff (2026-10-06, Sol_Tobin -> Dave). And a row
parked `blocked` because the parent was in `error` status stayed parked even
after a person started a turn on that parent and it came back to idle.

`ParentWaker.tick()` runs once per delivery-loop iteration and acts only on a
parent that CHANGED state since the row was last looked at and is now idle (or
completed, which delivery also accepts):

- `pending` row with a backoff still running: pull `next_attempt` to now, so
  the next drain hands it over. The defer-while-running rule in
  `_process_inbox` is untouched; if the parent is running again by then the
  row is deferred again.
- `blocked` row whose cause is the parent's status (see
  `parent_status_block_message`): move it back to `pending` once. A turn that
  ran proves the parent is alive. If it is refused again it stays `blocked`
  until a person retries it. "Once" is recorded in the delivery database
  (`wake_retried`), so a server restart does not buy another replay.
  Two kinds of blocked row are NOT replayed. They stay `blocked` with a reason
  that says why, and a person can still retry them (2026-10-07, Quill: three
  reports blocked 2-4 days earlier replayed into a parent as fresh news):
  - superseded: a later turn from the same child was already submitted or
    processed to the same parent, so this report is old news;
  - older than `AUTO_RETRY_MAX_AGE_S` since it was accepted.

A report handed over more than `QUEUED_NOTE_AFTER_S` after it was accepted
says so in its message (`delivery_message`): when it was queued, and that the
child may have reported again since.

`uncertain` and `recovery_required` are never touched: the parent may already
have been handed the message, and replaying that needs a person's review.
Transition-driven on purpose -- waking on "parent is idle" every tick would
cancel the backoff for deferrals that have nothing to do with a busy parent
(a stdin write that failed, delivery shutting down).

Never raises: the delivery loop must survive this.
"""
from __future__ import annotations

import time
from typing import Any, Mapping, Optional

from mc.core import _log

# The blocked reason this module recognises. `_process_inbox` builds its
# message through `parent_status_block_message`, so the two cannot drift.
PARENT_STATUS_BLOCK_PREFIX = 'parent status '
# Session statuses `_process_inbox` accepts a delivery for.
DELIVERABLE_STATUSES = ('idle', 'completed')
# A blocked report older than this is not auto-retried. Long enough to cover a
# parent repaired the next morning; past it the parent has almost certainly
# moved on and a person decides. Proposed default; Ron owns the number.
AUTO_RETRY_MAX_AGE_S = 12 * 3600
# A report handed over this long after it was accepted is labelled as queued.
QUEUED_NOTE_AFTER_S = 5 * 60
# States in which an inbox row has already reached the parent.
_HANDED_STATES = ('submitted', 'processed')


def parent_status_block_message(status: Any) -> str:
    return f"{PARENT_STATUS_BLOCK_PREFIX}{status or 'unknown'} cannot accept a delegated completion"


def is_parent_status_block(last_error: Any) -> bool:
    return str(last_error or '').startswith(PARENT_STATUS_BLOCK_PREFIX)


def _utc(ts: float) -> str:
    return time.strftime('%Y-%m-%d %H:%MZ', time.gmtime(float(ts)))


def _span(seconds: float) -> str:
    m = int(max(0.0, seconds) // 60)
    d, m = divmod(m, 1440)
    h, m = divmod(m, 60)
    if d:
        return f'{d} d {h} h'
    if h:
        return f'{h} h {m} min'
    return f'{m} min'


def _turn_of(event_id: str) -> tuple[str, Optional[int]]:
    child, sep, turn = str(event_id).rpartition(':turn:')
    if not sep:
        return '', None
    try:
        return child, int(turn)
    except ValueError:
        return child, None


def delivery_message(message: Any, accepted_at: Any, now: Optional[float] = None) -> str:
    """The callback text to hand the parent, labelled if it sat in the queue.

    The note goes after the first line so `[dispatched agent finished] ...
    ended with status=X.` still opens the message (the chat collapses
    callbacks on that line). The stored payload is untouched: it is the
    event's immutable identity.
    """
    text = str(message or '')
    try:
        accepted = float(accepted_at or 0.0)
    except (TypeError, ValueError):
        return text
    now = time.time() if now is None else float(now)
    waited = now - accepted
    if accepted <= 0 or waited <= QUEUED_NOTE_AFTER_S:
        return text
    note = (f"[queued since {_utc(accepted)}, delivered {_span(waited)} later. The child "
            "may have reported again since; check that before acting on this.]")
    head, nl, rest = text.partition('\n')
    return f'{head}\n{note}{nl}{rest}' if nl else f'{text}\n{note}'


class ParentWaker:
    """Per-loop memory of each queued row's parent state. Not thread-shared."""

    def __init__(self) -> None:
        self._stamp: dict[str, float] = {}   # event_id -> parent's last_status_change_time when last seen
        self._last_error = ''

    def tick(self, store, sessions: Mapping[str, Any]) -> int:
        """Wake what a parent's turn-end unblocked; returns rows changed."""
        try:
            return self._tick(store, sessions)
        except Exception as e:
            msg = f'{type(e).__name__}: {e}'
            if msg != self._last_error:
                self._last_error = msg
                _log(f'[delegation-wake] tick failed: {msg}', flush=True)
            return 0

    def _tick(self, store, sessions: Mapping[str, Any]) -> int:
        with store._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS wake_retried "
                       "(event_id TEXT PRIMARY KEY, retried_at REAL NOT NULL)")
            # A row that left the queue for good no longer needs its marker.
            db.execute("DELETE FROM wake_retried WHERE event_id NOT IN (SELECT event_id "
                       "FROM inbox WHERE state IN ('pending','blocked','dispatch_intent'))")
            rows = db.execute(
                "SELECT event_id,parent_session_id,state,attempts,next_attempt,last_error,"
                "accepted_at FROM inbox WHERE state IN ('pending','blocked')").fetchall()
            retried = {r[0] for r in db.execute("SELECT event_id FROM wake_retried")}
        now = store.clock()
        live = {r['event_id'] for r in rows}
        for gone in [e for e in self._stamp if e not in live]:
            del self._stamp[gone]
        changed = 0
        for r in rows:
            event_id = r['event_id']
            s = sessions.get(r['parent_session_id'])
            if not isinstance(s, dict):
                self._stamp.pop(event_id, None)
                continue
            stamp = float(s.get('last_status_change_time') or 0.0)
            prev = self._stamp.get(event_id)
            self._stamp[event_id] = stamp
            if prev is None or stamp <= prev or s.get('status') not in DELIVERABLE_STATUSES:
                continue
            if r['state'] == 'pending':
                if int(r['attempts']) > 0 and float(r['next_attempt']) > now:
                    changed += self._wake_pending(store, event_id, now)
            elif is_parent_status_block(r['last_error']) and event_id not in retried:
                why = self._not_replayable(store, r, now)
                if why:
                    changed += self._park(store, event_id, r['last_error'], why)
                else:
                    changed += self._retry_blocked(store, event_id, now)
        return changed

    @staticmethod
    def _not_replayable(store, r, now: float) -> str:
        """Why a blocked report must not be replayed, or '' if it may."""
        child, turn = _turn_of(r['event_id'])
        if turn is not None:
            with store._db() as db:
                handed = db.execute(
                    "SELECT event_id FROM inbox WHERE parent_session_id=? AND event_id LIKE ? "
                    f"AND state IN ({','.join('?' * len(_HANDED_STATES))})",
                    (r['parent_session_id'], f'{child}:turn:%', *_HANDED_STATES)).fetchall()
            newer = sorted((t, e) for e, (c, t) in ((h[0], _turn_of(h[0])) for h in handed)
                           if c == child and t is not None and t > turn)
            if newer:
                return (f'superseded by {newer[-1][1]}, already handed to this parent; '
                        'not auto-retried, a person can still retry it')
        accepted = float(r['accepted_at'] or 0.0)
        if accepted and now - accepted > AUTO_RETRY_MAX_AGE_S:
            return (f'queued since {_utc(accepted)}, older than the '
                    f'{AUTO_RETRY_MAX_AGE_S // 3600} h auto-retry window; not auto-retried, '
                    'a person can still retry it')
        return ''

    @staticmethod
    def _park(store, event_id: str, old_error: str, why: str) -> int:
        # Rewriting the reason takes the row out of `is_parent_status_block`,
        # so no later tick or restart reconsiders it. It stays `blocked`; a
        # person's retry clears it as before.
        with store._db() as db:
            db.execute('BEGIN IMMEDIATE')
            n = db.execute("UPDATE inbox SET last_error=? WHERE event_id=? AND state='blocked' "
                           "AND last_error=?", (why[:1000], event_id, old_error)).rowcount
            db.execute('COMMIT')
        if n:
            _log(f'[delegation-wake] {event_id}: parent is idle again, NOT retrying a blocked '
                 f'report: {why}', flush=True)
        return n

    @staticmethod
    def _wake_pending(store, event_id: str, now: float) -> int:
        with store._db() as db:
            db.execute('BEGIN IMMEDIATE')
            n = db.execute("UPDATE inbox SET next_attempt=? WHERE event_id=? "
                           "AND state='pending' AND next_attempt>?",
                           (now, event_id, now)).rowcount
            db.execute('COMMIT')
        if n:
            _log(f'[delegation-wake] {event_id}: parent turn ended, retrying now', flush=True)
        return n

    @staticmethod
    def _retry_blocked(store, event_id: str, now: float) -> int:
        # Guarded on state='blocked' in the statement itself: a row that moved
        # to uncertain/recovery_required since the read must not be replayed.
        # The once-only marker commits in the same transaction as the move.
        with store._db() as db:
            db.execute('BEGIN IMMEDIATE')
            n = db.execute("UPDATE inbox SET state='pending',recovery_required=0,next_attempt=?,"
                           "lease_until=0,last_error='' WHERE event_id=? AND state='blocked'",
                           (now, event_id)).rowcount
            if n:
                db.execute("INSERT OR REPLACE INTO wake_retried(event_id,retried_at) VALUES(?,?)",
                           (event_id, now))
            db.execute('COMMIT')
        if n:
            _log(f'[delegation-wake] {event_id}: parent is idle again, retrying a blocked '
                 f'report once', flush=True)
        return n
