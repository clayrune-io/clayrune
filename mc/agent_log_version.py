"""Publish live chat logs with monotonically increasing cursor epochs."""

import math
import time
from threading import Lock
from typing import Any

# This leaf lock covers in-memory log state only. Callers can hold the project
# manager lock, but readers never take it, and no I/O runs under this lock.
lock = Lock()
_last_epoch = 0.0


def _next_epoch(*floors: float) -> float:
    global _last_epoch
    # A process-wide floor covers a session id temporarily absent from the
    # registry. Restored rows also supply the floor saved by the old process.
    _last_epoch = max(time.time(), math.nextafter(max(_last_epoch, *floors), math.inf))
    return _last_epoch


def publish(sessions: dict, sid: str, row: dict[str, Any]) -> None:
    """Publish a new log before a stream can take a cursor into it."""
    with lock:
        current = sessions.get(sid)
        if current is not row or not row.get('log_epoch'):
            row['log_epoch'] = _next_epoch((current or {}).get('log_epoch', 0), row.get('log_epoch', 0))
        sessions[sid] = row


def update_override(row: dict[str, Any], launch: dict[str, Any]) -> None:
    """Keep the shared stub identity and publish its new buffer together."""
    with lock:
        epoch = _next_epoch(row.get('log_epoch', 0), launch.get('log_epoch', 0))
        row.update(launch, log_epoch=epoch)


def replace_trimmed(row: dict[str, Any], lines: list[str], *,
                    original: list[str], length: int, epoch: float) -> None:
    """Swap in a trimmed copy if its source still matches the live log."""
    with lock:
        if row['log_lines'] is original and len(original) == length and row.get('log_epoch', 0) == epoch:
            row.update(log_lines=lines, log_epoch=_next_epoch(epoch))


def prepend(row: dict[str, Any], earlier: list[str]) -> None:
    if earlier:
        with lock:
            row['log_lines'][:0] = earlier
            row['log_epoch'] = _next_epoch(row.get('log_epoch', 0))
