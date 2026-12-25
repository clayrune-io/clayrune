"""Sessions waiting for the Distiller, per project (MC-1179 pass 03, ML22).

One Distiller worker runs per project at a time. A session of the same
project that ends while that worker is busy used to be counted
`skipped_reentrant` and its signals were never extracted (447 of them on the
reviewed install). It is now parked here and the running worker takes it when
it finishes the one in hand.

In memory only: a restart loses what is parked, exactly as it loses the run
in hand. The queue is bounded per project so a stuck worker cannot grow it
without limit; when it is full the OLDEST waiting session is dropped and
handed back to the caller, which logs and counts it.

This module holds no lock. The caller already owns one that covers "is a
worker running for this project" and must hold it across `push` and `pop`, so
a session is never parked after the worker's last look at the queue.
"""
from __future__ import annotations

from collections import deque
from typing import Any

MAX_PENDING_PER_PROJECT = 50


class PendingSessions:
    """FIFO of (session id, payload) per project, one entry per session id."""

    def __init__(self, limit: int = MAX_PENDING_PER_PROJECT) -> None:
        self._limit = max(1, int(limit))
        self._by_project: dict[str, deque[tuple[str, Any]]] = {}

    def push(self, project_id: str, sid: str, payload: Any) -> str | None:
        """Park `sid`. A session already waiting keeps its place and takes the
        newer payload. Returns the session id dropped to make room, or None."""
        q = self._by_project.setdefault(project_id, deque())
        for i, entry in enumerate(q):
            if entry[0] == sid:
                q[i] = (sid, payload)
                return None
        dropped = None
        if len(q) >= self._limit:
            dropped = q.popleft()[0]
        q.append((sid, payload))
        return dropped

    def pop(self, project_id: str) -> tuple[str, Any] | None:
        """The longest-waiting session of the project, or None when empty."""
        q = self._by_project.get(project_id)
        if not q:
            self._by_project.pop(project_id, None)
            return None
        item = q.popleft()
        if not q:
            self._by_project.pop(project_id, None)
        return item

    def waiting(self, project_id: str) -> int:
        return len(self._by_project.get(project_id) or ())

    def clear(self) -> None:
        self._by_project.clear()
