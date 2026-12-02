"""The pane reader retries lease cleanup if the guard connection closes."""
from collections import deque
from time import monotonic
from typing import Any, Callable


def poll(session: dict[str, Any], send: Callable) -> None:
    now = monotonic()
    pending = session.get('control_close_retry', {})
    for target, retry_at in pending.items():
        if retry_at <= now:
            send('Target.closeTarget', {'targetId': target})
            pending[target] = now + 0.5


def track(session: dict[str, Any], target: str) -> None:
    if target not in session.get('closed_control_targets', ()):
        session.setdefault('control_close_retry', {})[target] = 0.0


def confirmed(session: dict[str, Any], target: str) -> None:
    if session.get('page_disposition', {}).get(target) in ('agent-control', 'agent-popup'):
        session.setdefault('closed_control_targets', deque(maxlen=256)).append(target)
    session.get('control_close_retry', {}).pop(target, None)
