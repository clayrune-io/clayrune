"""One continuous Desk conversation for the selected, hired project agent."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from functools import partial
import re
from typing import Callable, Iterator

from mc import desk, desk_agent_attachments, desk_agent_places, desk_agent_thread_store as threads, desk_autopilot, desk_chat_reply as reply
from mc import desk_agent_act_turn, desk_agent_context, desk_dispatch, desk_dispatch_owner, desk_pieces, desk_story, desk_suggestion_pieces, desk_turn_guard
from mc.desk_agent_choice import desk_agent_ref
from mc.desk_pieces import PieceError

SURFACES = frozenset(('home', 'calendar', 'campaign', 'composer', 'piece', 'studio',
                      'storyboard', 'article', 'connections', 'library'))
PIECE_SURFACES = frozenset(('campaign', 'composer', 'piece', 'studio', 'storyboard', 'article'))
CAMPAIGN_SURFACES = PIECE_SURFACES | {'calendar'}
RECORD_ID = re.compile(r'[A-Za-z0-9_-]{1,80}')


def _project(project_id: str, load_project: Callable[[str], dict | None]) -> dict:
    project = load_project(project_id)
    if not project:
        raise PieceError('project not found', 404)
    return project


def _agent(store: dict, project: dict, requested=None) -> tuple[str, dict]:
    presence = store['presences'].get(project['id']) or {}
    ref = desk_agent_ref(project, presence=presence)
    if not ref:
        raise PieceError(f'no Desk agent picked for {project.get("name") or project["id"]} yet', 409)
    if requested is not None and requested != ref:
        raise PieceError('the Desk agent changed; reload the conversation before sending', 409)
    rec = desk_story._agent(ref, project)
    if rec is None or ref not in desk_dispatch.roster(project):
        raise PieceError('the selected Desk agent is no longer hired on this project', 409)
    return ref, rec


def _record_id(raw, key: str) -> str | None:
    value = raw.get(key)
    if value is not None and (not isinstance(value, str) or not RECORD_ID.fullmatch(value)):
        raise PieceError(f'{key} must be a Desk record id', 400)
    return value


def _campaign(store: dict, project_id: str, campaign_id: str) -> dict:
    camp = store['campaigns'].get(campaign_id)
    if not camp or camp.get('project_id') != project_id:
        raise PieceError('campaign not found on this project', 404)
    return camp


def _context_place(store: dict, project_id: str, raw) -> tuple[dict, dict | None, dict | None]:
    if not isinstance(raw, dict):
        raise PieceError('place must be an object with a Desk surface', 400)
    surface = raw.get('surface')
    if not isinstance(surface, str) or surface not in SURFACES:
        raise PieceError('place.surface must be a known Desk surface', 400)
    campaign_id = _record_id(raw, 'campaign_id')
    piece_id = _record_id(raw, 'piece_id')
    if campaign_id and surface not in CAMPAIGN_SURFACES:
        raise PieceError('this surface does not take a campaign_id', 400)
    if piece_id and surface not in PIECE_SURFACES:
        raise PieceError('this surface does not take a piece_id', 400)
    piece = None
    if piece_id:
        piece = desk_pieces._find(store, piece_id)
        parent = piece.get('campaign_id')
        if campaign_id and parent != campaign_id:
            raise PieceError('piece not found in this campaign', 404)
        campaign_id = parent
        if not parent and piece.get('project_id') != project_id:
            raise PieceError('piece not found on this project', 404)
    if surface == 'campaign' and not campaign_id:
        raise PieceError('campaign_id is required on the campaign surface', 400)
    camp = _campaign(store, project_id, campaign_id) if campaign_id else None
    return {'surface': surface, 'campaign_id': campaign_id, 'piece_id': piece_id}, camp, piece


def _turns(store: dict, project_id: str, ref: str) -> list[dict]:
    rec = threads.record(store, project_id, ref)
    return [reply._turn_out(t) for t in rec['chat']] if rec else []


def _read_thread(project_id: str, ref: str) -> list[dict]:
    with desk._store_lock:
        return _turns(desk._read_store(strict=True), project_id, ref)


def read(project_id: str, load_project: Callable[[str], dict | None]) -> dict:
    project = _project(project_id, load_project)
    with desk._store_lock:
        store = desk._read_store(strict=True)
    ref, rec = _agent(store, project)
    return {'agent': {'ref': ref, 'name': reply.agent_name(rec)}, 'thread': _turns(store, project_id, ref)}


@contextmanager
def _edit(project_id: str, ref: str, place: dict, text_proposed: bool) -> Iterator[
    tuple[Callable[[list[dict]], None], Callable[[dict], dict | None]]
]:
    # Suggestions and the turn that describes them are one atomically replaced
    # Desk write. A refusal or a failed save leaves the previous store intact.
    with desk._store_lock:
        store = desk._read_store(strict=True)
        thread = threads.record(store, project_id, ref, create=True)
        assert thread is not None
        campaign_id = place['campaign_id']
        if text_proposed and campaign_id:
            piece = store['pieces'].get(place['piece_id'])
            if not piece or piece.get('campaign_id') != campaign_id:
                raise PieceError('the post moved or was removed while the agent was writing', 409)
            desk_autopilot.hold_drafts_for_review(piece, _campaign(store, project_id, campaign_id))

        def save_suggestions(body: dict) -> dict | None:
            if campaign_id is None:
                raise PieceError('suggestions require a campaign', 409)
            camp = _campaign(store, project_id, campaign_id)
            validated = reply._suggest_body(body, (camp.get('plan') or {}).get('accounts') or [],
                                            datetime.now(timezone.utc))
            desk._validate_suggestions_shape(validated)
            saved = desk._set_suggestions_in_store(store, campaign_id, validated)
            if saved is not None:
                saved['suggestionCards'] = desk_suggestion_pieces.projected(store, campaign_id)
            return saved

        yield partial(threads.append_turns, thread), save_suggestions
        desk._write_store(store)


def chat(project_id: str, body, load_project: Callable[[str], dict | None]) -> dict:
    # A message of only files is allowed, but only when `validate` accepts at least one file.
    message = reply.message_from(body, files=isinstance(body, dict) and bool(body.get('attachments')))
    if set(body) - {'message', 'place', 'scope', 'agent_ref', 'context', 'attachments'}:
        raise PieceError('send only message, place, scope, agent_ref, context, and attachments', 400)
    attachments = desk_agent_attachments.validate(body.get('attachments'))
    if not message:
        if not attachments:
            raise PieceError('write a message first', 400)
        message = desk_agent_attachments.NO_TEXT_NOTE
    project = _project(project_id, load_project)
    with desk_turn_guard.project_turn(project_id):
        with desk._store_lock:
            store = desk._read_store(strict=True)
            ref, rec = _agent(store, project, body.get('agent_ref'))
        return _answer(project, ref, rec, store, body, message, attachments)


def _answer(project: dict, ref: str, rec: dict, store: dict, body: dict, message: str, attachments: list[dict]) -> dict:
    project_id = project['id']
    history = _turns(store, project_id, ref)
    place, camp, piece = _context_place(store, project_id, body.get('place'))
    turn = desk_agent_places.open_turn(store, project, ref, camp, body, place) or desk_agent_act_turn.ActTurn()
    scope = body.get('scope')
    if piece is not None and scope is None:
        scope = {'kind': 'card', 'id': piece['id'], 'label': reply._clip(piece.get('title'), reply.MAX_SCOPE_LABEL)}
    owner = None
    focus_id = piece['id'] if piece else None
    if camp is not None:
        rows = [p for p in store['pieces'].values() if p.get('campaign_id') == camp['id']]
        rows.sort(key=lambda p: (p.get('created_at') or '', p['id']))
        pieces = [desk_pieces.v1_piece(p, store.get('accounts') or {}) for p in rows]
        scope = reply._scope(scope, {p['id'] for p in pieces})
        payload = reply.campaign_context(camp, project, pieces, history, message, scope)
        # Beyond this campaign: loose posts, other campaigns, dates (desk_agent_context.py).
        shared = desk_agent_context.build(store, project_id, camp_id=camp['id'], focus_id=scope['id'] if scope else None,
                                          chosen_accounts=(camp.get('plan') or {}).get('accounts') or [])
        payload.update({k: shared[k] for k in ('now_local', 'campaigns', 'pieces', 'library', 'totals')})
        owner = desk_dispatch_owner.Owner('agent', ref, project_id, place)
    else:
        scope = reply._scope(scope, {piece['id']} if piece else set())
        payload = {'project': project.get('name') or project_id,
                   **desk_agent_context.build(store, project_id, focus_id=focus_id),
                   'focus': focus_id, 'conversation': reply.conversation(history), 'message': message}
    payload['place'] = place
    if turn is not None:
        owner = turn.dispatch_owner(owner, desk_dispatch_owner.Owner('agent', ref, project_id, place))
    post_title = reply._clip(piece.get('title'), desk_pieces.MAX_TITLE) if piece and piece.get('kind') == 'post' else None
    return reply.run_reply(ref, rec, project, camp, payload, scope, owner,
                           partial(_edit, project_id, ref, place),
                           partial(_read_thread, project_id, ref), place=place, post_title=post_title, turn=turn, attachments=attachments)
