"""The thread that runs the health checks (and the outcome-record pass).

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


def build_checks(*, scheduler, load_agent_log, config, is_role,
                 load_projects, git, data_dir) -> list:
    from mc import desk_due_notice, desk_keep_ready, learning_outcomes_poll
    from mc.schedule_alarm import ScheduleAlarm
    from mc.unpushed_alarm import UnpushedAlarm
    from mc.workflows import get_workflow, list_runs
    schedules = ScheduleAlarm(
        load_schedules=scheduler._load_schedules,
        load_agent_log=load_agent_log,
        compute_next_run=scheduler._compute_next_run,
        is_paused=lambda: bool(config.get('scheduler_paused')),
        is_role=is_role,
        load_workflow_runs=list_runs,
        workflow_exists=lambda wid: get_workflow(wid) is not None)
    unpushed = UnpushedAlarm(load_projects=load_projects, git=git)
    # Not an alarm: it shares this thread because it too must stay off the
    # turn path and the scheduler loop. Does nothing while its flag is off.
    outcomes = learning_outcomes_poll.build_check(
        config=config, load_projects=load_projects,
        load_agent_log=load_agent_log, data_dir=data_dir)
    return [{'name': 'schedule', 'every': 300, 'fn': schedules.check},
            {'name': 'unpushed', 'every': 1800, 'fn': unpushed.check},
            # Posts that need the person (MC-1301): not an alarm either.
            {'name': 'desk-due', 'every': 60, 'fn': desk_due_notice.check},
            # Keep 7 days of posts ready (MC-1301 unit 4): works on its own thread.
            {'name': 'desk-keep-ready', 'every': 300,
             'fn': lambda: desk_keep_ready.tick(load_projects)},
            {'name': 'learning-outcomes', 'every': 600, 'fn': outcomes.check}]


def start(*, state_path, push, load_project=None, first_delay: float = 90,
          **check_kwargs):
    def wants_push(project_id):
        # A project that muted pushes still gets the Inbox row.
        project = load_project(project_id) if (load_project and project_id) else None
        return bool((project or {}).get('notify_push_enabled', True))

    health_notice.wire(state_path, push, wants_push=wants_push)
    checks = build_checks(**check_kwargs)
    t = threading.Thread(target=_loop, args=(checks, first_delay),
                         daemon=True, name='health-watch')
    t.start()
    return t
