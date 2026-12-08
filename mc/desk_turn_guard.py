"""One Desk chat turn per project at a time, for every chat that can write a
campaign's suggestion list.

A suggestion list is replaced whole, from what the agent read when its turn
began. Two turns running at once, in the Desk conversation (B1G) or a campaign
page chat (B1H), would silently drop one of them.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from mc import desk
from mc.desk_pieces import PieceError

BUSY = 'The Desk agent is still answering. Try again when the reply arrives.'
_answering: set[str] = set()  # Guarded by desk._store_lock; process-local.


@contextmanager
def project_turn(project_id: str) -> Iterator[None]:
    """Hold the project's turn for one request; a second sender gets a 409."""
    with desk._store_lock:
        if project_id in _answering:
            raise PieceError(BUSY, 409)
        _answering.add(project_id)
    try:
        yield
    finally:
        with desk._store_lock:
            _answering.remove(project_id)
