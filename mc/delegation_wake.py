"""Wake a child's queued report when its parent's turn ends (MC-1063 follow-up).

`_process_inbox` defers a report while the parent is `running` and the store
retries it after 1, 2, 4 ... 128 s, then 300 s. The retry clock cannot see the
parent: a turn that ends one second after a deferral still leaves the report
waiting out the rest of the backoff (2026-10-06, Sol_Tobin -> Dave). And a row
parked `blocked` because the parent was in `error` status stayed parked even
after a person started a turn on that parent and it came back to idle.

`ParentWaker.tick()` runs once per delivery-loop iteration for parents that are
live, idle or completed, and ready for another turn:

- `pending` row with a backoff still running: pull `next_attempt` to now, so
  the next drain hands it over. The defer-while-running rule in
  `_process_inbox` is untouched; if the parent is running again by then the
  row is deferred again.
- Parked rows that failed before handoff: re-arm once, with a live-parent
  requirement that survives the claim. If the parent disappears before the
  claim is handed off, it can wait for the parent to return again.

Two kinds of parked row are NOT re-armed. They keep their state with a reason
that says why, and a person can still retry them (2026-10-07, Quill: three
reports blocked 2-4 days earlier replayed into a parent as fresh news):
- superseded: a later turn from the same child was already submitted or
  processed to the same parent, so this report is old news;
- older than `AUTO_RETRY_MAX_AGE_S` since it was accepted.

A report handed over more than `QUEUED_NOTE_AFTER_S` after it was accepted
says so in its message (`delivery_message`): when it was queued, and that the
child may have reported again since.

Never raises: the delivery loop must survive this.
"""
from __future__ import annotations

import time
from typing import Any, Mapping, Optional

from mc.core import _log
from mc.delegation_delivery import uncertain_cause
from mc.delegation_settlement import waiting_for_human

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


ABSENT_PARENT_BLOCK = parent_status_block_message('absent')
UNSETTLED_STDIN_BLOCK = parent_status_block_message('waiting for stdin acknowledgment')
HUMAN_INPUT_BLOCK = parent_status_block_message('waiting for human input')
STOPPED_PARENT_BLOCK = parent_status_block_message('stopped')


def has_unsettled_stdin(parent: Mapping[str, Any]) -> bool:
    return bool(parent.get('mode') == 'B' and parent.get('process_alive')
                and parent.get('_stdin_write_uncertain'))


def parent_wait_reason(parent: Mapping[str, Any]) -> str:
    if (parent.get('_respawn_in_flight') or parent.get('_interrupting')
            or parent.get('_dispatching_followup') or parent.get('_native_context_pending')
            or parent.get('guardian_state') == 'recovering'
            or parent.get('status') == 'respawning'):
        return parent_status_block_message('respawning')
    if parent.get('status') in ('running', 'starting', 'waiting_for_reset'):
        return parent_status_block_message(parent['status'])
    if waiting_for_human(parent):
        return HUMAN_INPUT_BLOCK
    if has_unsettled_stdin(parent):
        return UNSETTLED_STDIN_BLOCK
    return ''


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


FOREIGN_RECHECK_S = 60.0   # how long a "not the dispatcher" answer is believed


