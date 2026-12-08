"""Routes for "Forget this conversation", "Undo forget" and "Keep on the
record". The work is in mc/conversation_forget.py and mc/off_record.py; this
file only resolves the project, refuses non-human callers and shapes errors.

Human-only, no passcode (Ron, 2026-12-01): each of these changes what memory
may learn from, so an agent's `curl` is refused, and each is reversible, so
a confirm dialog in the UI is the whole ceremony. The server still requires
`{"confirm": true}` on Forget so a stray request cannot do it.

The two GETs are human-only as well. A forget record holds the forgotten
chat's title, the memory lines it matched and its note names: the text
`/agent/log` withholds from an agent caller for the same chat.
"""

from flask import Blueprint, jsonify, request

from mc import conversation_forget as _forget
from mc import off_record as _off_record
from mc import state
from mc.blueprints import conversation_memory_read_routes
from mc.core import _log
from mc.human_only_gate import human_only, refuse_non_human_reader

bp = Blueprint('conversation_forget_routes', __name__)

_load_project = None
_load_agent_log = None
_update_agent_log = None
_data_dir = None


def wire(*, load_project_fn, load_agent_log_fn, update_agent_log_fn, data_dir):
    global _load_project, _load_agent_log, _update_agent_log, _data_dir
    _load_project = load_project_fn
    _load_agent_log = load_agent_log_fn
    _update_agent_log = update_agent_log_fn
    _data_dir = data_dir


def _live_sessions(project_id):
    return [s for s in list(state.agent_sessions.values())
            if isinstance(s, dict) and s.get('project_id') == project_id]


class _Refuse(Exception):
    def __init__(self, error, status):
        super().__init__(error)
        self.error, self.status = error, status

    def response(self):
        return jsonify({'error': self.error}), self.status


def _context(project_id, conversation_id) -> tuple:
    """-> (project, rows, live, ids); raises _Refuse."""
    if _load_project is None or _load_agent_log is None:
        raise _Refuse('not_wired', 503)
    project = _load_project(project_id)
    if not project:
        raise _Refuse('project_not_found', 404)
    conversation_id = (conversation_id or '').strip()
    if not conversation_id:
        raise _Refuse('conversation_required', 400)
    rows = _load_agent_log(project_id) or []
    live = _live_sessions(project_id)
    ids = _forget.resolve_ids(conversation_id, rows, live)
    return project, rows, live, ids


def _state_of(project_id, rows, live, ids):
    registry = _off_record.snapshot()
    wanted = set(ids)
    own = [r for r in rows if isinstance(r, dict) and wanted.intersection(_off_record.ids_of(r))]
    own_live = [s for s in live if wanted.intersection(_off_record.ids_of(s))]
    incognito = any(r.get('incognito') for r in own + own_live)
    own_marker = any(_off_record.has_own_marker(r) for r in own + own_live)
    return {
        'ids': ids,
        'registry_readable': registry is not None,
        'off_record': bool(own_marker or (registry and any(i in registry for i in ids))),
        'incognito': bool(incognito),
        'live': bool(own_live),
        'forgotten': _forget.active_forget(project_id, ids),
    }


def _memory_state_response(project_id, conversation_id):
    try:
        _, rows, live, ids = _context(project_id, conversation_id)
    except _Refuse as r:
        return r.response()
    return jsonify(_state_of(project_id, rows, live, ids))


# The page reads it with this POST; the GET stays for a browser.
conversation_memory_read_routes.register(bp, _memory_state_response)


@bp.route('/api/project/<project_id>/conversation/<conversation_id>/memory-state')
def conversation_memory_state(project_id, conversation_id):
    refusal = refuse_non_human_reader("read a conversation's memory state")
    if refusal is not None:
        return refusal
    return _memory_state_response(project_id, conversation_id)


@bp.route('/api/project/<project_id>/conversations/forgotten')
def conversations_forgotten(project_id):
    refusal = refuse_non_human_reader('list forgotten conversations')
    if refusal is not None:
        return refusal
    return jsonify(_forget.list_forgets(project_id))


@bp.route('/api/project/<project_id>/conversation/<conversation_id>/forget', methods=['POST'])
@human_only('take a conversation out of memory')
def conversation_forget(project_id, conversation_id):
    data = request.get_json(silent=True) or {}
    if data.get('confirm') is not True:
        return jsonify({'error': 'confirm_required',
                        'message': 'Send {"confirm": true} to forget a conversation.'}), 400
    try:
        project, rows, live, ids = _context(project_id, conversation_id)
    except _Refuse as r:
        return r.response()
    if _forget.active_forget(project_id, ids):
        return jsonify({'error': 'already_forgotten',
                        'message': 'This conversation is already forgotten.'}), 409
    try:
        result = _forget.forget(project, conversation_id.strip(), rows=rows, live_sessions=live,
                                update_agent_log=_update_agent_log)
    except _forget.ForgetError as e:
        return jsonify({'error': 'forget_failed', 'message': str(e)}), 500
    except Exception as e:
        _log(f'[forget] {project_id}/{conversation_id[:12]} failed: {e}')
        return jsonify({'error': 'forget_failed', 'message': str(e)}), 500
    _log(f"[forget] {project_id}: forgot {conversation_id[:12]} "
         f"({len(result['notes_moved'])} notes, {result['log_lines_removed']} log lines, "
         f"{result['fts_rows_removed']} index rows, "
         f"{len(result['artifacts_moved'])} Distiller artifacts) as {result['forget_id']}")
    return jsonify({'ok': True, **result})


