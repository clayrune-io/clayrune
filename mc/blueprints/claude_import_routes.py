"""Find existing projects in Claude Code and Codex history.

    GET /api/claude-import/scan
        Dry run over `~/.claude/projects/` and `~/.codex/sessions/`, newest first.
        `app_projects` names what the desktop apps show that is not listed, and why.

There is deliberately NO add route here. The UI creates each ticked project
through `POST /api/project/<id>`, the endpoint the "Create Project" form uses, so
the folder-in-use check, the install-dir refusal and the steward-fence install
all apply to an import exactly as they do to a hand-added project.

"""
from __future__ import annotations

from flask import Blueprint, jsonify

from mc import agent_runtime, claude_projects_scan, codex_projects_scan, state
from mc.codex_project_catalog import read_catalog
from mc.core import _log
from mc.desktop_app_projects import apply_app_projects, claude_app_present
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
    catalog = read_catalog(agent_runtime._CODEX_HOME.parent)
    for source, scanner in (('claude', claude_projects_scan), ('codex', codex_projects_scan)):
        try:
            kwargs = {'catalog': catalog} if source == 'codex' else {}
            histories.append(scanner.scan_history(filters, **kwargs))
        except Exception as e:
            _log(f"[project-import] {source} scan failed: {e}", flush=True)
            errors[source] = str(e)

    if not histories:
        return jsonify({'ok': False, 'error': 'Could not read either project history.', 'errors': errors}), 500
    names: dict[str, str] = {}
    left_out: list[dict] = []
    try:
        extra, names, left_out = apply_app_projects(catalog.apps, filters, histories, projects)
        histories.append(extra)
    except Exception as e:  # the folders can still be added under their folder names
        _log(f"[project-import] desktop app names unavailable: {e}", flush=True)
    result = scan_result(histories, [p.get('id') or '' for p in projects], names)
    return jsonify({'ok': True, 'errors': errors, 'app_projects': left_out,
                    'claude_app': claude_app_present(), **result})
