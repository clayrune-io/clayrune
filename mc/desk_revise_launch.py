"""The durable launch record behind one writer send from a Desk reply.

The record sits on the reply as `outcome` and moves through four durable states:

  reserved   written, the launch call not yet begun. Nothing can have started.
  launching  handed to the dispatcher. A writer may or may not exist.
  sent       settled with the session id.
  failed     the dispatcher raised, or the session it registered never started a process.

The launch id travels on the child session (`trigger_id` is `desk-revise-<launch id>`;
the trigger type is left alone, because attendance and allowance rules key off it).

Missing evidence is ambiguous, never proof of no launch: the agent log is trimmed,
and a crash can fall between the process starting and its session being logged. So
only a record still at `reserved` may launch again on its own. A record at
`launching` asks what started (a live session or an agent-log row carrying the id):
found, it answers with that session; not found, the first send could not be
confirmed and the request is refused (`Unconfirmed`) until a person presses Send
again, which is a deliberate new send under a new launch id (`resent_from` records
the old one). A `failed` record is certain: a plain press launches again.

Saved on the turn as `outcome` (`desk_agent_turn_outcome`): {'kind': 'revise',
'status': 'proposed' | 'reserved' | 'launching' | 'sent' | 'failed', 'launch_id'?,
'resent_from'?, 'session_id'?, 'note'?}"""
from __future__ import annotations

import threading
import uuid
from typing import Callable, NamedTuple

from mc import desk
from mc.desk_pieces import PieceError
from mc.desk_revise_turn import Ref, turn_outcome

STAMP_PREFIX = 'desk-revise-'   # the child's trigger_id; its trigger_type stays the default
UNSETTLED = ('reserved', 'launching', 'sending')   # 'sending' is the name this branch used before the split


def stamp(launch_id: str) -> str:
    return STAMP_PREFIX + launch_id

_launching: set[str] = set()   # launch ids a request in this process is launching right now
_launching_lock = threading.Lock()


class Unconfirmed(PieceError):
    """The first send may have started a writer and nothing can show it did not."""

    def __init__(self, message: str):
        super().__init__(message, 409, code='unconfirmed')


class Decision(NamedTuple):
    session_id: str | None   # set: this reply was already sent as that session
    launch_id: str | None    # set: this request takes the reply and launches under this id


def _live(session_id: str) -> dict | None:
    from mc.blueprints import agent_routes
    session = agent_routes.agent_sessions.get(session_id)
    return session if isinstance(session, dict) else None


def find_session(project_id: str, launch_id: str) -> str | None:
    """The session started under `launch_id`, from live sessions then the agent log.
    Raises when the log cannot be read: an unreadable log is not proof of no launch."""
    from mc.blueprints import agent_routes

    def carries(row) -> bool:
        return isinstance(row, dict) and row.get('trigger_id') == stamp(launch_id)

    for sid, session in list(agent_routes.agent_sessions.items()):
        if carries(session):
            return session.get('session_id') or sid
    for row in agent_routes._load_agent_log(project_id, strict=True) or []:
        if carries(row):
            return row.get('session_id') or None
    return None


def find_start_state(_project_id: str, session_id: str) -> str:
    """'not_started' when the registered session is in error with no process and no
    conversation id (the dispatcher registers the session first, then can fail before
    any process exists); 'started' otherwise, including when the session is not live."""
    session = _live(session_id)
    if (session and session.get('status') == 'error' and not session.get('proc')
            and not session.get('process_alive')
            and not (session.get('provider_session_id') or session.get('claude_session_id'))):
        return 'not_started'
    return 'started'


# Replaced by tests; the agent log and the live registry are the default sources of truth.
lookup: Callable[[str, str], str | None] = find_session
start_state: Callable[[str, str], str] = find_start_state


def _record(**fields) -> dict:
    return {'kind': 'revise', **{k: v for k, v in fields.items() if v is not None}}


def _set(store: dict, outcome: dict, **fields) -> None:
    outcome.clear()
    outcome.update(_record(**fields))
    desk._write_store(store)


def is_repeat(ref: Ref, version_id: str, note) -> bool:
    """Whether this reply already has a send reserved, launching or settled. Read-only: the
    route asks before its setup checks, so a repeat never touches the post. A reply whose
    record cannot be read counts as a repeat (touch nothing)."""
    try:
        with desk._store_lock:
            outcome = turn_outcome(desk._read_store(strict=True), ref, version_id, note)
        launch_id = outcome.get('launch_id')
        with _launching_lock:
            busy = bool(launch_id) and launch_id in _launching
        return busy or outcome.get('status') in ('sent', *UNSETTLED)
    except PieceError:
        return False   # the route answers those on its own
    except Exception:
        return True


