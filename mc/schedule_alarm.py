"""Say so when an enabled schedule is not doing its job.

Five conditions, one notice per schedule:

- its last due fire failed to dispatch (``last_error`` on the row);
- it is overdue and the scheduler has not touched it, seen on two checks at
  least ``OVERDUE_S`` apart with no sleep in between;
- it is enabled but has no next run and none can be computed, so it never will;
- the workflow it runs no longer exists (the scheduler logs that as a skip);
- its last ``FAILS`` finished runs ended in error (agent runs, or for a
  workflow schedule its scheduled workflow runs).

Silent for: a disabled row (a failed one-shot excepted, the scheduler disables
that itself), the master pause, a slot skipped on purpose (those roll
``next_run`` forward), and a machine that was asleep (a gap between checks
restarts the clock). Steward-role rows have their own dispatcher and are not
checked. Reads only; it never edits a schedule or runs anything.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mc import health_notice
from mc.core import _log

PREFIX = 'schedule:'
OVERDUE_S = 600          # overdue this long, awake, before it counts
GAP_S = 900              # a longer silence between checks means we were not running
FAILS = 2                # consecutive error runs
ONCE_WINDOW = timedelta(days=7)   # how long a failed one-shot stays news

_ERROR = frozenset({'error', 'failed'})
_OK = frozenset({'completed', 'idle'})


def _parse(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _local(dt) -> str:
    return dt.astimezone().strftime('%Y-%m-%d %H:%M')


def _count_runs(rows: list, sched_id: str, prior: dict | None) -> dict:
    """Carry the consecutive-failure count forward. A continued schedule keeps
    ONE agent-log row and rewrites its status each fire, so the count cannot be
    read off the log; it is remembered, keyed on the newest ``ts`` counted."""
    runs = sorted((r for r in rows if r.get('trigger_id') == sched_id
                   and r.get('status') in _ERROR | _OK),
                  key=lambda r: r.get('ts') or '')
    state: dict = dict(prior) if prior else {'seen_ts': '', 'fails': 0, 'reason': ''}
    for row in runs:
        ts = row.get('ts') or ''
        if ts <= state['seen_ts']:
            continue
        state['seen_ts'] = ts
        if row.get('status') in _ERROR:
            state['fails'] += 1
            lines = str(row.get('summary') or '').strip().splitlines()
            state['reason'] = lines[0][:160] if lines else ''
        else:
            state['fails'], state['reason'] = 0, ''
    return state


def _workflow_rows(runs: list, sched_id: str) -> list:
    """A workflow's scheduled runs, shaped like agent-log rows for counting."""
    rows = []
    for run in runs:
        if run.get('trigger_type') != 'schedule':
            continue
        error = run.get('error') or next(
            (s.get('error') for s in (run.get('steps') or {}).values()
             if s.get('status') == 'failed' and s.get('error')), '')
        rows.append({'trigger_id': sched_id, 'ts': run.get('created') or '',
                     'status': run.get('status'), 'summary': error})
    return rows


