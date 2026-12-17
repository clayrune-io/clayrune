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

Never raises: the delivery loop must survive this.
"""
from __future__ import annotations

from typing import Any, Mapping

from mc.core import _log
from mc.delegation_delivery import uncertain_cause
from mc.delegation_settlement import waiting_for_human

# The blocked reason this module recognises. `_process_inbox` builds its
# message through `parent_status_block_message`, so the two cannot drift.
PARENT_STATUS_BLOCK_PREFIX = 'parent status '
# Session statuses `_process_inbox` accepts a delivery for.
DELIVERABLE_STATUSES = ('idle', 'completed')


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


class ParentWaker:
    """Per-loop memory of each queued row's parent state. Not thread-shared."""

    def __init__(self) -> None:
        self._stamp: dict[str, tuple[float, bool]] = {}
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
            rows = db.execute(
                "SELECT event_id,project_id,parent_session_id,state,attempts,next_attempt,last_error,"
                "fence_token,handoff_boundary,live_parent_only FROM inbox "
                "WHERE state IN ('pending','blocked','recovery_required')").fetchall()
        now = store.clock()
        live = {r['event_id'] for r in rows}
        for gone in [e for e in self._stamp if e not in live]:
            del self._stamp[gone]
        changed = 0
        for r in rows:
            event_id = r['event_id']
            s = sessions.get(r['parent_session_id'])
            if not isinstance(s, dict) or s.get('project_id') != r['project_id'] or s.get('incognito'):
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
                changed += self._rearm_parked(store, r, now)
                continue
            if not ready:
                continue
            if r['state'] == 'pending':
                if (prev is not None and (stamp > prev[0] or not prev[1])
                        and r['attempts'] > 0 and r['next_attempt'] > now):
                    changed += self._wake_pending(store, event_id, now)
            elif self._can_rearm(r):
                changed += self._rearm_parked(store, r, now)
        return changed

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
