"""When an action may run at all (contract 4.1, 4.2).

Both checks are made at apply time, by the server, from the request itself:
nothing the model wrote and nothing a tool returned can switch an action on."""
from __future__ import annotations

from flask import has_request_context, request

from mc import desk_dispatch, state

CONFIG_KEY = 'desk_agent_actions_enabled'
# The one request that answers a human-typed message in the Desk conversation.
ENDPOINT = 'desk_agent_chat.post_agent_chat'


def refusal() -> str | None:
    """Why this turn may not act, as a sentence for the reply; None when it may."""
    if (state.CONFIG or {}).get(CONFIG_KEY, True) is False:
        return 'actions are off in Settings.'
    if not has_request_context() or request.method != 'POST' or request.endpoint != ENDPOINT:
        return 'actions run only while answering a message typed in the Desk chat.'
    if desk_dispatch.chat_caller_refusal() is not None:
        return 'actions run only for a message typed in the Desk, not one sent by another agent.'
    return None