class ScheduleAlarm:
    def __init__(self, *, load_schedules, load_agent_log, compute_next_run,
                 is_paused, is_role, load_workflow_runs=None,
                 workflow_exists=None):
        self._load_schedules = load_schedules
        self._load_agent_log = load_agent_log
        self._load_workflow_runs = load_workflow_runs or (lambda workflow_id: [])
        self._workflow_exists = workflow_exists or (lambda workflow_id: True)
        self._compute_next_run = compute_next_run
        self._is_paused = is_paused
        self._is_role = is_role
        self._last_check: datetime | None = None
        self._seen: dict = {}     # (sched_id, condition, value) -> first seen

    def check(self, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        if (self._last_check is None
                or (now - self._last_check).total_seconds() > GAP_S):
            self._seen = {}
        self._last_check = now
        if self._is_paused():
            # Neither raise nor clear: nothing is due, and taking notices down
            # here would only raise them again on resume.
            self._seen = {}
            return

        schedules = self._load_schedules()
        counts = dict(health_notice.get_data('schedule_runs'))
        logs: dict = {}
        seen: dict = {}
        live = set()
        for sched in schedules:
            sid = sched.get('id', '')
            if not sid or self._is_role(sched):
                continue
            key = PREFIX + sid
            live.add(key)
            try:
                verdict = self._judge(sched, now, counts, logs, seen)
            except Exception as e:
                _log(f'[health] schedule check failed for {sid}: {e}')
                continue
            if verdict is None:
                health_notice.clear(key)
            elif verdict:
                title, reason = verdict
                task = str(sched.get('task') or sched.get('workflow_id') or sid)
                first = task.strip().splitlines()[0][:80] if task.strip() else sid
                health_notice.raise_notice(
                    key, title, f'{first}: {reason}',
                    project_id=sched.get('project_id', ''))
        self._seen = seen
        for key in health_notice.keys(PREFIX):
            if key not in live:
                health_notice.clear(key)
        health_notice.set_data(
            'schedule_runs', {s: c for s, c in counts.items() if PREFIX + s in live})

    def _lasting(self, mark, now, seen) -> float:
        """Seconds this exact observation has held across checks."""
        first = self._seen.get(mark, now)
        seen[mark] = first
        return (now - first).total_seconds()

    def _judge(self, sched, now, counts, logs, seen):
        """(title, reason) = alarm; None = healthy, clear; () = not sure yet,
        leave whatever is up."""
        sid = sched['id']
        once = sched.get('schedule_type', 'once') == 'once'
        error = sched.get('last_error')
        workflow_id = sched.get('workflow_id')
        if workflow_id and not self._workflow_exists(workflow_id):
            if sched.get('enabled', True):
                if self._lasting((sid, 'no-workflow', workflow_id), now, seen) <= 0:
                    return ()      # a store read can fail once; look again
                return ('Scheduled task will never run',
                        'the workflow it runs no longer exists')
            if once and sched.get('last_run') and not error:
                return ()          # it fired into nothing: keep what is up
        if not sched.get('enabled', True):
            at = _parse(sched.get('last_error_at'))
            if once and error and at and now - at < ONCE_WINDOW:
                return ('Scheduled task did not run', f'failed to start: {str(error)[:160]}')
            counts.pop(sid, None)
            return None
        if error:
            return ('Scheduled task did not run', f'failed to start: {str(error)[:160]}')

        next_run = sched.get('next_run') or ''
        due = _parse(next_run)
        if due and (now - due).total_seconds() > OVERDUE_S:
            if self._lasting((sid, 'overdue', next_run), now, seen) < OVERDUE_S / 2:
                return ()
            return ('Scheduled task did not run',
                    f'it was due {_local(due)} and the scheduler has not run it')
        if not next_run and self._compute_next_run(dict(sched)) is None:
            if self._lasting((sid, 'no-next', ''), now, seen) <= 0:
                return ()
            return ('Scheduled task will never run',
                    'it is enabled but no next run time can be worked out from its settings')

        rows = self._runs_of(sched, logs)
        if rows is not None:
            counts[sid] = _count_runs(rows, sid, counts.get(sid))
            if counts[sid]['fails'] >= FAILS:
                reason = counts[sid]['reason'] or 'no error text was captured'
                return ('Scheduled task keeps failing',
                        f"the last {counts[sid]['fails']} runs ended in error: {reason}")
        return None

    def _runs_of(self, sched, logs) -> list | None:
        workflow_id = sched.get('workflow_id')
        if workflow_id:
            return _workflow_rows(self._load_workflow_runs(workflow_id), sched['id'])
        pid = sched.get('project_id', '')
        if not pid:
            return None
        if pid not in logs:
            logs[pid] = self._load_agent_log(pid)
        return logs[pid]
