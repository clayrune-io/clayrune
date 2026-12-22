"""Dashboard-only transfer of a guarded chat to its human operator."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from mc import regular_chat, state
from mc.core import _log, now_iso
from mc.human_only_gate import refuse_non_human
from mc.blueprints.secrets_routes import _require_human_passcode

bp = Blueprint('regular_chat', __name__)


class ConversionHeld(RuntimeError):
    pass


def _busy(live: dict) -> bool:
    from mc.blueprints import agent_routes as ar

    return (live.get('status') not in ('idle', 'completed', 'done', 'stopped', 'error')
            or any(live.get(key) for key in (
                'waiting_for_question', 'waiting_for_plan_approval', 'pending_followups',
                '_dispatching_followup', '_interrupting', '_respawn_in_flight',
                '_native_context_pending', '_stdin_write_uncertain', 'pending_recovery_message',
            ))
            or bool(ar._open_agent_job_count(live) or ar._bg_tasks.held_tasks(live)))


def _convert(project_id: str, session_id: str) -> dict | None:
    from mc.blueprints import agent_routes as ar

    manager = ar.get_manager(project_id)
    with manager.lock:
        live = state.agent_sessions.get(session_id)
        if live and live.get('project_id') != project_id:
            return None
        if session_id in state.pending_launches or (live and _busy(live)):
            raise ConversionHeld('Wait for this turn and any background work to finish before converting.')
        if ar._in_flight_children(project_id, session_id):
            raise ConversionHeld('Wait for the dispatched work to finish before converting.')

        def convert_rows(rows):
            matching = [row for row in rows if row.get('session_id') == session_id]
            if not matching:
                return None
            latest = matching[0]
            if latest.get(regular_chat.KEY):
                return latest[regular_chat.KEY]
            if not regular_chat.guarded(live or latest):
                raise ConversionHeld('This chat is already regular or does not keep a durable history.')
            if latest.get('launch_outcome') == 'unknown':
                raise ConversionHeld('Resolve the previous launch before converting this chat.')
            claude_id = (live or latest).get('claude_session_id') or latest.get('claude_session_id')
            if (latest.get('provider') or 'claude') == 'claude' and not claude_id:
                raise ConversionHeld('This chat has no saved Claude conversation to continue.')
            guarded_ids = {sid for row in matching + ([live] if live else [])
                           for sid in [row.get('claude_session_id'), *(row.get('claude_session_ids') or [])]
                           if sid}
            conversion = {
                'by': state.CONFIG.get('user_name') or 'Dashboard operator',
                'at': now_iso(),
                'trigger_type': (live or latest).get('trigger_type'),
                'trigger_id': (live or latest).get('trigger_id'),
                'guarded_claude_ids': sorted(guarded_ids),
            }
            if live:
                # A CLI with unattended launch flags must never receive the
                # first regular turn. Retire it before publishing the change.
                proc = live.get('proc')
                if proc is not None and proc.poll() is None:
                    ar._kill_agent_proc(proc)
                    if proc.poll() is None:
                        raise ConversionHeld('The guarded chat process is still closing. Try again shortly.')
                    ar._unregister_process(proc.pid)
                live.update(proc=None, process_alive=False, status='completed')
                latest['claude_session_id'] = claude_id or ''
                if live.get('provider_session_id'):
                    latest['provider_session_id'] = live['provider_session_id']

            for row in matching:
                if row.get('trigger_type') == 'schedule':
                    row[regular_chat.SCHEDULE_HISTORY] = True
                row.update(trigger_type='manual', trigger_id='', source='', human_joined=True)
                row[regular_chat.KEY] = conversion
                # Roster-specific revival would reattach this chat to its run.
                row.pop('character_ref', None)
            if latest.get('status') in ('in_progress', 'idle'):
                latest['status'] = 'completed'
            return conversion

        result = ar._update_agent_log(project_id, convert_rows)
        if result and live:
            state.agent_sessions.pop(session_id, None)
            manager.session_ids.discard(session_id)
        return result


@bp.post('/api/project/<project_id>/agent/<session_id>/make-regular')
def make_regular(project_id: str, session_id: str):
    def audit(outcome: str) -> None:
        _log(f'[regular-chat] project={project_id!r} session={session_id!r} outcome={outcome}')

    if refusal := refuse_non_human('make a guarded chat regular'):
        audit('caller_refused')
        return refusal
    body = request.get_json(silent=True)
    if failure := _require_human_passcode(body if isinstance(body, dict) else {}):
        audit('passcode_rate_limited' if failure[1] == 429 else 'passcode_refused')
        return failure
    try:
        from mc.blueprints import agent_routes as ar
        if not ar.load_project(project_id):
            return jsonify(error='project_not_found'), 404
        converted = _convert(project_id, session_id)
    except ConversionHeld as exc:
        return jsonify(error='conversion_held', message=str(exc)), 409
    except (OSError, ValueError) as exc:
        _log(f'[regular-chat] conversion storage failed: {type(exc).__name__}')
        return jsonify(error='conversion_storage_failed', message='Could not save the conversion.'), 503
    if converted is None:
        return jsonify(error='session_not_found', message='This chat has no saved run.'), 404
    audit('converted')
    return jsonify(ok=True, **regular_chat.payload({regular_chat.KEY: converted}))
