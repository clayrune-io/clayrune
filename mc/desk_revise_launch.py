"""The durable launch record behind one writer send from a Desk reply.

Before a writer is launched for a reply, a record with its own launch id is written
against that reply (`outcome.status == 'sending'`, `launch_id`). If that write fails,
nothing launches. The launch id travels on the child session (its `trigger_id` is
`desk-revise-<launch id>`; the trigger type is left alone, because attendance and
allowance rules key off it), so it is also in the agent log. After the launch the record is settled with the session id (`sent`).

A request that finds an unsettled record never launches on a timer. It asks what
actually started: a live session or an agent-log row carrying that launch id. Found:
it answers with that session and settles the record. Not found, and no request in
this process is still launching it: no writer was ever started (a crash or a lost
write before the launch), so it takes the reply with a new launch id and launches
once. If what started cannot be read, the request is refused and launches nothing.

Saved on the turn as `outcome`
(`desk_agent_turn_outcome`): {'kind': 'revise', 'status': 'proposed' | 'sending' |
'sent' | 'failed', 'launch_id'?, 'session_id'?}"""
from __future__ import annotations

import threading
import uuid
from typing import Callable, NamedTuple

from mc import desk
from mc.desk_pieces import PieceError
from mc.desk_revise_turn import Ref, turn_outcome

STAMP_PREFIX = 'desk-revise-'   # the child's trigger_id; its trigger_type stays the default


def stamp(launch_id: str) -> str:
    return STAMP_PREFIX + launch_id

_launching: set[str] = set()   # launch ids a request in this process is launching right now
_launching_lock = threading.Lock()


class Decision(NamedTuple):
    session_id: str | None   # set: this reply was already sent as that session
    launch_id: str | None    # set: this request takes the reply and launches under this id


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


# Replaced by tests; the agent log is the default source of truth.
lookup: Callable[[str, str], str | None] = find_session


def _write_sent(store: dict, outcome: dict, session_id: str) -> None:
    outcome.clear()
    outcome.update({'kind': 'revise', 'status': 'sent', 'session_id': session_id})
    desk._write_store(store)


def begin(ref: Ref, version_id: str, note) -> Decision:
    """Take the reply for one launch, or answer with the session that already has it.
    Raises PieceError 409 while another request is launching it, and when what
    started cannot be read; any storage failure propagates and nothing launches."""
    with desk._store_lock:
        store = desk._read_store(strict=True)
        outcome = turn_outcome(store, ref, version_id, note)
        status = outcome.get('status')
        if status == 'sent':
            return Decision(outcome.get('session_id'), None)
        old = outcome.get('launch_id') if status == 'sending' else None
        if old:
            with _launching_lock:
                busy = old in _launching
            if busy:
                raise PieceError('that instruction is being sent', 409)
            try:
                found = lookup(ref.project_id, old)
            except Exception as e:
                raise PieceError(f'could not confirm whether that instruction was already sent: {e}', 409)
            if found:
                _write_sent(store, outcome, found)
                return Decision(found, None)
        elif status == 'sending':
            # A record from before launch ids carried no id to ask about.
            raise PieceError('that instruction was already sent', 409)
        launch_id = uuid.uuid4().hex
        outcome.clear()
        outcome.update({'kind': 'revise', 'status': 'sending', 'launch_id': launch_id})
        desk._write_store(store)     # raises: nothing launches
        with _launching_lock:
            _launching.add(launch_id)
        return Decision(None, launch_id)


def settle(ref: Ref, version_id: str, note, launch_id: str, session_id: str | None) -> None:
    """Mark the reply sent with the launched session, or give it back when nothing launched."""
    try:
        with desk._store_lock:
            store = desk._read_store(strict=True)
            outcome = turn_outcome(store, ref, version_id, note)
            if session_id:
                _write_sent(store, outcome, session_id)
            else:
                outcome.clear()
                outcome.update({'kind': 'revise', 'status': 'proposed'})
                desk._write_store(store)
    finally:
        with _launching_lock:
            _launching.discard(launch_id)


def release(ref: Ref, version_id: str, note, launch_id: str) -> str | None:
    """After a launch call raised: the session when one did start (the reply is marked
    sent with it), else the reply is given back. When what started cannot be read the
    record stays `sending`, and the next request reconciles it."""
    try:
        found = lookup(ref.project_id, launch_id)
    except Exception:
        with _launching_lock:
            _launching.discard(launch_id)
        raise
    settle(ref, version_id, note, launch_id, found)
    return found
