"""The actions the agent has, as data. An action not named here does not exist.

Each name is a module in this package with `USAGE` (one line for the agent's
instructions), `apply(ctx, args) -> dict` and `undo(ctx, receipt) -> None`.
There is deliberately no entry for approving, submitting for review, publishing,
starting or renewing a campaign, autopilot, a render, an account or a key;
`tests/test_desk_agent_act_gates.py` fails if one is added or reached."""
from __future__ import annotations

from importlib import import_module
from types import ModuleType

VERBS = ('set_text', 'set_title', 'set_time', 'set_state', 'create_piece', 'create_campaign', 'set_campaign_fields',
         'attach_account', 'attach_media', 'materialize', 'duplicate')


def get(name) -> ModuleType | None:
    if not isinstance(name, str) or name not in VERBS:
        return None
    return import_module(f'mc.desk_agent_act.{name}')


def usage() -> str:
    return '\n'.join(f'- {get(v).USAGE}' for v in VERBS)     # type: ignore[union-attr]
