"""Serialize the server's context reading and effective rollover limit."""

from typing import Any

from mc import agent_runtime, state
from mc.core import _log
from mc.rollover_request import main_context_tokens, resolution_inputs
from mc.rollover_threshold import resolve


def payload(session: dict[str, Any]) -> dict[str, Any]:
    tokens = main_context_tokens(session, session.get('claude_session_id', ''),
                                 session.get('context_tokens'))
    provider = session.get('provider') or 'claude'
    try:
        window = agent_runtime.get_runtime(provider.lower()).capabilities().context_window
    except Exception:
        window = None

    limit = source = guard = None
    if tokens is not None:
        try:
            result = resolve(resolution_inputs(session, tokens), state.CONFIG)
            reason, _, guard = result.reason.partition('/')
            limit, source = result.tokens, reason.partition(':')[0]
        except Exception as error:
            _log(f'[context-meter] Could not resolve rollover limit: {error}')

    return {
        'context_tokens': tokens,
        'context_window': window,
        'context_rollover_limit': limit,
        'context_rollover_source': source,
        'context_rollover_guard': guard or None,
    }