class ParentWaker:
    """Per-loop memory of each queued row's parent state. Not thread-shared."""

    def __init__(self) -> None:
        self._stamp: dict[str, tuple[float, bool]] = {}
        # event_id -> when the dispatcher look-up last said no; None = it said yes
        self._foreign: dict[str, float | None] = {}
        self._last_error = ''

    def tick(self, store, sessions: Mapping[str, Any], dispatched_by_parent=None) -> int:
        """Wake what a parent's turn-end unblocked; returns rows changed.

        `dispatched_by_parent(row)` says whether the row's parent is the one
        that dispatched the child. Only then may the parent live in another
        project than the row (see mc/delegation_parent_project.py).
        """
        try:
            return self._tick(store, sessions, dispatched_by_parent)
        except Exception as e:
            msg = f'{type(e).__name__}: {e}'
            if msg != self._last_error:
                self._last_error = msg
                _log(f'[delegation-wake] tick failed: {msg}', flush=True)
            return 0

    def _tick(self, store, sessions: Mapping[str, Any], dispatched_by_parent) -> int:
        with store._db() as db:
            rows = db.execute(
                "SELECT event_id,project_id,parent_session_id,state,attempts,next_attempt,last_error,"
                "fence_token,handoff_boundary,live_parent_only,accepted_at FROM inbox "
                "WHERE state IN ('pending','blocked','recovery_required')").fetchall()
        now = store.clock()
        live = {r['event_id'] for r in rows}
        for gone in [e for e in self._stamp if e not in live]:
            del self._stamp[gone]
        for gone in [e for e in self._foreign if e not in live]:
            del self._foreign[gone]
        changed = 0
        for r in rows:
            event_id = r['event_id']
            s = sessions.get(r['parent_session_id'])
            if (not isinstance(s, dict) or s.get('incognito')
                    or (s.get('project_id') != r['project_id']
                        and not self._foreign_ok(r, dispatched_by_parent, now))):
                self._stamp.pop(event_id, None)
                continue
            stamp = float(s.get('last_status_change_time') or 0.0)
            status = s.get('status')
            # An old pre-handoff refusal can now use the stopped chat's
            # native resume path. The live-parent fence still applies.
            stopped = status == 'stopped' and (r['state'] == 'pending' or r['last_error'] in
                                              (STOPPED_PARENT_BLOCK, UNSETTLED_STDIN_BLOCK))
            ready = (status in DELIVERABLE_STATUSES or stopped) and not parent_wait_reason(s)
            prev = self._stamp.get(event_id)
            self._stamp[event_id] = (stamp, ready)
            if r['state'] == 'blocked' and r['last_error'] == UNSETTLED_STDIN_BLOCK and self._can_rearm(r):
                # These older rows never reached the parent's pipe. Bring
                # them back into the regular retry queue even if it is busy.
                changed += self._rearm_or_park(store, r, now)
                continue
            if not ready:
                continue
            if r['state'] == 'pending':
                if (prev is not None and (stamp > prev[0] or not prev[1])
                        and r['attempts'] > 0 and r['next_attempt'] > now):
                    changed += self._wake_pending(store, event_id, now)
            elif self._can_rearm(r):
                changed += self._rearm_or_park(store, r, now)
        return changed

    def _foreign_ok(self, row, dispatched_by_parent, now: float) -> bool:
        # A yes is final: who dispatched a child never changes. A no may only
        # mean that the agent log could not be read just then, so it is asked
        # again, but not on every tick.
        event_id = row['event_id']
        if event_id in self._foreign:
            said_no = self._foreign[event_id]
            if said_no is None:
                return True
            if abs(now - said_no) < FOREIGN_RECHECK_S:
                return False
        yes = bool(dispatched_by_parent and dispatched_by_parent(row))
        self._foreign[event_id] = None if yes else now
        return yes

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

    @classmethod
    def _rearm_or_park(cls, store, row, now: float) -> int:
        why = cls._not_replayable(store, row, now)
        if not why:
            return cls._rearm_parked(store, row, now)
        # A row waiting for review keeps its recorded cause: the review reads
        # from it whether the report ever left. It is only left alone here.
        return cls._park(store, row, why) if row['state'] == 'blocked' else 0

    @staticmethod
    def _park(store, row, why: str) -> int:
        # Rewriting the reason takes the row out of `_can_rearm`, so no later
        # tick or restart reconsiders it. A person's retry clears it as before.
        with store._db() as db:
            db.execute('BEGIN IMMEDIATE')
            n = db.execute("UPDATE inbox SET last_error=? WHERE event_id=? AND state=? "
                           "AND fence_token=? AND last_error=? AND handoff_boundary=''",
                           (why[:1000], row['event_id'], row['state'], row['fence_token'],
                            row['last_error'])).rowcount
            db.execute('COMMIT')
        if n:
            _log(f"[delegation-wake] {row['event_id']}: parent is ready again, NOT retrying a "
                 f"parked report: {why}", flush=True)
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
    def _can_rearm(row) -> bool:
        error = row['last_error']
        if row['handoff_boundary'] or (row['live_parent_only'] and error not in
                                      (ABSENT_PARENT_BLOCK, UNSETTLED_STDIN_BLOCK, HUMAN_INPUT_BLOCK,
                                       STOPPED_PARENT_BLOCK)):
            return False
        if row['state'] == 'blocked':
            return is_parent_status_block(error)
        return uncertain_cause(error)[1]

    @staticmethod
    def _rearm_parked(store, row, now: float) -> int:
        # Compare the refused attempt, so a concurrent handoff or review wins.
        with store._db() as db:
            db.execute('BEGIN IMMEDIATE')
            n = db.execute("UPDATE inbox SET state='pending',recovery_required=0,next_attempt=?,"
                           "lease_until=0,last_error='',live_parent_only=1,check_status='' "
                           "WHERE event_id=? AND state=? AND fence_token=? AND last_error=? "
                           "AND handoff_boundary='' AND live_parent_only=?",
                           (now, row['event_id'], row['state'], row['fence_token'],
                            row['last_error'], row['live_parent_only'])).rowcount
            db.execute('COMMIT')
        if n:
            _log(f"[delegation-wake] {row['event_id']}: re-armed a refused report", flush=True)
        return n
