"""Project connector discovery and attended loadout preferences."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from mc import claude_account_connectors as account, mcp, session_mcp_launch
from mc.blueprints import project_routes
from mc.blueprints.mcp_write_gate import refuse_unattended
from mc.core import now_iso
from mc.project_mutate import Unchanged, mutate_project

bp = Blueprint('account_connector_routes', __name__)
_LOCAL_ENGINES = sorted({'claude', 'gemini', 'qwen', *session_mcp_launch.VENDORS})


@bp.get('/api/project/<project_id>/connectors')
def project_connectors(project_id: str):
    project = project_routes.load_project(project_id)
    if not project or project.get('_is_incognito_project'):
        return jsonify({'error': 'project not found'}), 404

    from mc.blueprints.agent_routes import _mcp_server_catalog

    trimmed = account.has_local_selection(project)
    selected = project['enabled_mcp_servers'] if trimmed else None
    disabled = account.disabled_names(project)
    catalogue_state, records = account.catalogue()
    local_sources = {record['name']: record['scope'] for record in
                     mcp.list_servers(project.get('project_path'), project_id)}
    rows = []
    local_catalog = _mcp_server_catalog(project)
    for name in sorted(local_catalog):
        enabled = selected is None or name in selected
        rows.append({'name': name, 'state': 'configured', 'source': local_sources.get(name, 'builtin'),
                     'enabled': enabled, 'unattended_enabled': enabled, 'engines': _LOCAL_ENGINES})
    for record in records:
        selected_locally = record.name in (selected or []) and record.name in local_catalog
        rows.append({'name': record.name, 'state': record.state, 'source': 'claude_account',
                     'enabled': not trimmed or (record.name not in disabled and not selected_locally),
                     'unattended_enabled': not trimmed, 'engines': ['claude'],
                     'configurable': trimmed and not selected_locally})

    engine = request.args.get('engine', '').lower()
    return jsonify({'connectors': rows, 'catalogue_state': catalogue_state,
                    'local_selection': trimmed, 'engine': engine or None,
                    'account_connectors_supported': engine == 'claude' if engine else None,
                    'account_connector_help': (
                        'Dispatch a Claude agent from the dashboard in an attended chat to use account connectors.'
                        if engine and engine != 'claude' else None)})


@bp.put('/api/project/<project_id>/claude-account-connectors')
def set_connector_enabled(project_id: str):
    refusal = refuse_unattended('change a project’s Claude account connector preferences')
    if refusal is not None:
        return refusal
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or not isinstance(data.get('name'), str)
            or not isinstance(data.get('enabled'), bool)):
        return jsonify({'error': 'expected a connector name and enabled boolean'}), 400
    name, enabled = data['name'], data['enabled']
    status, records = account.catalogue()
    if status != 'ready':
        return jsonify({'error': 'Claude connector inventory is temporarily unavailable'}), 503
    if not any(record.name == name for record in records):
        return jsonify({'error': 'Claude account connector not found'}), 404

    from mc.blueprints.agent_routes import _mcp_server_catalog

    def update(project):
        if project.get('_is_incognito_project'):
            return Unchanged('missing')
        if not account.has_local_selection(project):
            return Unchanged('inherited')
        if name in project['enabled_mcp_servers'] and name in _mcp_server_catalog(project):
            return Unchanged('inherited')
        disabled = account.disabled_names(project)
        if enabled == (name not in disabled):
            return Unchanged('ok')
        if enabled:
            disabled.discard(name)
        else:
            disabled.add(name)
        if disabled:
            project[account.DISABLED_FIELD] = sorted(disabled)
        else:
            project.pop(account.DISABLED_FIELD, None)
        project['last_updated'] = now_iso()
        return 'ok'

    outcome = mutate_project(project_id, update)
    if outcome in (None, 'missing'):
        return jsonify({'error': 'project not found'}), 404
    if outcome == 'inherited':
        return jsonify({'error': 'this connector is inherited from the local MCP configuration'}), 409
    return jsonify({'name': name, 'enabled': enabled})
