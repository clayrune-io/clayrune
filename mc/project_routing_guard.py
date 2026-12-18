"""Caller gate for project creation and protected project-record fields."""
from __future__ import annotations

from flask import Response

from mc.blueprints.secrets_routes import _require_human_passcode
from mc.human_only_gate import refuse_non_human
from mc.lead_checkin_settings import KEYS as CHECKIN_KEYS


PROJECT_ROUTING_KEYS = frozenset({'id', 'project_path'})

_PROTECTED_KEYS = PROJECT_ROUTING_KEYS | CHECKIN_KEYS | {
    # Workspace aliases and internal records that change dispatch context.
    'workspace_path', 'workspace_dir', 'workspace_root', 'worktree_path',
    'cwd', 'agent_cwd', '_agent_cwd', 'working_dir', 'working_directory',
    '_is_ideas_workspace', '_is_incognito_project', '_is_onboarding_project',
    '_is_steward_workspace',
    # Engine, persona and tool selection.
    'provider', 'provider_overrides', 'provider_preferences_version',
    'agent_model', 'agent_effort', 'default_character', 'roster',
    'agent_channels', 'agent_remote_control', 'enabled_mcp_servers',
    'mcp_servers', 'skills', 'enabled_skills', 'disabled_skills', 'tools',
    'enabled_tools', 'disabled_tools',
    'steward_last_cycle_at',  # determines which newly installed skills a cycle sees
    # Text a person sends to an agent with one tap (mc/quick_replies.py).
    'quick_replies', 'quick_replies_hidden',
    'voice_test_workspace',
    # Remote destinations and records that carry publishing approvals.
    'app_address', 'app_url', 'social_queue', 'notify_push_enabled',
    'notify_turn_complete',
}
_PROTECTED_PREFIXES = ('github_', 'code_sync_', 'remote_', 'distiller_',
                       'mcp_', 'skill_', 'skills_', 'tool_', 'tools_')


def require_human_routing_write(data: dict, *, is_new: bool) -> tuple[Response, int] | None:
    """Refuse mixed bodies in full. Unset or unchanged keys still count as writes."""
    keys = sorted(key for key in data if key in _PROTECTED_KEYS or key.startswith(_PROTECTED_PREFIXES))
    if not is_new and not keys:
        return None
    action = 'create a project' if is_new else f'change protected project fields ({", ".join(keys)})'
    refusal = refuse_non_human(action)
    if refusal is not None:
        return refusal
    if not is_new and PROJECT_ROUTING_KEYS.intersection(data):
        return _require_human_passcode(data)
    return None
