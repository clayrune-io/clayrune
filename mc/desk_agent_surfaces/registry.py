"""The list of agent-listing surfaces (MC-1151 P3, DARK). Imports only.

`TEMPLATES` is what `desk_agent_prepare` and `desk_agent_export` take.
"""
from mc.desk_agent_surfaces import (
    chatgpt_directory, claude_plugin_directory, context7, llms_txt,
    markdown_for_agents, mcp_registry, skills_sh,
)

LISTINGS = {m.SURFACE.surface_id: m.SURFACE for m in (
    mcp_registry, claude_plugin_directory, chatgpt_directory, context7, skills_sh)}
DOCS = {m.SURFACE.surface_id: m.SURFACE for m in (llms_txt, markdown_for_agents)}
SURFACES = {**LISTINGS, **DOCS}
TEMPLATES = {sid: s.template for sid, s in SURFACES.items()}
