"""Authorize reserved Desk callbacks and mark their durable launch records."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import secrets
from threading import Lock
from typing import Callable, Iterator

from mc.caller_attribution import _is_loopback
from mc.core import _log
from mc.delegation_delivery import DeliveryStore, event_id_for_turn
from mc.desk_dispatch_owner import is_desk_sink

HEADER = 'X-Desk-Launch'
LAUNCH_PREFIX = 'desk-launch:'
# Where a launch row or live session names its callback or its spawner.
SINK_KEYS = ('_notify_session', 'spawned_by_session_id', '_spawned_by', 'dispatched_by_session_id')
_pending: dict[str, tuple[str, dict]] = {}
_lock = Lock()
_outcome_lock = Lock()
REDIRECTED = 'redirected'
REDIRECT_NOTICE = 'This child was redirected from outside the Desk. Its result was not brought back.'


def _stamp(project_id: str, sink: str) -> str:
    return LAUNCH_PREFIX + hashlib.sha256(f'{project_id}\0{sink}'.encode()).hexdigest()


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
            and sink in (entry.get('_notify_session'), entry.get('spawned_by_session_id'),
                         entry.get('_spawned_by'), entry.get('dispatched_by_session_id')))


def redirect_event(child: str) -> str:
    return event_id_for_turn(child, 1) + ':desk-redirected'


def _redirected(store: DeliveryStore, project_id: str, sink: str, child: str) -> bool:
    return store.completion_source_payload(redirect_event(child), project_id, sink) is not None


def redirect(store: DeliveryStore | None, project_id: str, child: str, entry: dict) -> None:
    """Commit the revocation before admitting input to a Desk child.

    The fixed notice is also the durable tombstone. The delivery worker can
    rebuild its outbox after a crash. Keep the launch provenance on the log
    and retire just the live Desk callback, leaving ordinary destinations alone.
    """
    sink = next((entry[key] for key in SINK_KEYS if is_desk_sink(entry.get(key) or '')), '')
    if not sink:
        return
    if store is None:
        raise RuntimeError('Desk callback revocation requires the delegation store')
    with _outcome_lock:
        first = event_id_for_turn(child, 1)
        if (not _redirected(store, project_id, sink, child)
                and not store.completion_source_payload(first, project_id, sink)
                and not store.committed_payload(first, project_id, sink)):
            generation = (entry.get('_delivery_generation') or entry.get('delivery_generation') or 1)
            payload = {'child_session_id': child, 'delivery_generation': generation,
                       'who': 'Desk', 'status': REDIRECTED,
                       'authorized_launch': owns(entry, project_id, sink),
                       'message': REDIRECT_NOTICE, 'summary': REDIRECT_NOTICE}
            store.record_completion_source(redirect_event(child), project_id, sink, payload,
                                           revoke_event_id=first)
            if not _redirected(store, project_id, sink, child):
                raise RuntimeError('Desk callback revocation could not be committed')
        if entry.get('_notify_session') == sink:
            entry['_notify_session'] = ''


def redirect_live(store: DeliveryStore | None, session: dict) -> bool:
    """Return false on a storage failure so the caller can refuse the input."""
    try:
        redirect(store, session.get('project_id', ''), session.get('session_id', ''), session)
        return True
    except Exception as exc:
        _log(f"[desk] callback revocation failed for {session.get('session_id', '')}: {exc}")
        return False


def observe_outside_input(store: DeliveryStore | None, session: dict) -> None:
    """A native CLI wake has already happened, so fail closed in memory too."""
    if not redirect_live(store, session) and is_desk_sink(session.get('_notify_session') or ''):
        session['_notify_session'] = ''


def redirect_resumed_conversation(store: DeliveryStore | None, project_id: str, session_id: str,
                                  native_id: str, sessions: dict, load_log: Callable) -> None:
    """Direct native-history launches can continue a child using a new MC id."""
    def matches(entry: dict) -> bool:
        return bool((session_id and entry.get('session_id') == session_id)
                    or (native_id and (native_id in (entry.get('claude_session_id'),
                                                    entry.get('provider_session_id'))
                                       or native_id in (entry.get('claude_session_ids') or ()))))

    seen = set()
    for entry in list(sessions.values()) + load_log(project_id):
        child = entry.get('session_id')
        if not child or child in seen or entry.get('project_id', project_id) != project_id or not matches(entry):
            continue
        redirect(store, project_id, child, entry)
        seen.add(child)


def without_desk_callback(sink: str) -> str:
    return '' if is_desk_sink(sink) else sink


def finish(store: DeliveryStore, event_id: str, project_id: str, sink: str, payload: dict) -> bool:
    """Settle the original turn only, serialized against the first redirect."""
    child = payload['child_session_id']
    with _outcome_lock:
        if event_id != event_id_for_turn(child, 1) or _redirected(store, project_id, sink, child):
            return True  # No Desk wake is owed, including after completion replay.
        store.record_completion_source(event_id, project_id, sink, payload)
        return store.enqueue_outcome(event_id, project_id, sink, payload) in ('committed', 'duplicate')


def committed_callback(store, event_id: str, project_id: str, sink: str, payload: dict) -> bool:
    """A Desk inbox event must match the server's durable outbox."""
    if not is_desk_sink(sink):
        return True
    child = event_id.split(':turn:', 1)[0]
    with _outcome_lock:
        redirected = _redirected(store, project_id, sink, child)
        allowed = redirect_event(child) if redirected else event_id_for_turn(child, 1)
        return event_id == allowed and store.committed_payload(event_id, project_id, sink) == payload
