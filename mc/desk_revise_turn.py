"""The server's record that a writer instruction from a Desk reply was sent.

The review place saves an instruction for the writer on the agent's reply
(`desk_agent_place_review`). The person's press sends it through the revise route,
which names that reply (`desk_turn: {agent_ref, turn_id}`). Dispatch is the moment of
record: the route takes the reply (`desk_revise_launch`), launches, and marks it `sent`
with the session id, all against that turn on the server. A repeat for a reply already sent answers
the first result and launches nothing, so a lost or failed report from the browser
can no longer put the button back.

Saved on the turn as `outcome` (`desk_agent_turn_outcome`):
  {'kind': 'revise', 'status': 'proposed' | 'reserved' | 'launching' | 'sent' | 'failed', 'launch_id'?, 'session_id'?}
(`desk_revise_launch` owns the states)"""
from __future__ import annotations

from typing import NamedTuple

from mc import desk
from mc import desk_agent_thread_store as threads
from mc.desk_pieces import PieceError

RESERVATION_SECONDS = 120   # a reservation that long unsettled died with its request


class Ref(NamedTuple):
    project_id: str
    agent_ref: str
    turn_id: str
    again: bool = False   # the person pressed Send again on a send that could not be confirmed


NOTE_LIMIT = 1000   # the revise route's limit on `note`


def normalize_note(value, limit: int = NOTE_LIMIT) -> str | None:
    """The one form of an instruction, at save and at receipt: trimmed, cut to the
    limit, trimmed again (the cut can leave a space at the end), None when empty."""
    if not isinstance(value, str):
        return None
    out = value.strip()[:limit].strip()
    return out or None


def _turn(store: dict, ref: Ref, version_id: str, note) -> dict:
    thread = threads.record(store, ref.project_id, ref.agent_ref)
    turn = next((t for t in thread['chat'] if t['id'] == ref.turn_id), None) if thread else None
    revise = turn.get('revise') if turn else None
    if turn is None or not isinstance(revise, dict) or revise.get('version_id') != version_id:
        raise PieceError('that reply holds no instruction for this version', 404)
    if note != normalize_note(revise.get('note')):
        raise PieceError('that is not the instruction on that reply', 409)
    if not isinstance(turn.get('outcome'), dict):
        turn['outcome'] = {'kind': 'revise', 'status': 'proposed'}
    return turn


def turn_outcome(store: dict, ref: Ref, version_id: str, note) -> dict:
    """The reply's saved `outcome`, after checking it holds this instruction for this version."""
    return _turn(store, ref, version_id, note)['outcome']


def parse(body: dict, project_id: str | None) -> Ref | None:
    """The reply a revise request names, or None for an ordinary one. Raises PieceError."""
    raw = body.get('desk_turn')
    if raw is None:
        return None
    if (not isinstance(raw, dict) or set(raw) - {'again'} != {'agent_ref', 'turn_id'}
            or not all(isinstance(v, str) and v for k, v in raw.items() if k != 'again')
            or ('again' in raw and raw['again'] is not True)):
        raise PieceError('desk_turn is {agent_ref, turn_id}, and again: true on a Send again', 400)
    if not project_id:
        raise PieceError('this post has no project', 404)
    extra = sorted(k for k, v in body.items() if k not in ('note', 'desk_turn') and v is not None)
    if extra:   # a style, selection or claim changes the writer's brief beyond the saved note
        raise PieceError(f'an instruction from a reply is sent as saved; not with {", ".join(extra)}', 400)
    return Ref(project_id, raw['agent_ref'], raw['turn_id'], raw.get('again') is True)


def first_result(ref: Ref, version_id: str, note) -> dict | None:
    """What the first send of this reply answered, or None when it was not sent."""
    with desk._store_lock:
        turn = _turn(desk._read_store(strict=True), ref, version_id, note)
    outcome = turn['outcome']
    if outcome.get('status') == 'sent':
        return {'ok': True, 'session_id': outcome.get('session_id'), 'repeat': True}
    return None
