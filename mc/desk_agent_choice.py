"""Resolve the agent for Desk work in a project."""

from mc import desk


def desk_agent_ref(project: dict, campaign: dict | None = None) -> str | None:
    """Use the project's Desk pick, with a stored campaign pick as fallback."""
    presence = desk.get_presence(project.get('id') or '') or {}
    return presence.get('desk_agent') or ((campaign or {}).get('how') or {}).get('agent') or None
