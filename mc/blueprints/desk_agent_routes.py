"""Agent listings routes (MC-1151 P4a). No screen calls them yet.

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` sections 6 and 7. The work is in
`mc/desk_agent_listing_actions.py`; a handler here reads the request, applies
the gate and answers.

WHO MAY CALL WHAT
  Anyone on the local API   read, open, select a surface, prepare a draft,
                            recheck, export (through the lint gate)
  A person only             record what ships, answer a requirement, add
                            evidence: these are the owner's own statements, and
                            a model must not be able to make a surface apply
                            (spec sections 3 and 4)
  A person with passcode    report a submission outcome

Opening, preparing and rechecking add to the record. Once it is large, only a
person may (`desk_agent_room`).

Nothing here fetches a URL, calls a model, installs or submits anything.
"""
from __future__ import annotations

from functools import wraps
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, jsonify, request

from mc import desk_agent_listing_actions as actions
from mc import desk_agent_store as st
from mc.blueprints.desk_routes import _human_only
from mc.core import _log
from mc.desk_agent_export import ExportBlocked
from mc.desk_agent_listing_view import view
from mc.desk_agent_public_data import carries_credential
from mc.desk_agent_room import leave_room_for_people
from mc.desk_agent_schema import SchemaError
from mc.human_only_gate import human_only, refuse_non_human

bp = Blueprint('desk_agent_routes', __name__)

BASE = '/api/desk/agent-listings/<project_id>/<campaign_id>'
MAX_BODY_BYTES = 512 * 1024
_store: st.AgentChannelStore | None = None


def wire(*, base_dir: Path, projects_dir: Path) -> None:
    global _store
    _store = st.AgentChannelStore(st.default_root(base_dir), data_dir=Path(projects_dir))


def _s() -> st.AgentChannelStore:
    if _store is None:
        raise st.StoreIOError('agent listings are not wired')
    return _store


def _error(code: str, message: str, http: int, **more: Any) -> tuple[Response, int]:
    return jsonify({'error': code, 'message': message, **more}), http


