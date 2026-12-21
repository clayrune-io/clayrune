"""Was a chat's effort level picked for the engine it runs on?

Codex takes levels above `high` only when somebody picked them for Codex: an
agent set to `max` for Claude can land on Codex (project default, fallback), and
must not get dearer there unasked. The answer is stored on the chat as
`requested_effort_for`, next to `requested_effort`, and a resumed chat keeps it.
A chat from before this field has none, so it stays at `high`.
"""
from __future__ import annotations

from typing import Any, Mapping

from mc import agent_runtime, provider_preferences


def engine_of_model(model: str) -> str:
    """The engine a request means when it names a model and no provider.

    For the dispatch route only. A chat that is revived, a Steward role or a
    fallback replays a saved model and effort: nobody picks anything there.
    """
    return 'codex' if model and model in agent_runtime.get_runtime('codex').model_efforts() else ''


def picked_for(provider: str, config: Mapping[str, Any], project: Mapping[str, Any],
               *, requested: str, character: Mapping[str, Any] | None = None,
               override: str | None = None, asked: str = '',
               prior: Mapping[str, Any] | None = None) -> str:
    """`provider`, or '' when the level was not picked for it (or cannot be told).

    `requested` is the level that won; the arguments mirror the order in which
    agent_routes._requested_effort chose it.
    """
    if not requested:
        return ''
    if override is not None and asked == provider:
        return provider
    if prior is not None:
        same = (prior.get('requested_effort') or '') == requested
        return provider if same and prior.get('requested_effort_for') == provider else ''
    engine = (character or {}).get('engine') or {}
    pinned = engine.get('provider') == provider and engine.get('effort') == requested
    if override is not None:
        return provider if pinned else ''
    if engine.get('effort'):
        return provider if pinned else ''
    return provider if provider_preferences.effort_picked(config, project, provider) else ''
