"""Desk campaign page: the conversation with the campaign's agent.

The agent box on a campaign page used to say "Not connected to the agent yet".
This module is the chat behind it, and it is the SAME engine as the Studio chat
(`mc/desk_story_chat.py`): the bounded `desk_story._call_model` research seam, the same
agent record read, the same "an agent that no longer resolves is a 404, never a
quiet fall back". The user writes a message, the agent answers in PROSE; a
question, an opinion, "why did post 2 fail" all get an answer and change nothing.

ROUTES (registered on the desk blueprint, like `desk_story_chat`):
  GET  /api/desk/campaigns/<id>/chat   the saved thread of the campaign
  POST /api/desk/campaigns/<id>/chat   one turn: the model call, then both turns
                                       are saved

THE THREAD lives INSIDE the campaign record (`camp['chat']`), so it survives a
reload. `update_campaign` has an allowlist that does not name it, so a client
PATCH can never overwrite it, and `v1_campaign` leaves it out of every campaign
the client reads (the thread can be long; it has its own GET).

THE AGENT is the project's `presence.desk_agent`, with a stored campaign pick
(`how.agent`) as fallback: the same precedence the box shows (`deskAgentRef` in
`static/js/desk-v1-kit.js`). No project, or no agent anywhere, is a 409 and the
model is not called.

WHAT THE AGENT SEES, as stdin DATA behind the instruction, never joined into it:
the campaign (thesis, goal, cadence, strategy), the accounts it may use, every
piece with each version's state and failure, the engine jobs that belong to the
campaign's pieces (their failures, with the engine's own message, so "why did post
2 fail" is answered from the real error), the suggestions already waiting, the
last `CONTEXT_TURNS` turns of the thread, and the scope the user has selected
(the whole campaign, or one piece, which is then shown in full).

WHAT THE AGENT MAY DO: typed campaign-chat turns may dispatch hired project
agents through the bounded research adapter (mc/desk_dispatch.py). Each launch
is a real Floor session with a receipt card; the existing durable notify inbox
returns results as data without starting another planner turn. If it proposes pieces,
times or a placement, they are saved through the EXISTING suggestions store
(`desk._set_suggestions_in_store`, M10: the same validation an agent's PUT gets, which
refuses any text that names a limit and any account not in the workspace) and a
human accepts them on the Posts / When / Channels stops. The chip under the reply
(`suggested.summary`) is written HERE from what the store accepted. A proposal
that does not validate is not saved: the reply is kept and the turn says why
(`suggest_error`).
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from functools import partial
from typing import Callable, Iterator, Optional

from mc import desk as _desk
from mc import desk_agent_context
from mc import desk_chat_reply as _reply
from mc import desk_dispatch as _dispatch
from mc import desk_dispatch_owner as _owners
from mc import desk_pieces as _pieces
from mc import desk_story as _story
from mc import desk_turn_guard as _guard, desk_suggestion_pieces as _suggestion_pieces
from mc.desk_agent_choice import desk_agent_ref as _agent_ref

PieceError = _pieces.PieceError
MAX_MESSAGE = _reply.MAX_MESSAGE
MAX_TURNS_KEPT = 100
CONTEXT_TURNS = _reply.CONTEXT_TURNS
CONTEXT_TURN_CHARS = _reply.CONTEXT_TURN_CHARS
MOVED = 'the campaign project changed; send a new message'


def _campaign(store: dict, campaign_id) -> dict:
    camp = (store.get('campaigns') or {}).get(campaign_id) if isinstance(campaign_id, str) else None
    if not isinstance(camp, dict):
        raise PieceError('campaign not found', 404)
    return camp


def read_thread(campaign_id: str) -> list[dict]:
    """The saved turns, oldest first; [] for a campaign that never had a chat.
    404 for a campaign that does not exist."""
    with _desk._store_lock:
        camp = _campaign(_desk._read_store(), campaign_id)
        thread = list(camp.get('chat') or [])
    return [_reply._turn_out(t) for t in thread if isinstance(t, dict)]


@contextmanager
def _edit(campaign_id: str, project_id: str) -> Iterator[
    tuple[Callable[[list[dict]], None], Callable[[dict], Optional[dict]]]
]:
    """The save point of a turn. The turn guard is keyed by the project the
    campaign had when the message arrived, so a campaign moved since then is
    covered by another project's turns: check and write under one lock."""
    with _desk._store_lock:
        store = _desk._read_store()
        camp = _campaign(store, campaign_id)
        if camp.get('project_id') != project_id:
            raise PieceError(MOVED, 409)

        def append(turns: list[dict]) -> None:
            thread = [t for t in (camp.get('chat') or []) if isinstance(t, dict)] + turns
            camp['chat'] = thread[-MAX_TURNS_KEPT:]

        def save_suggestions(body: dict) -> Optional[dict]:
            _desk._validate_suggestions_shape(body)
            saved = _desk._set_suggestions_in_store(store, campaign_id, body)
            if saved is not None:
                saved['suggestionCards'] = _suggestion_pieces.projected(store, campaign_id)
            return saved

        yield append, save_suggestions
        _desk._write_store(store)


