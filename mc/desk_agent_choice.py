"""Resolve the agent for Desk work in a project."""

from mc import desk
from mc.desk_autopilot import grant


def desk_agent_ref(project: dict, campaign: dict | None = None, *, presence: dict | None = None) -> str | None:
    """Use the project's Desk pick, with a stored campaign pick as fallback."""
    if presence is None:
        presence = desk.get_presence(project.get('id') or '') or {}
    return presence.get('desk_agent') or ((campaign or {}).get('how') or {}).get('agent') or None


def drafting_agent_ref(project: dict, campaign: dict | None = None) -> str | None:
    """Campaign drafting uses the choice made at Activate. Desk chat stays live."""
    approval = grant(campaign)
    if approval:
        return approval['autopilot']['agent']
    return desk_agent_ref(project, campaign)
