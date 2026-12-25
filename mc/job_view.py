"""What a person sees of a server-owned background job (MC-1236).

`mc.agent_jobs` runs the command and holds the only record of it, in memory.
This module turns that record into the one row shown in the owning chat, on the
session's Floor figure and on its project tile, and into the plain words that
say a session with no turn running is still working.

Read-only. Nothing here starts, stops or changes a job, and nothing is
persisted: after a server restart the new process knows no jobs, so a job that
died with the server cannot show as running.

A job whose tests already show as a test flow (mc/test_run_flows.py joins the
two by job_id) gets no row of its own: `coverage()` names those jobs.
"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Collection, Mapping
from typing import Any

from mc import agent_jobs, rollover_kept_jobs, state
from mc.core import _log

TEST_RUN_FLAG = 'test_run_progress_enabled'
# A finished job stays on the Floor figure and the project tile this long, so
# its outcome is seen there too. The chat keeps its line for as long as the
# server remembers the job.
RECENT_SECONDS = 10 * 60
MAX_ROWS = 100
SHORT_CHARS = 60

_guard = threading.Lock()
_covered: set[str] = set()      # a job that has a test run keeps it for good
_uncovered: set[str] = set()    # ended long enough ago that none can appear now
SETTLE_SECONDS = 60

_ENV = re.compile(r'^(?:[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|\'[^\']*\'|\S*)\s+)+')
_CD = re.compile(r'^(?:cd|Set-Location|pushd)\s+(?:"[^"]*"|\'[^\']*\'|[^;&|]+?)\s*(?:&&|;)\s*', re.I)
_LAUNCHER = re.compile(r'^(?:\S+\s+)?\S*test-run\.py["\']?\s+.*?(?:\s--\s+|\s--command\s+)')
_PATH = re.compile(r'(?:[A-Za-z]:)?(?:[^\s"\'=;|&<>]*[\\/])+([^\s"\'=;|&<>\\/]+)')
_INTERPRETER = re.compile(r'^(python|python3|node|py)(?:\.exe)?\b', re.I)


def short_command(command: str) -> str:
    """The command as a person reads it: same input, same text, never empty.

    Drops a leading `cd`, environment assignments and the test launcher's own
    arguments, and cuts every path down to its last name.
    """
    text = ' '.join(str(command or '').split())
    for pattern in (_CD, _ENV, _LAUNCHER, _ENV):
        stripped = pattern.sub('', text, count=1).strip()
        text = stripped or text
    # A quoted path to a program ("C:\...\python.exe") loses its quotes too.
    text = re.sub(r'^["\']([^"\']+)["\']', r'\1', text) if text[:1] in ('"', "'") else text
    text = _PATH.sub(lambda m: m.group(1), text)
    text = _INTERPRETER.sub(lambda m: m.group(1).lower(), text).strip(' "\'')
    if not text:
        return 'command'
    return text if len(text) <= SHORT_CHARS else text[:SHORT_CHARS - 1].rstrip() + '\u2026'


def _minutes(value: float) -> str:
    return f'{value:g} min'


def public(job: Mapping[str, Any], now: float) -> dict[str, Any]:
    """One job as a row. `state` is running | finished | failed | timeout, or
    unknown for a job kept through a rollover that was stopped or whose exit
    code could not be read."""
    running = job.get('status') == 'running'
    started = float(job.get('started_at') or now)
    finished = None if running else job.get('finished_at')
    code = job.get('exit_code')
    if running:
        kind, outcome = 'running', 'Running'
    elif job.get('timed_out'):
        kind = 'timeout'
        outcome = f'Timed out after {_minutes(float(job.get("timeout_minutes") or 0))} and was stopped'
    elif kept := rollover_kept_jobs.row_outcome(job):
        kind, outcome = kept    # MC-1149: stopped with its chat, or no readable exit code
    elif code == 0:
        kind, outcome = 'finished', 'Finished (exit code 0)'
    else:
        kind = 'failed'
        outcome = f'Failed (exit code {code})' if code is not None else 'Failed (no exit code)'
    command = str(job.get('command') or '')
    return {
        'job_id': job.get('job_id'), 'project_id': job.get('project_id'),
        'session_id': job.get('session_id'), 'short': short_command(command),
        'command': command, 'state': kind, 'outcome': outcome, 'exit_code': code,
        'started_at': started, 'finished_at': finished,
        'elapsed_seconds': max(0, round((finished or now) - started)),
        'log_path': job.get('log_path') or '',
    }


def hidden(job: Mapping[str, Any], sessions: Mapping[str, Mapping[str, Any]]) -> bool:
    """Same privacy line as the test-run Floor view."""
    from mc.test_run_floor import hidden_owner
    return (job.get('project_id') == '_incognito'
            or hidden_owner(sessions.get(job.get('session_id') or '', {})))


def _snapshot() -> list[dict[str, Any]]:
    return agent_jobs.all_jobs()


def coverage(jobs: Collection[Mapping[str, Any]]) -> set[str]:
    """The ids among `jobs` whose work a test flow already shows."""
    if state.CONFIG.get(TEST_RUN_FLAG) is not True:
        return set()
    ids = {str(j['job_id']) for j in jobs}
    with _guard:
        known = ids & _covered
        settled = ids & _uncovered
    unknown = [j for j in jobs if j['job_id'] not in known | settled]
    if not unknown:
        return known
    try:
        from mc.blueprints.test_run_routes import _storage
        store = _storage()
        requested: dict[str, set[str]] = {}
        for job in unknown:
            requested.setdefault(job['project_id'], set()).add(job['job_id'])
        found: set[str] = set()
        for project_id, job_ids in requested.items():
            found |= store.runtime_covered_jobs(project_id, job_ids)
    except Exception as e:
        # Unreadable test runs: show the job row. Twice beats not at all.
        _log(f'[job-view] test-run lookup failed: {e}', flush=True)
        return known
    now = time.time()
    with _guard:
        _covered.update(found & ids)
        _uncovered.update(
            j['job_id'] for j in unknown
            if j['job_id'] not in found and j.get('status') != 'running'
            and now - float(j.get('finished_at') or now) > SETTLE_SECONDS)
    return known | (found & ids)


def view(sessions: Mapping[str, Mapping[str, Any]], now: float | None = None) -> dict[str, Any]:
    """Every row to draw: running jobs and the ones finished in this server life.

    `jobs` never holds a job that a test flow shows. Those are in `covered`, so
    a client that cannot (yet) draw the flow still has the job to show.
    """
    now = time.time() if now is None else now
    jobs = [j for j in _snapshot() if not hidden(j, sessions)]
    jobs.sort(key=lambda j: (j.get('status') != 'running', -float(j.get('started_at') or 0)))
    jobs = jobs[:MAX_ROWS]
    covered = coverage(jobs)
    rows = [public(j, now) for j in jobs]
    for row in rows:
        row['recent'] = (row['state'] == 'running'
                         or now - float(row['finished_at'] or 0) < RECENT_SECONDS)
    return {'jobs': [r for r in rows if r['job_id'] not in covered],
            'covered': [r for r in rows if r['job_id'] in covered], 'now': now}


def running_label(session_id: str) -> str:
    """'' or the plain words for a session whose background work is running.

    The command is not repeated here: the job's own row carries it.
    """
    count = agent_jobs.open_job_count(session_id) if session_id else 0
    if not count:
        return ''
    return 'Running a background job' if count == 1 else f'Running {count} background jobs'


def recently_active(session_id: str, now: float | None = None) -> bool:
    """A job running, or finished lately enough that its outcome still shows."""
    now = time.time() if now is None else now
    return any(j.get('session_id') == session_id
               and (j.get('status') == 'running'
                    or now - float(j.get('finished_at') or 0) < RECENT_SECONDS)
               for j in _snapshot())
