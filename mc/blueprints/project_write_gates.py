"""Human gates for project blueprint writes, keyed by Flask endpoint."""
from flask import Flask, request

from mc.blueprints.secrets_routes import _require_human_passcode
from mc.human_only_gate import refuse_non_human


_HUMAN_WRITES = {
    'github_sync_now': 'sync a project with GitHub',
    'github_disconnect': 'disconnect a project from GitHub',
    'code_sync_disable': 'disable code sync',
    'code_sync_sync_now': 'run code sync',
    'save_memory': 'replace project memory',
}
_RULE_WRITES = {
    'save_rules': 'save project rules',
    'save_shared_rules': 'save shared rules',
}


def install_project_write_gates(app: Flask, blueprint_name: str) -> None:
    """Attach to this app after local auth, so app recreation can reuse the blueprint."""
    rule_actions = {f'{blueprint_name}.{endpoint}': action for endpoint, action in _RULE_WRITES.items()}
    actions = {f'{blueprint_name}.{endpoint}': action for endpoint, action in _HUMAN_WRITES.items()}
    actions.update(rule_actions)

    @app.before_request
    def guard_project_writes():
        if request.method == 'OPTIONS':
            return None
        endpoint = request.endpoint or ''
        action = actions.get(endpoint)
        if action is None:
            return None
        refusal = refuse_non_human(action)
        if refusal is not None:
            return refusal
        if endpoint in rule_actions:
            return _require_human_passcode(request.get_json(silent=True) or {})
        return None
