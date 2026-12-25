"""What a fresh chat is told about the jobs its predecessor left running.

A job started through `POST .../agent/<sid>/job` belongs to the server, not to
the CLI, so it survives a context rollover. The rollover note used to name only
the CLI's own background jobs: on 2026-12-21 a rolled chat did not know its test
suite was still running and started the whole suite a second time.

Read-only over mc/agent_jobs.py. The records live in server memory: after a
server restart there are none, so a job that died with the server is never
called running.
"""
from __future__ import annotations

import time
from typing import Any, Collection, Dict, List, Optional

from mc import agent_jobs

COMMAND_CHARS = 300
MAX_ROWS = 20

# Leads the section of the ordinary handoff. mc/agent_runtime.py strips it from
# a displayed message and static/js/triggered-collapse.js folds it: keep in step.
HANDOFF_HEAD = '=== Still running:'
STATE_HEAD = 'Still running (started through the job route, so they survived the roll):'


def short_command(command: Any) -> str:
    """One line, cut to a sane length. An agent wrote it: never trust its size."""
    text = ' '.join(str(command or '').split())
    return text if len(text) <= COMMAND_CHARS else text[:COMMAND_CHARS].rstrip() + ' [... cut]'


def _elapsed(seconds: float) -> str:
    minutes = int(max(0.0, seconds) // 60)
    if minutes < 1:
        return 'less than a minute'
    return f'{minutes} min' if minutes < 60 else f'{minutes // 60} h {minutes % 60} min'


def own_jobs(project_id: str, session_id: str) -> List[Dict[str, Any]]:
    """This session's jobs, the running ones first, then the newest first."""
    if not session_id:
        return []
    jobs = [j for j in agent_jobs.all_jobs()
            if j.get('session_id') == session_id and j.get('project_id') == project_id]
    jobs.sort(key=lambda j: (j.get('status') != 'running', -float(j.get('started_at') or 0)))
    return jobs


def job_rows(project_id: str, session_id: str, now: Optional[float] = None) -> Dict[str, Any]:
    """The answer of GET .../agent/<session>/job."""
    now = time.time() if now is None else now
    jobs = own_jobs(project_id, session_id)
    return {
        'jobs': [{
            'job_id': j.get('job_id'), 'status': j.get('status'),
            'command': short_command(j.get('command')), 'cwd': j.get('cwd'),
            'pid': j.get('pid'), 'exit_code': j.get('exit_code'),
            'started_at': j.get('started_at'), 'finished_at': j.get('finished_at'),
            'elapsed_seconds': max(0, round(
                float(j.get('finished_at') or now) - float(j.get('started_at') or now))),
            'log_path': j.get('log_path'),
        } for j in jobs[:MAX_ROWS]],
        'running': sum(j.get('status') == 'running' for j in jobs),
        'total': len(jobs),
    }


def find_same(project_id: str, session_id: str, command: str, cwd: str,
              shell: Any, timeout_minutes: float) -> Optional[Dict[str, Any]]:
    """This session's running job with the same command, folder, shell and limit.
    Another time limit is another request: the first job would be cut at its own."""
    for j in own_jobs(project_id, session_id):
        if (j.get('status') == 'running' and j.get('command') == command
                and j.get('cwd') == cwd and j.get('reports_to_chat')
                and j.get('requested_shell') == (shell or None)
                and j.get('timeout_minutes') == timeout_minutes):
            return j
    return None


def _lines(jobs: List[Dict[str, Any]], now: float) -> List[str]:
    out = []
    for j in jobs[:MAX_ROWS]:
        ends = ('reports into this chat by itself when it ends' if j.get('reports_to_chat')
                else 'started by Clayrune for this chat; does not report here')
        out.append(f"- job {j.get('job_id')}: RUNNING for "
                   f"{_elapsed(now - float(j.get('started_at') or now))}; do NOT start it again; "
                   f"{ends}. Folder: {j.get('cwd') or '(unknown)'}. "
                   f"Command: {short_command(j.get('command'))}")
    if len(jobs) > MAX_ROWS:
        out.append(f'- and {len(jobs) - MAX_ROWS} more')
    return out


def _running(project_id: str, session_id: str) -> List[Dict[str, Any]]:
    return [j for j in own_jobs(project_id, session_id) if j.get('status') == 'running']


def state_lines(project_id: str, session_id: str, *, job_url: str,
                now: Optional[float] = None, skip: Collection[str] = ()) -> str:
    """For the "Background jobs" part of the mid-task state block; '' if none.
    `skip`: job ids the block already describes on their own entry."""
    jobs = [j for j in _running(project_id, session_id) if j.get('job_id') not in skip]
    if not jobs:
        return ''
    return '\n'.join([STATE_HEAD, *_lines(jobs, time.time() if now is None else now),
                      f'- look at one: GET {job_url}/<job id>'])


def handoff_section(project_id: str, session_id: str, *, job_url: str,
                    now: Optional[float] = None) -> str:
    """The same for the handoff between two turns; '' if none."""
    jobs = _running(project_id, session_id)
    if not jobs:
        return ''
    return '\n'.join([f'{HANDOFF_HEAD} {len(jobs)} background job(s) this chat started ===',
                      *_lines(jobs, time.time() if now is None else now),
                      f'- look at one: GET {job_url}/<job id>'])