@bp.route('/api/project/<project_id>/conversations/forgotten/<forget_id>/undo', methods=['POST'])
@human_only('put a forgotten conversation back into memory')
def conversation_forget_undo(project_id, forget_id):
    if _load_project is None:
        return jsonify({'error': 'not_wired'}), 503
    project = _load_project(project_id)
    if not project:
        return jsonify({'error': 'project_not_found'}), 404
    try:
        # The rows and live sessions are how Undo finds ids the conversation
        # gained while it was forgotten (a resume makes a new session id).
        rows = (_load_agent_log(project_id) or []) if _load_agent_log is not None else []
        result = _forget.undo(project, forget_id, data_dir=_data_dir, rows=rows,
                              live_sessions=_live_sessions(project_id),
                              update_agent_log=_update_agent_log)
    except _forget.ForgetError as e:
        return jsonify({'error': 'undo_failed', 'message': str(e)}), 409
    except OSError as e:
        return jsonify({'error': 'undo_failed',
                        'message': f'Nothing was restored: {e}'}), 500
    except Exception as e:
        _log(f'[forget] undo {project_id}/{forget_id} failed: {e}')
        return jsonify({'error': 'undo_failed', 'message': str(e)}), 500
    _log(f"[forget] {project_id}: undid {forget_id} ({len(result['notes_restored'])} notes restored)")
    return jsonify({'ok': True, **result})


@bp.route('/api/project/<project_id>/conversations/forgotten/<forget_id>/confirm-line',
          methods=['POST'])
@human_only("remove a memory line a forget could only match by its title")
def conversation_forget_confirm_line(project_id, forget_id):
    """A forget lists lines that only a title links to the conversation and
    removes none of them. This is the person saying "that one is its"."""
    if _load_project is None:
        return jsonify({'error': 'not_wired'}), 503
    project = _load_project(project_id)
    if not project:
        return jsonify({'error': 'project_not_found'}), 404
    data = request.get_json(silent=True) or {}
    file, sha256 = str(data.get('file') or ''), str(data.get('sha256') or '')
    if not file or not sha256:
        return jsonify({'error': 'line_required',
                        'message': 'Send {"file": ..., "sha256": ...} of a listed line.'}), 400
    try:
        result = _forget.confirm_candidate(project, forget_id, file, sha256)
    except _forget.ForgetError as e:
        return jsonify({'error': 'confirm_failed', 'message': str(e)}), 409
    except Exception as e:
        _log(f'[forget] confirm line {project_id}/{forget_id} failed: {e}')
        return jsonify({'error': 'confirm_failed', 'message': str(e)}), 500
    _log(f'[forget] {project_id}: a person confirmed one line of {forget_id} ({file})')
    return jsonify({'ok': True, **result})


@bp.route('/api/project/<project_id>/conversation/<conversation_id>/keep-on-record',
          methods=['POST'])
@human_only('put an off-the-record conversation on the record')
def conversation_keep_on_record(project_id, conversation_id):
    try:
        project, _, live, ids = _context(project_id, conversation_id)
    except _Refuse as r:
        return r.response()
    wanted = set(ids)
    if any(wanted.intersection(_off_record.ids_of(s)) for s in live):
        # A live incognito session re-marks itself on every turn; flipping it
        # mid-flight would also move it between two completion paths.
        return jsonify({'error': 'conversation_live',
                        'message': 'Stop this chat first, then keep it on the record.'}), 409
    if _forget.active_forget(project_id, ids):
        return jsonify({'error': 'forgotten',
                        'message': 'This conversation was forgotten. Use Undo forget instead: '
                                   'it also restores the notes that were pulled.'}), 409
    try:
        unmarked = _off_record.unmark(ids)
        changed = _off_record.set_row_launch_shape(_update_agent_log, project_id, ids, False)
        # ... and the rows stop saying so themselves, or the next startup
        # repair would mark the conversation again from them.
        changed += len(_off_record.set_row_marker(_update_agent_log, project_id, ids, False))
    except OSError as e:
        return jsonify({'error': 'keep_failed',
                        'message': f'The conversation is still off the record: {e}'}), 500
    except Exception as e:
        _log(f'[off-record] keep-on-record {project_id}/{conversation_id[:12]} failed: {e}')
        return jsonify({'error': 'keep_failed', 'message': str(e)}), 500
    released = _forget.fts_release(project, ids, _data_dir)
    _log(f'[off-record] {project_id}: {conversation_id[:12]} is on the record '
         f'({len(unmarked)} marks removed, {changed} rows)')
    return jsonify({'ok': True, 'ids_unmarked': unmarked, 'rows_changed': changed,
                    'index_files_released': released,
                    'message': 'On the record. Memory reads it at the next server start; '
                               'search picks it up at the next index build.'})
