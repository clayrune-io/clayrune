"""Durable provenance for a human's conversion of a guarded chat."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

KEY = 'regular_chat_conversion'
SCHEDULE_HISTORY = 'converted_scheduled_run'
GUARDED = frozenset({
    'schedule', 'steward', 'night-review', 'dispatch', 'workflow',
    'hivemind_orchestrator', 'hivemind_worker', 'hivemind_reviewer',
})
CONTROL = 'Make this a regular chat'
GUIDANCE = (f'To continue in regular chat mode, the dashboard operator can select '
            f'“{CONTROL}” in the chat header and confirm with their passcode.')


def guarded(row: Mapping[str, Any]) -> bool:
    return (not row.get(KEY) and not (row.get('incognito') or row.get('housekeeping'))
            and (row.get('trigger_type') in GUARDED
                 or str(row.get('task') or '').lstrip().startswith('[Steward cycle]')))


def payload(row: Mapping[str, Any]) -> dict[str, Any]:
    return {'can_make_regular': guarded(row), KEY: row.get(KEY)}


def carry(row: Mapping[str, Any]) -> dict[str, Any]:
    conversion = row.get(KEY)
    return {KEY: conversion} if conversion else {}


def needs_fresh_claude(row: Mapping[str, Any], native_id: str) -> bool:
    conversion = row.get(KEY) or {}
    return bool(native_id and native_id in conversion.get('guarded_claude_ids', ()))


def native_trigger(row: Mapping[str, Any], native_id: str) -> str:
    if needs_fresh_claude(row, native_id):
        return (row.get(KEY) or {}).get('trigger_type') or 'schedule'
    return row.get('trigger_type') or 'manual'


def quote_steward_markers(history: str) -> str:
    """Keep markers in the handoff as quoted history, including nested turns."""
    return ''.join('> ' + line if line.lstrip().startswith('[Steward cycle]') else line
                   for line in history.splitlines(keepends=True))


def from_schedule(row: Mapping[str, Any], schedule_id: str) -> bool:
    origin = row.get(KEY) or row
    return origin.get('trigger_type') == 'schedule' and origin.get('trigger_id') == schedule_id


def assert_reuse(project_id: str, session_id: str, conversion: Any) -> None:
    """Recheck the durable mode under the project lock before taking a launch."""
    from mc.blueprints import agent_routes as ar
    from mc.isolated_launch import RevivalRefused

    latest = next((row for row in ar._load_agent_log(project_id)
                   if row.get('session_id') == session_id), {})
    if latest.get(KEY) != conversion:
        raise RevivalRefused('Chat mode changed while it was reopening. Try again.')
