"""The thread that runs the health checks.

Its own thread, not a step of the scheduler loop: one of the things it watches
for is that loop no longer getting to its schedules. A check that raises is
logged and tried again next time; none of them can affect what they read.
"""

from __future__ import annotations

import threading
import time

from mc import health_notice
from mc.core import _log

TICK_S = 60
_stop = threading.Event()


def run_due(checks: list, now: float) -> None:
    """``checks`` is [{'name', 'every', 'fn', 'next'}]; run the ones due."""
    for c in checks:
        if now < c.get('next', 0):
            continue
        c['next'] = now + c['every']
        try:
            c['fn']()
        except Exception as e:
            _log(f"[health] {c['name']} check failed: {e}")


def _loop(checks: list, first_delay: float) -> None:
    if _stop.wait(first_delay):
        return
    while True:
        run_due(checks, time.monotonic())
        if _stop.wait(TICK_S):
            return


def build_checks(*, scheduler, load_agent_log, config, is_role) -> list:
    from mc.schedule_alarm import ScheduleAlarm
    schedules = ScheduleAlarm(
        load_schedules=scheduler._load_schedules,
        load_agent_log=load_agent_log,
        compute_next_run=scheduler._compute_next_run,
        is_paused=lambda: bool(config.get('scheduler_paused')),
        is_role=is_role)
    return [{'name': 'schedule', 'every': 300, 'fn': schedules.check}]


def start(*, state_path, push, first_delay: float = 90, **check_kwargs):
    health_notice.wire(state_path, push)
    checks = build_checks(**check_kwargs)
    t = threading.Thread(target=_loop, args=(checks, first_delay),
                         daemon=True, name='health-watch')
    t.start()
    return t
