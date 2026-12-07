"""Authorize reserved Desk callbacks and mark their durable launch records."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import secrets
from threading import Lock
from typing import Iterator

from mc.caller_attribution import _is_loopback
from mc.desk_dispatch_owner import is_desk_sink

HEADER = 'X-Desk-Launch'
_pending: dict[str, tuple[str, dict]] = {}
_lock = Lock()


def _stamp(project_id: str, sink: str) -> str:
    return 'desk-launch:' + hashlib.sha256(f'{project_id}\0{sink}'.encode()).hexdigest()


@contextmanager
def ticket(project_id: str, body: dict) -> Iterator[str]:
    """The dispatch tool issues one ticket for the exact loopback launch."""
    token = secrets.token_urlsafe(32)
    with _lock:
        _pending[token] = (project_id, dict(body))
    try:
        yield token
    finally:
        with _lock:
            _pending.pop(token, None)


def authorize(req, project_id: str, body: dict, sink: str) -> str | None:
    """Return the internal trigger ID, or refuse a Desk sink without a ticket."""
    if not is_desk_sink(sink):
        return ''
    if not _is_loopback(req.remote_addr or ''):
        return None
    token = req.headers.get(HEADER, '')
    with _lock:
        if _pending.get(token) != (project_id, body):
            return None
        del _pending[token]
    # Dispatch persists trigger_type and trigger_id before spawning, including
    # for non-Claude runtimes. HTTP fields never set this Desk launch stamp.
    return _stamp(project_id, sink)


def owns(entry: dict, project_id: str, sink: str) -> bool:
    return (entry.get('trigger_type') == 'dispatch'
            and entry.get('trigger_id') == _stamp(project_id, sink)
            and (entry.get('_notify_session') or entry.get('spawned_by_session_id')) == sink)


def committed_callback(store, event_id: str, project_id: str, sink: str, payload: dict) -> bool:
    """A Desk inbox event must match the server's durable outbox."""
    return not is_desk_sink(sink) or store.committed_payload(event_id, project_id, sink) == payload
