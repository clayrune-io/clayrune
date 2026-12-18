"""Dashboard-only voice test and relay for the isolated Voice Test project."""

from dataclasses import dataclass, field
from pathlib import Path
import re
import sqlite3
from threading import Lock
import time
from typing import Any
from uuid import uuid4

from flask import Blueprint, jsonify, make_response, request

from mc import state, voice_gemini
from mc.blueprints import agent_routes, project_routes
from mc.core import _log
from mc.human_only_gate import refuse_non_human
from mc.project_mutate import Unchanged, mutate_project
from mc.triggered_turns import UserTurnLine
from mc.voice_transcript import VoiceTranscript


PROJECT = 'voice_test'
SETTING = 'voice_test_workspace'
ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
PATH = re.compile(r'''(?i)(?:\b[a-z]:[\\/]|\\\\|://|(?<!\w)[~/][\w.~%-]|[\w.~%-]+[\\/][\w.~%-]+)''')
APPROVALS = ('waiting_for_plan_approval', 'waiting_for_question', 'pending_questions')
WORK_PREFIX = 'Voice test work request (synthetic data only, no approval):'


@dataclass
class VoiceCall:
    sid: str
    expires: float
    lock: Any = field(default_factory=Lock)
    receipts: dict[str, tuple[str, dict]] = field(default_factory=dict)
    cursor: int | None = None
    epoch: int = 0


def _eligible(project: dict) -> bool:
    return project.get('name') == 'Voice Test' and bool(project.get('project_path'))


def _enabled(project: dict) -> bool:
    return _eligible(project) and project.get(SETTING) == project.get('project_path')


def _live(sid: str) -> dict:
    session = state.agent_sessions.get(sid) or {}
    if (session.get('project_id') != PROJECT or session.get('incognito')
            or session.get('trigger_type', 'manual') != 'manual'):
        return {}
    return session


def _brief(text: str) -> str:
    # Omit the entire line so paths with spaces and Markdown links cannot leak
    # a suffix. The unmodified answer stays in the ordinary chat transcript.
    lines = [line for line in text.splitlines() if not PATH.search(line)]
    return ' '.join(' '.join(lines).split()[:95])


def create_blueprint(data_root: Path) -> Blueprint:
    bp = Blueprint('voice_test', __name__, url_prefix=f'/api/project/{PROJECT}/voice')
    transcript = VoiceTranscript(data_root)
    calls: dict[str, VoiceCall] = {}
    calls_lock = Lock()

    @bp.before_request
    def guard():
        refusal = refuse_non_human('use the desktop voice test')
        if refusal is not None:
            return refusal
        if request.headers.get('Sec-Fetch-Site') != 'same-origin':
            return jsonify(error='Open Voice Test from the Clayrune dashboard.'), 403
        if (request.content_length or 0) > 52 * 1024:
            return jsonify(error='Voice event is too large.'), 413
        return None

    @bp.errorhandler(OSError)
    def io_error(exc):
        _log(f'[voice] storage unavailable ({type(exc).__name__})')
        return jsonify(error='Voice test storage is unavailable.'), 503

    bp.register_error_handler(sqlite3.Error, io_error)

    @bp.post('/settings')
    def settings():
        body = request.get_json(silent=True)
        if body is None:
            project = project_routes.load_project(PROJECT) or {}
            return jsonify(eligible=_eligible(project), enabled=_enabled(project))
        if not isinstance(body, dict) or type(body.get('enabled')) is not bool:
            return jsonify(error='Expected a voice setting.'), 400
        enabled = body['enabled']
        if enabled and body.get('free_tier_confirmed') is not True:
            return jsonify(error='Confirm the Gemini key belongs to a Free Tier project.'), 400

        def save(project):
            if not _eligible(project):
                return Unchanged(False)
            project[SETTING] = project['project_path'] if enabled else ''
            return True

        if not mutate_project(PROJECT, save):
            return jsonify(error='Voice Test needs a dedicated project workspace.'), 404
        if not enabled:
            with calls_lock:
                calls.clear()
        return jsonify(enabled=enabled)

    @bp.post('/session')
    def start():
        if not _enabled(project_routes.load_project(PROJECT) or {}):
            return jsonify(error='Voice Test is off.'), 403
        body = request.get_json(silent=True)
        sid = body.get('session_id') if isinstance(body, dict) else None
        if not isinstance(sid, str) or not ID.fullmatch(sid) or not _live(sid):
            return jsonify(error='Open a live manual chat in Voice Test.'), 404
        with calls_lock:
            now = time.monotonic()
            for cid in [key for key, call in calls.items() if call.expires <= now]:
                del calls[cid]
            if calls:
                return jsonify(error='End the current voice test first.'), 409
            try:
                engine = voice_gemini.mint_session(PROJECT)
            except voice_gemini.VoiceEngineError as exc:
                _log(f'[voice] {exc}')
                return jsonify(error=str(exc)), 502
            cid = uuid4().hex
            calls[cid] = VoiceCall(sid, now + 15 * 60)
        response = jsonify(call_id=cid, engine='gemini', **engine)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @bp.post('/history/<sid>')
    def history(sid):
        if not ID.fullmatch(sid) or not _eligible(project_routes.load_project(PROJECT) or {}):
            return jsonify(error='Voice transcript unavailable.'), 404
        return jsonify(turns=transcript.read(sid))

    @bp.post('/call/<cid>/<action>')
    def call_action(cid, action):
        with calls_lock:
            call = calls.get(cid)
        if not call or call.expires <= time.monotonic():
            return jsonify(error='This voice call ended.'), 410
        if action == 'stop':
            with calls_lock:
                calls.pop(cid, None)
            return jsonify(ok=True)
        if not _enabled(project_routes.load_project(PROJECT) or {}):
            return jsonify(error='Voice Test is off.'), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error='Expected a voice event.'), 400
        with call.lock:
            if action == 'transcript':
                event_id, role, text = body.get('id'), body.get('role'), body.get('text')
                if (not isinstance(event_id, str) or not ID.fullmatch(event_id)
                        or role not in ('speaker', 'voice') or not isinstance(text, str)
                        or not text.strip() or len(text) > 12000):
                    return jsonify(error='Invalid voice transcript event.'), 400
                transcript.append(call.sid, f'{cid}_{event_id}', role, text)
                return jsonify(ok=True)
            session = _live(call.sid)
            if not session:
                return jsonify(error='The test chat is no longer live.'), 410
            if action == 'updates':
                return jsonify(_updates(call, session))
            if action != 'relay':
                return jsonify(error='Unknown voice event.'), 404
            return _relay(body, call, session, transcript, cid)

    return bp


