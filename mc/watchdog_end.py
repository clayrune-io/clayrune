"""Who ended the chat: the note the Guardian leaves when it kills a silent one.

The spawner's callback reads it (mc/delegation_delivery.callback_payload). Without
it the spawner got status=error over a line from the middle of the work, named as
the final message (2026-12-21).

The note names the process that was ended, so it needs no clearing: a chat that
was started again has another process, and its next end is judged by itself.
"""
from __future__ import annotations

from typing import Any

KEY = '_watchdog_end'


def note(session: dict[str, Any], proc: Any, silent_secs: float) -> None:
    session[KEY] = {'pid': getattr(proc, 'pid', None), 'silent_s': int(silent_secs)}


def reason(child: dict[str, Any]) -> str:
    """The sentence for the callback, or '' when something else ended the turn."""
    end = child.get(KEY)
    if not isinstance(end, dict) or child.get('status') != 'error':
        return ''
    pid = getattr(child.get('proc'), 'pid', None)
    if pid is None or pid != end.get('pid'):
        return ''
    return (f"Clayrune's watchdog ended this chat after {end.get('silent_s', 0)} seconds "
            "without output. The task is not finished.")
