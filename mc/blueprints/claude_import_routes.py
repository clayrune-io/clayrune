"""Find existing projects in Claude Code and Codex history.

    GET /api/claude-import/scan
        Dry run over `~/.claude/projects/` and `~/.codex/sessions/`, newest first.

There is deliberately NO add route here. The UI creates each ticked project
through `POST /api/project/<id>`, the endpoint the "Create Project" form uses, so
the folder-in-use check, the install-dir refusal and the steward-fence install
all apply to an import exactly as they do to a hand-added project.

"""
from __future__ import annotations

from flask import Blueprint, jsonify

from mc import claude_projects_scan, codex_projects_scan, state
from mc.core import _log
from mc.project_import_scan import FolderFilters, scan_result

bp = Blueprint('claude_import_routes', __name__)


@bp.route('/api/claude-import/scan', methods=['GET'])
def claude_import_scan():
    from mc.blueprints import project_routes as _pr  # late: wired by server.py
    try:
        projects = _pr.load_projects()
        filters = FolderFilters(
            registered_paths=[p.get('project_path') or '' for p in projects],
            app_dir=_pr._APP_DIR,
            allow_install_dir=bool(state.CONFIG.get('allow_project_in_install_dir')),
        )
    except Exception as e:
        _log(f"[project-import] could not prepare scan: {e}", flush=True)
        return jsonify({'ok': False, 'error': f'could not prepare project scan: {e}'}), 500

    histories, errors = [], {}
    for source, scanner in (('claude', claude_projects_scan), ('codex', codex_projects_scan)):
        try:
            histories.append(scanner.scan_history(filters))
        except Exception as e:
            _log(f"[project-import] {source} scan failed: {e}", flush=True)
            errors[source] = str(e)

    if not histories:
        return jsonify({'ok': False, 'error': 'Could not read either project history.', 'errors': errors}), 500
    result = scan_result(histories, [p.get('id') or '' for p in projects])
    return jsonify({'ok': True, 'errors': errors, **result})