def chat(campaign_id: str, body, load_project: Callable[[str], Optional[dict]]) -> dict:
    """Run one turn. Raises PieceError (400 bad request, 404 unknown campaign or
    agent, 409 no project / no agent picked / a turn already running on the
    project, 502 the model failed or answered something unusable)."""
    message = _reply.message_from(body)
    with _desk._store_lock:   # fail before the model is paid for
        pid = _campaign(_desk._read_store(), campaign_id).get('project_id')
    project = load_project(pid) if isinstance(pid, str) and pid else None
    if project is None or not isinstance(pid, str):
        raise PieceError('pick a project for this campaign first: the agent works inside one', 409)
    with _guard.project_turn(pid):
        return _answer(campaign_id, body, message, project)


def _answer(campaign_id: str, body, message: str, project: dict) -> dict:
    # Read inside the turn guard: the suggestions the agent sees are the ones
    # its reply will replace.
    with _desk._store_lock:
        camp = json.loads(json.dumps(_campaign(_desk._read_store(), campaign_id)))
    if camp.get('project_id') != project['id']:
        raise PieceError(MOVED, 409)
    ref = _agent_ref(project, camp)
    if not ref:
        raise PieceError(f'no agent picked for {project.get("name") or project.get("id")} yet: pick who plans for this campaign', 409)
    rec = _story._agent(ref, project)
    thread = [t for t in (camp.get('chat') or []) if isinstance(t, dict)]
    pieces = _pieces.list_pieces(campaign_id=campaign_id)
    assert rec is not None  # a non-empty reference resolves or raises
    scope = _reply._scope(body.get('scope'), {p['id'] for p in pieces})
    payload = _reply.campaign_context(camp, project, pieces, thread, message, scope,
                                      limit=CONTEXT_TURNS, chars=CONTEXT_TURN_CHARS)
    with _desk._store_lock:
        shared = desk_agent_context.build(_desk._read_store(), project['id'], camp_id=campaign_id,
                                          focus_id=scope['id'] if scope else None,
                                          chosen_accounts=(camp.get('plan') or {}).get('accounts') or [])
    payload.update({k: shared[k] for k in ('now_local', 'campaigns', 'pieces', 'totals')})
    return _reply.run_reply(ref, rec, project, camp, payload, scope, _owners.Owner('campaign', campaign_id),
                            lambda _: _edit(campaign_id, project['id']), partial(read_thread, campaign_id))


# -- routes ----------------------------------------------------------------------------

def register(bp, load_project: Callable[[str], Optional[dict]]) -> None:
    from flask import jsonify, request
    _dispatch.register(bp, load_project)

    def _fail(e: PieceError):
        out: dict = {'error': str(e)}
        if e.problems:
            out['problems'] = e.problems
        return jsonify(out), e.status

    @bp.route('/api/desk/campaigns/<campaign_id>/chat', methods=['GET'])
    def get_campaign_chat(campaign_id):
        try:
            return jsonify({'thread': read_thread(campaign_id)})
        except PieceError as e:
            return _fail(e)

    @bp.route('/api/desk/campaigns/<campaign_id>/chat', methods=['POST'])
    def post_campaign_chat(campaign_id):
        try:
            return jsonify(chat(campaign_id, request.get_json(silent=True), load_project))
        except PieceError as e:
            return _fail(e)