def begin(ref: Ref, version_id: str, note) -> Decision:
    """Take the reply for one launch, or answer with the session that already has it.
    Raises PieceError 409 while another request is launching it, `Unconfirmed` when a
    record at `launching` cannot be matched to a session, and any storage failure
    propagates with nothing launched."""
    with desk._store_lock:
        store = desk._read_store(strict=True)
        outcome = turn_outcome(store, ref, version_id, note)
        status = outcome.get('status')
        if status == 'sent':
            return Decision(outcome.get('session_id'), None)
        old = outcome.get('launch_id') if status in UNSETTLED else None
        resent_from = None
        if status in UNSETTLED and not old:
            # A record from before launch ids carried no id to ask about.
            raise PieceError('that instruction was already sent', 409)
        if old:
            with _launching_lock:
                busy = old in _launching
            if busy:
                raise PieceError('that instruction is being sent', 409)
            if status != 'reserved':   # launching: a writer may exist
                try:
                    found = lookup(ref.project_id, old)
                except Exception as e:
                    raise PieceError(f'could not confirm whether that instruction was already sent: {e}', 409)
                if found and start_state(ref.project_id, found) != 'not_started':
                    _set(store, outcome, status='sent', session_id=found,
                         resent_from=outcome.get('resent_from'))
                    return Decision(found, None)
                if not found and not ref.again:
                    raise Unconfirmed('the first send could not be confirmed: a writer may have started. '
                                      'Check, then press Send again to send it once more')
                resent_from = old
        elif status == 'failed':
            resent_from = outcome.get('launch_id')
        launch_id = uuid.uuid4().hex
        _set(store, outcome, status='reserved', launch_id=launch_id, resent_from=resent_from)   # raises: nothing launches
        with _launching_lock:
            _launching.add(launch_id)
        return Decision(None, launch_id)


def _ours(outcome: dict, launch_id: str) -> bool:
    return outcome.get('launch_id') == launch_id


def mark_launching(ref: Ref, version_id: str, note, launch_id: str) -> None:
    """Record, before the launch call, that the dispatcher is about to be handed the
    reply. Raises when it cannot be written: nothing has launched."""
    with desk._store_lock:
        store = desk._read_store(strict=True)
        outcome = turn_outcome(store, ref, version_id, note)
        if not _ours(outcome, launch_id):
            raise PieceError('that instruction was taken by another request', 409)
        _set(store, outcome, status='launching', launch_id=launch_id, resent_from=outcome.get('resent_from'))


def give_back(ref: Ref, version_id: str, note, launch_id: str) -> None:
    """Nothing launched (the call was never made): the reply returns to `proposed`."""
    try:
        with desk._store_lock:
            store = desk._read_store(strict=True)
            outcome = turn_outcome(store, ref, version_id, note)
            if _ours(outcome, launch_id) and outcome.get('status') == 'reserved':
                _set(store, outcome, status='proposed')
    finally:
        with _launching_lock:
            _launching.discard(launch_id)


def settle(ref: Ref, version_id: str, note, launch_id: str, session_id: str, state: str) -> None:
    """Close the record with the dispatcher's real result: `sent` with the session, or
    `failed` when `state` is 'not_started'."""
    try:
        with desk._store_lock:
            store = desk._read_store(strict=True)
            outcome = turn_outcome(store, ref, version_id, note)
            if state == 'not_started':
                _set(store, outcome, status='failed', launch_id=launch_id, note='the writer did not start')
            else:
                _set(store, outcome, status='sent', session_id=session_id, resent_from=outcome.get('resent_from'))
    finally:
        with _launching_lock:
            _launching.discard(launch_id)


def release(ref: Ref, version_id: str, note, launch_id: str) -> str | None:
    """After the launch call raised: the session when one did start (the reply is marked
    sent with it), else the reply is `failed`. When what started cannot be read the record
    stays `launching` and the next request treats it as unconfirmed."""
    try:
        found = lookup(ref.project_id, launch_id)
    except Exception:
        with _launching_lock:
            _launching.discard(launch_id)
        raise
    started = found if found and start_state(ref.project_id, found) != 'not_started' else None
    settle(ref, version_id, note, launch_id, started or '', 'started' if started else 'not_started')
    return started
