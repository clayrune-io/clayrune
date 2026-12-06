"""Human gates for project blueprint writes, keyed by Flask endpoint."""
from flask import Blueprint, request

from mc.human_only_gate import refuse_non_human


_HUMAN_WRITES = {
    'github_sync_now': 'sync a project with GitHub',
    'github_disconnect': 'disconnect a project from GitHub',
    'code_sync_disable': 'disable code sync',
    'code_sync_sync_now': 'run code sync',
    'save_memory': 'replace project memory',
}


def install_project_write_gates(bp: Blueprint) -> None:
    """Install before registering the project blueprint."""
    actions = {f'{bp.name}.{endpoint}': action for endpoint, action in _HUMAN_WRITES.items()}

    @bp.before_request
    def guard_project_writes():
        if request.method == 'OPTIONS':
            return None
        action = actions.get(request.endpoint or '')
        if action is not None:
            return refuse_non_human(action)
        return None
