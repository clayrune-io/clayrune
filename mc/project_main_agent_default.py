"""The main agent a NEW project starts with when its creator did not choose one.

A project's main agent is `project['default_character']` ("global:<name>" /
"project:<name>"). `mc/lead_conversation.py` keys off that one field to give the
character a single continuing chat, so setting it at creation is what makes the
first conversation the lead conversation.

The new-project form always sends a choice (including a blank one, "no main
agent"). A body with NO `default_character` key — an API client, an older
dashboard tab — gets Claydo, the built-in base agent, provided Claydo is
actually installed. A reference to a character that does not exist is never
written. Existing projects are never touched: `seed` is only called on the
create path.

`DEFAULT_MAIN_AGENT` is mirrored in `static/js/project-form-main-agent.js`
(the form preselects it); `tests/test_project_main_agent_default.py` pins the
two to each other.
"""
from __future__ import annotations

from typing import Any

from mc import characters
from mc.core import _log

DEFAULT_MAIN_AGENT = 'global:claydo'


def default_exists(ref: str = DEFAULT_MAIN_AGENT) -> bool:
    """True when `ref` resolves to an installed character. Never raises."""
    scope, _, name = ref.partition(':')
    try:
        return characters.read_character(scope, name, include_body=False) is not None
    except Exception as e:
        _log(f"[project] main-agent default lookup for {ref} failed: {e}", flush=True)
        return False


def seed(record: dict[str, Any], body: dict[str, Any]) -> str | None:
    """Give a brand-new project record its default main agent.

    `body` is the create request. A `default_character` key in it — even a
    blank one, which is the user choosing "no main agent" — is the caller's
    decision and is left to the route's own validation. Returns the reference
    written, or None when nothing was.
    """
    if 'default_character' in body:
        return None
    if not default_exists():
        return None
    record['default_character'] = DEFAULT_MAIN_AGENT
    return DEFAULT_MAIN_AGENT