def _relay(body: dict, call: VoiceCall, session: dict, transcript: VoiceTranscript, cid: str):
    call_id, message = body.get('call_id'), body.get('message')
    if (not isinstance(call_id, str) or not ID.fullmatch(call_id)
            or not isinstance(message, str) or not message.strip() or len(message) > 4000):
        return jsonify(error='A synthetic work request is required.'), 400
    entry_id = f'{cid}_relay_{call_id}'
    if call_id in call.receipts:
        original, outcome = call.receipts[call_id]
        transcript.append(call.sid, entry_id, 'relay', original)
        return jsonify(outcome)
    if (any(session.get(key) for key in APPROVALS) or call.cursor is not None
            or session.get('status') not in ('idle', 'completed')
            or agent_routes._resolve_conversation_owner(PROJECT, call.sid)):
        return jsonify(error='Use the chat for pending questions or approvals, or wait for the current turn.'), 409
    cursor, epoch = len(session.get('log_lines') or []), session.get('log_epoch', 0)
    safe_message = WORK_PREFIX + '\n' + message.strip()
    # The typed handler reuses Flask's cached JSON across all its send branches.
    # Only these fields cross into it; the model cannot choose a target or mode.
    body.clear()
    body.update(session_id=call.sid, message=safe_message, send_mode='queue')
    response = make_response(agent_routes.agent_send(PROJECT))
    result = response.get_json(silent=True) or {}
    if (response.status_code >= 400 or not result.get('ok') or result.get('delivered') is False
            or result.get('session_id') != call.sid):
        return jsonify(error='The chat did not confirm delivery. Check the chat before retrying.'), 409
    outcome = {'ok': True, 'status': 'queued' if result.get('queued') else 'started'}
    call.receipts[call_id] = (message.strip(), outcome)
    call.cursor, call.epoch = cursor, epoch
    transcript.append(call.sid, entry_id, 'relay', message.strip())
    return jsonify(outcome)


def _updates(call: VoiceCall, session: dict) -> dict:
    if call.cursor is None:
        return {}
    lines = session.get('log_lines') or []
    if call.epoch != session.get('log_epoch', 0) or call.cursor > len(lines):
        call.cursor = None
        return {'kind': 'final', 'text': 'The chat changed during the turn. Read the result on screen.'}
    tail = lines[call.cursor:]
    if session.get('waiting_for_plan_approval'):
        call.cursor = None
        return {'kind': 'question', 'text': 'The agent is waiting for an approval. Review it on screen.'}
    if session.get('waiting_for_question'):
        call.cursor = None
        questions = [q.get('question', '') for block in session.get('pending_questions', [])
                     for q in block.get('questions', []) if isinstance(q.get('question'), str)]
        return {'kind': 'question', 'text': _brief('\n'.join(questions)) or 'The agent has a question on screen.'}
    if session.get('status') == 'running' or not tail:
        return {'kind': 'progress', 'steps': sum(line.startswith('[tool:') for line in tail)}
    call.cursor = None
    reply = []
    is_voice_turn = False
    for line in tail:
        if isinstance(line, UserTurnLine) or line.lstrip().startswith('> '):
            if is_voice_turn:
                break
            is_voice_turn = WORK_PREFIX in line
        elif is_voice_turn and not line.lstrip().startswith(('[', '```')):
            reply.append(line)
    return {'kind': 'final', 'text': _brief('\n'.join(reply)) or 'The turn ended. Check the chat for details.'}
