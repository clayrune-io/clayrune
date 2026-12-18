"""Give a completed parent first claim on its oldest eligible inbox report.

The stream reader only posts a turn boundary. The delivery worker owns the
SQLite claim and pipe acknowledgment, so neither can block the reader that
must keep draining the provider's output.
"""
from __future__ import annotations

from dataclasses import dataclass
from queue import Empty, SimpleQueue
from typing import Any, Mapping

from mc.delegation_delivery import DeliveryStore
from mc.delegation_settlement import REFUSED_BEFORE_HANDOFF
from mc.delegation_wake import (DELIVERABLE_STATUSES, PARENT_STATUS_BLOCK_PREFIX,
                                parent_wait_reason)


def _ready(session: Mapping[str, Any]) -> bool:
    return (not session.get('incognito') and session.get('status') in DELIVERABLE_STATUSES
            and not parent_wait_reason(session))


@dataclass(frozen=True)
class EndedTurn:
    project_id: str
    session_id: str
    session: dict[str, Any]
    attempt_id: str | None

    def still_ready(self, parent: dict[str, Any] | None) -> bool:
        return (parent is not None and parent is self.session and parent.get('project_id') == self.project_id
                and parent.get('_delivery_attempt_id') == self.attempt_id and _ready(parent))

    def claim(self, store: DeliveryStore, sessions: Mapping[str, Any]) -> dict[str, Any] | None:
        if not self.still_ready(sessions.get(self.session_id)):
            return None

        def oldest(db, now):
            # Legacy parent-status refusals predate the explicit check status.
            # A boundary or uncertain state always disqualifies the row.
            return db.execute(
                "SELECT * FROM inbox WHERE project_id=? AND parent_session_id=? "
                "AND lease_until<=? AND handoff_boundary='' AND (state='pending' OR "
                "(state='blocked' AND (check_status=? OR last_error LIKE ?))) "
                "ORDER BY created_at, event_id LIMIT 1",
                (self.project_id, self.session_id, now, REFUSED_BEFORE_HANDOFF,
                 PARENT_STATUS_BLOCK_PREFIX + '%')).fetchone()

        row = store.claim_inbox(select_for_live_parent=oldest)
        if row is not None:
            # Revalidate under the manager lock before the guarded handoff.
            row['_ended_parent_turn'] = self
        return row


class TurnEnds:
    def __init__(self) -> None:
        self._queue: SimpleQueue[EndedTurn | None] = SimpleQueue()

    def offer(self, session: dict[str, Any]) -> None:
        """Called after the reader settles the current turn's status."""
        pid, sid = session.get('project_id'), session.get('session_id')
        if pid and sid and _ready(session):
            self._queue.put(EndedTurn(pid, sid, session, session.get('_delivery_attempt_id')))

    def wait(self, timeout: float) -> EndedTurn | None:
        try:
            return self._queue.get(timeout=timeout)
        except Empty:
            return None

    def wake_for_shutdown(self) -> None:
        self._queue.put(None)


_turn_ends: TurnEnds | None = None


def bind_worker(turn_ends: TurnEnds | None) -> None:
    """Publish the active worker's queue under the delivery lifecycle lock."""
    global _turn_ends
    previous = _turn_ends
    _turn_ends = turn_ends
    if previous is not None and previous is not turn_ends:
        previous.wake_for_shutdown()


def turn_finished(session: dict[str, Any]) -> None:
    """Common server turn-end notification, independent of launch callbacks."""
    turn_ends = _turn_ends
    if turn_ends is not None:
        turn_ends.offer(session)
