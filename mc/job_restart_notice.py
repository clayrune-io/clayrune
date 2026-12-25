"""Tell a chat that a server restart cut off a background job it waits for.

The job route promises the chat a follow-up turn when its job ends. The promise
lives in server memory (mc/agent_jobs.py `_jobs` and its watcher thread), so it
used to die with the server: the chat waited for good. While a job that reports to
its chat runs, a small record sits beside its log, `<job id>.running.json`.
`agent_routes._job_on_complete` removes it once the end is in the delivery store; a
record found at boot is a job nobody reported, and `deliver` tells the chat once,
through the same outbox and under the job's own event id. The job is never started
again: it may have been half through a write.

What became of the process comes from the boot reaper
(`process_ledger.last_reap`), which ends the jobs of the previous server. It can also
leave a live one alone without a word (no readable ledger, a pid missing from it), so a
job in neither of its sets is looked up here: still alive, and the notice says so; gone,
and it may have finished by itself in between, so the notice says its end is not known.

The record holds the command, which can hold a secret. It is written only to the
folder of the job's own output, is cut to COMMAND_CHARS, never written for an
off-the-record chat, and is gone when the job ends. The outbox keeps the notice as it
keeps every finish message.

A job kept through a context rollover (mc/rollover_kept_jobs.py) is a process the
chat's own CLI made earlier, not one the job route started. Its record says so
(`kept`) and holds when that process was made (`proc_started`), which is what tells
the job from a stranger under its pid; the time it was kept would not.

Not covered: if the power goes between the start of the job and the write of its
record, the chat hears nothing.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from mc import off_record, process_ledger
from mc.core import _atomic_write_text, _log

PREFIX = '[background job interrupted by a restart]'
SUFFIX = '.running.json'
COMMAND_CHARS = 4000
# `started_at` is taken just before the process is made; a slow start still counts.
SAME_START_SECONDS = 10
_FIELDS = ('job_id', 'project_id', 'session_id', 'pid', 'started_at', 'log_path')


def _path(log_dir: Path, job_id: str) -> Path:
    return Path(log_dir) / f'{job_id}{SUFFIX}'


def remember(job: dict[str, Any]) -> None:
    """Called at job start. Never raises: a job runs without its record too."""
    try:
        if (not job.get('reports_to_chat') or job['project_id'] == '_incognito'
                or off_record.id_off_record(job['session_id'])):
            return
        command = str(job['command'])
        if len(command) > COMMAND_CHARS:
            command = command[:COMMAND_CHARS] + ' [... cut]'
        row = {**{k: job[k] for k in _FIELDS}, 'command': command}
        proc_started = getattr(job.get('proc'), 'process_started', None)
        if isinstance(proc_started, (int, float)) and not isinstance(proc_started, bool):
            row.update(kept=True, proc_started=float(proc_started))
        _atomic_write_text(_path(Path(job['log_path']).parent, job['job_id']), json.dumps(row))
    except Exception as e:
        _log(f"[job-restart-notice] record of job {str(job.get('job_id'))[:8]} not written: {e}")


def forget(job: dict[str, Any]) -> None:
    """The end of this job is in the delivery store. Never raises."""
    try:
        _path(Path(job['log_path']).parent, job['job_id']).unlink(missing_ok=True)
    except Exception as e:
        _log(f"[job-restart-notice] record of job {str(job.get('job_id'))[:8]} not removed: {e}")


def _about(seconds: float) -> str:
    minutes = int(max(0.0, seconds) // 60)
    if minutes < 1:
        return 'less than a minute'
    return f'about {minutes} min' if minutes < 60 else f'about {minutes // 60} h {minutes % 60} min'


def _still_runs(pid: int, started: float) -> bool:
    """Is the job's own process alive? Another process under the same pid is not it. A
    live one whose start cannot be read counts as the job: a needless look costs less
    than the same command running twice."""
    if not process_ledger._pid_is_alive(pid):
        return False
    created = process_ledger._proc_identity(pid)[1]
    return created is None or abs(created - started) <= SAME_START_SECONDS


def _process_started(row: dict[str, Any]) -> float:
    """When the job's process was made. For a kept job that is before `started_at`."""
    made = row.get('proc_started')
    if isinstance(made, (int, float)) and not isinstance(made, bool):
        return float(made)
    return float(row['started_at'])


def _message(row: dict[str, Any], now: float) -> str:
    reap, started = process_ledger.last_reap, _process_started(row)
    first = 'Look'
    if row['pid'] in reap['ended']:
        fate = (f"The Clayrune server restarted and this job was cut off, {_about(now - started)} "
                "after it started. It did not finish.")
    elif row['pid'] in reap['left'] or _still_runs(row['pid'], started):
        first = f"First check whether pid {row['pid']} still runs. If it does not, look"
        fate = (f"The Clayrune server restarted while this job was running. Its process (pid "
                f"{row['pid']}) was not ended and may still be running, but its end will not "
                "be reported here.")
    else:
        try:
            wrote = _about(Path(row['log_path']).stat().st_mtime - started)
            wrote = f' Its log was last written {wrote} after it started.'
        except OSError:
            wrote = ''
        fate = ("The Clayrune server stopped while this job was running and has started again. The "
                "job was no longer running by then. How it ended is not known: it was cut off, or "
                f"it finished while no server was there to see it.{wrote}")
    return (f"{PREFIX} job {row['job_id']}\n{fate}\nIt was NOT started again: it may have been "
            f"half through a write. {first} at its output and at what it changed before you decide "
            f"to run it again.\nCommand: {row['command']}\n\nLog so far: {row['log_path']}\n\n"
            + ("This is a background command you started yourself in this chat. Clayrune kept it "
               "running when the chat's context rolled over." if row.get('kept') else
               "This is the job you started with POST .../agent/<session_id>/job."))


def _tell(store: Any, row: dict[str, Any], now: float) -> bool:
    event = (f"job:{row['job_id']}", row['project_id'], row['session_id'])
    if (off_record.id_off_record(row['session_id']) or store.committed_payload(*event)
            or store.completion_source_payload(*event)):
        return False
    payload = {'message': _message(row, now)}
    store.record_completion_source(*event, payload)
    return store.enqueue(*event, payload)


def deliver() -> int:
    """Boot phase, after the reaper and the delivery store: one notice per record the
    previous server left. A record that cannot be delivered stays for the next boot."""
    from mc import agent_jobs
    from mc.blueprints import agent_routes as ar
    store = ar._delivery_store
    # A second server beside a live one: those jobs still run and still report.
    if store is None or process_ledger.last_reap['owner_alive']:
        return 0
    sent, now = 0, time.time()
    for path in sorted(ar._job_log_dir().glob(f'*{SUFFIX}')):
        # The scheduler is already running: a job of this server is not cut off.
        if agent_jobs.get_job(path.name[:-len(SUFFIX)]) is not None:
            continue
        try:
            try:
                row = json.loads(path.read_text(encoding='utf-8'))
                complete = all(row.get(k) for k in (*_FIELDS, 'command'))
            except (ValueError, AttributeError):
                complete = False
            if complete:
                sent += bool(_tell(store, row, now))
            else:
                _log(f'[job-restart-notice] unreadable record dropped: {path.name}')
            path.unlink(missing_ok=True)
        except Exception as e:
            _log(f'[job-restart-notice] {path.name[:8]}: {type(e).__name__}: {e}')
    return sent