def _answer(fn):
    """Store and schema errors name fields and rules, never a submitted value."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except actions.Refused as e:
            return _error(e.code, str(e), e.status_code)
        except SchemaError as e:
            return _error('invalid', str(e), 400)
        except st.NotFound as e:
            return _error('not_found', str(e), 404)
        except st.RevisionConflict as e:
            return _error('revision_conflict', 'The checklist changed. Reload and try again; '
                          'nothing was saved.', 409, checklist_revision=e.current)
        except st.ArchivedError as e:
            return _error('archived', str(e), 409)
        except (st.StoreCorrupt, st.StoreIOError) as e:
            _log(f'[desk-agent] route failed: {type(e).__name__}: {e}', level='error')
            return _error('store_unavailable', str(e), 503)
    return wrapped


def _strings(value: Any):
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            yield node
        elif isinstance(node, dict):
            stack.extend(node)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)


def _json() -> Any:
    """The parsed body, or None. `silent` does not cover nesting so deep that
    the parser runs out of stack."""
    try:
        return request.get_json(silent=True)
    except RecursionError:
        return None


def _body() -> dict:
    """The JSON object sent, refused whole if anything in it may not be stored.
    The passcode is checked by the gate and is not part of what is saved."""
    if len(request.get_data()) > MAX_BODY_BYTES:
        raise actions.Refused('too_large', f'The request is over {MAX_BODY_BYTES} bytes.', 413)
    data = _json()
    if not isinstance(data, dict):
        raise SchemaError('body: must be a JSON object')
    for text in _strings({k: v for k, v in data.items() if k != 'passcode'}):
        try:
            text.encode('utf-8')
        except UnicodeEncodeError:
            raise SchemaError('body: contains text that is not valid Unicode')
        if carries_credential(text):
            raise SchemaError('body: a value looks like a credential; credentials are never '
                              'stored in agent listings')
    return data


def _view(project_id: str, campaign_id: str, http: int = 200, **more: Any):
    doc = _s().get_checklist(project_id, campaign_id)
    return jsonify({**view(project_id, campaign_id, doc), **more}), http


@bp.get(BASE)
@_answer
def read(project_id: str, campaign_id: str):
    return _view(project_id, campaign_id)


@bp.post(BASE)
@_answer
def open_checklist(project_id: str, campaign_id: str):
    _s().open_checklist(project_id, campaign_id)
    return _view(project_id, campaign_id)


@bp.put(f'{BASE}/artifacts')
@human_only('say what this product ships')
@_answer
def set_artifacts(project_id: str, campaign_id: str):
    d = _body()
    actions.set_artifacts(_s(), project_id, campaign_id, d.get('checklist_revision'),
                          d.get('artifacts'))
    return _view(project_id, campaign_id)


@bp.put(f'{BASE}/requirements')
@human_only('confirm what a listing surface requires')
@_answer
def answer_requirements(project_id: str, campaign_id: str):
    d = _body()
    actions.answer_requirements(_s(), project_id, campaign_id, d.get('checklist_revision'),
                                d.get('surface_id'), d.get('artifact_id'), d.get('answers'))
    return _view(project_id, campaign_id)


@bp.post(f'{BASE}/evidence')
@human_only('add evidence in the owner\'s name')
@_answer
def add_evidence(project_id: str, campaign_id: str):
    d = _body()
    _doc, ev = _s().add_evidence(project_id, campaign_id, d.get('checklist_revision'), d)
    return _view(project_id, campaign_id, 201, evidence_id=ev['id'])


@bp.post(f'{BASE}/entries')
@_answer
@leave_room_for_people(_s)
def open_entry(project_id: str, campaign_id: str):
    d = _body()
    entry = actions.open_listing(_s(), project_id, campaign_id, d.get('surface_id'),
                                 d.get('artifact_id'))
    return _view(project_id, campaign_id, entry_id=entry['id'])


@bp.post(f'{BASE}/drafts')
@_answer
@leave_room_for_people(_s)
def prepare(project_id: str, campaign_id: str):
    d = _body()
    _doc, rev, result = actions.prepare_draft(
        _s(), project_id, campaign_id, d.get('checklist_revision'), d.get('entry_id'),
        d.get('fields'), d.get('field_evidence'))
    return _view(project_id, campaign_id, 201, revision_id=rev['id'],
                 result=result['result'], findings=result['findings'])


@bp.post(f'{BASE}/drafts/<revision_id>/recheck')
@_answer
@leave_room_for_people(_s)
def recheck(project_id: str, campaign_id: str, revision_id: str):
    d = _body()
    _doc, result = actions.recheck_draft(_s(), project_id, campaign_id,
                                         d.get('checklist_revision'), revision_id)
    return _view(project_id, campaign_id, revision_id=revision_id,
                 result=result['result'], findings=result['findings'])


@bp.get(f'{BASE}/drafts/<revision_id>/export')
@_answer
def export(project_id: str, campaign_id: str, revision_id: str):
    try:
        data = actions.export_draft(_s(), project_id, campaign_id, revision_id,
                                    request.args.get('content_hash'))
    except ExportBlocked as e:
        return jsonify(actions.blocked_detail(_s(), project_id, campaign_id, revision_id,
                                              e)), 409
    # Plain text and never sniffed: the browser must not render any of it.
    return Response(data, mimetype='text/plain', headers={
        'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store'})


@bp.post(f'{BASE}/outcomes')
def report_outcome(project_id: str, campaign_id: str):
    # Attribution first, so an agent is refused without spending a passcode
    # guess; then the Desk's human action gate (`desk_routes._human_only`).
    # Both run before any lookup. `reported_by` is the store's, not the body's.
    data = _json()
    data = data if isinstance(data, dict) else {}
    refused = (refuse_non_human('report a listing as submitted')
               or _human_only('report the outcome of', data, 'a listing'))
    if refused:
        return refused
    return _record_outcome(project_id, campaign_id)


@_answer
def _record_outcome(project_id: str, campaign_id: str):
    d = _body()
    _doc, event = actions.report_outcome(
        _s(), project_id, campaign_id, d.get('checklist_revision'), d.get('entry_id'),
        d.get('revision_id'), d.get('content_hash'), outcome=d.get('outcome'),
        listing_url=d.get('listing_url'), reason=d.get('reason', ''),
        supersedes=d.get('supersedes'))
    return _view(project_id, campaign_id, 201, submission_id=event['id'])
