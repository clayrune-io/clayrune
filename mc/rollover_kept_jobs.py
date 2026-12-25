"""Background jobs that outlive a context rollover (MC-1149 phase 2).

A mid-turn rollover ends the old CLI with its whole process tree, so a command
the agent started with `run_in_background` died with it and the fresh context
was only told it was dead. Measured 2026-12-24 (claude 2.1.357, Windows 11,
docs/_journal/663e0c81-rollover-bg-jobs.md): when ONLY the CLI process is
ended, the job keeps running, keeps writing its output file and finishes, 3
runs of 3. The CLI does not hold its shells in a kill-on-close job object.

So at a mid-turn roll, and only there:

  * `plan` picks the jobs to keep, from what phase 1 recorded when each job
    started (mc/bg_job_liveness.py: pid + create time of the processes that
    hold the output file). A process is kept only when it is under the old CLI
    right now AND its create time matches the record. No record, a reused pid,
    more than one root, a job already past its time limit, or anything that
    cannot be read: the job is not kept and dies with the tree, as before.
  * `keep` ends the old CLI and everything under it except the kept jobs and
    their own children, then hands each kept job to mc/agent_jobs.py as an
    ordinary server-owned job. From there on it is the job route's machinery:
    one watcher, one time limit, the restart blocker, the chat row, and the
    finish message through `agent_routes._job_on_complete` and the delivery
    outbox, under the event id `job:<job id>` (so it is delivered once).

A kept job no longer hangs under any CLI, so a second roll does not touch it,
and an entry that carries `kept_job_id` is never adopted twice.

Exit code. Windows: a handle is opened on the job's root shell while it still
runs, and the code is read from that handle when it ends. Linux and macOS: the
exit status of a process that is not our child cannot be read, so the code is
reported as unknown. `finish_message` never says a job succeeded unless the
code was really read.

Time limit: the job route's default, counted from the moment the job STARTED,
not from the roll. When it runs out the job's tree is ended and the chat is
told it timed out.

`end_for_session` ends a chat's kept jobs without a follow-up turn: Stop,
closing the chat, and a roll whose new session did not start.

Every process this module ends is one it found under the session's own CLI or
under a kept job, by pid and create time. Nothing is ended by name.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, cast

from mc import agent_jobs, state
from mc.core import _log

_IS_WIN = sys.platform == 'win32'
# The class as it was at import: a test that swaps subprocess.Popen for a
# function must not turn the isinstance check in `_plan` into a TypeError.
_POPEN = subprocess.Popen
# How far a recorded create time may sit from the live one (the same bound as
# bg_job_liveness.liveness).
SAME_START_SECONDS = 1.0
POLL_SECONDS = 1.0
TAIL_BYTES = agent_jobs.TAIL_BYTES
# Console hosts end by themselves once their last client is gone. Ending one by
# hand ends every process attached to it, which could be a kept job.
_LEAVE_ALONE = frozenset({'conhost.exe'})

# Why `end_for_session` ended a job. Shown in the job's row.
CHAT_STOPPED = 'the chat was stopped'
CHAT_CLOSED = 'the chat was closed'
NO_NEW_SESSION = 'the new session did not start after the rollover'

_lock = threading.Lock()
# job_id -> facts about a kept job, for the life of this server.
_kept: Dict[str, Dict[str, Any]] = {}
# session_id -> the thread that is ending that chat's old CLI around its kept jobs.
_ending: Dict[str, threading.Thread] = {}


def time_limit_minutes() -> float:
    """The job route's default limit (agent_routes.agent_job_start)."""
    cap = state.CONFIG.get('background_wait_max_minutes', agent_jobs.DEFAULT_TIMEOUT_MINUTES)
    try:
        cap = float(cap)
    except (TypeError, ValueError):
        cap = 0.0
    default = float(agent_jobs.DEFAULT_TIMEOUT_MINUTES)
    return min(default, cap) if cap > 0 else default


# ── process identity ─────────────────────────────────────────────────────────

def _psutil():
    try:
        import psutil  # type: ignore[import-not-found]
        return psutil
    except Exception:
        return None


def _alive(proc: Any) -> bool:
    """Is `proc` (a psutil.Process) still the running process it was made for?
    psutil compares the create time, so a reused pid is not it. Never raises."""
    try:
        if not proc.is_running():
            return False
        return _IS_WIN or proc.status() != 'zombie'
    except Exception:
        return False


def _matches(proc: Any, create_time: Any) -> bool:
    """Is `proc` alive AND the process recorded with this create time?"""
    try:
        return (abs(float(proc.create_time()) - float(create_time)) < SAME_START_SECONDS
                and _alive(proc))
    except Exception:
        return False


class _ExitHandle:
    """Windows: a handle on a process that is not our child, opened while it
    runs. It keeps the pid from being reused and lets the real exit code be
    read afterwards. Elsewhere it holds nothing and knows no code."""

    _SYNCHRONIZE, _QUERY_LIMITED, _STILL_ACTIVE = 0x00100000, 0x1000, 259

    def __init__(self, pid: int, create_time: float):
        self.handle = None
        if not _IS_WIN:
            return
        try:
            from ctypes import wintypes as w
            k32 = ctypes.WinDLL('kernel32', use_last_error=True)
            k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
            k32.OpenProcess.restype = w.HANDLE
            k32.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
            k32.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
            k32.CloseHandle.argtypes = [w.HANDLE]
            self._k32 = k32
            handle = k32.OpenProcess(self._SYNCHRONIZE | self._QUERY_LIMITED, False, int(pid))
            if not handle:
                return
            made, a, b, c = w.FILETIME(), w.FILETIME(), w.FILETIME(), w.FILETIME()
            ok = k32.GetProcessTimes(handle, ctypes.byref(made), ctypes.byref(a),
                                     ctypes.byref(b), ctypes.byref(c))
            started = ((made.dwHighDateTime << 32) | made.dwLowDateTime) / 1e7 - 11644473600.0
            # The handle now pins whatever holds this pid: only keep it when
            # that is the recorded process.
            if not ok or abs(started - float(create_time)) >= SAME_START_SECONDS:
                k32.CloseHandle(handle)
                return
            self.handle = handle
        except Exception as e:
            _log(f"[kept-jobs] no exit handle for pid {pid}: {e}")
            self.handle = None

    def exit_code(self) -> Optional[int]:
        """The exit code once the process has ended; None while it runs or
        when it cannot be read."""
        if not self.handle:
            return None
        try:
            from ctypes import wintypes as w
            code = w.DWORD()
            if not self._k32.GetExitCodeProcess(self.handle, ctypes.byref(code)):
                return None
            return None if code.value == self._STILL_ACTIVE else int(code.value)
        except Exception:
            return None

    def close(self) -> None:
        handle, self.handle = self.handle, None
        if handle:
            try:
                self._k32.CloseHandle(handle)
            except Exception as e:
                _log(f"[kept-jobs] closing an exit handle failed: {e}")


class KeptProcess:
    """A job that was started by the old CLI, shaped like the `Popen` that
    mc/agent_jobs.py watches: `pid`, `wait`, `poll`, `kill`.

    The job is its root shell and the other processes recorded as holding its
    output file. It has ended when all of those are gone. Whatever else is
    still alive under it at that moment is ended too, so that nothing is left
    running that no one owns.

    `poll()` is None while the job runs. Once it has ended it is the root
    shell's real exit code, or still None when the code could not be read;
    `ended` tells the two apart.
    """

    def __init__(self, root: Any, holders: List[Any], output_file: Optional[str],
                 old_cli: Any = None):
        self.pid = root.pid
        self._root_ctime = float(root.create_time())
        self._holders = list(holders)
        self._tree: Dict[int, Any] = {}
        self._output_file = output_file
        self._mirror = None
        self._copied = 0
        # Holding the old CLI's Popen keeps its pid from being reused while the
        # job runs: the job's processes still name that pid as their parent,
        # and a later tree kill of an unrelated process that was handed the
        # same pid would take the job with it.
        self._old_cli = old_cli
        self._exit = _ExitHandle(self.pid, self._root_ctime)
        self.code_known = False
        self.returncode: Optional[int] = None
        self.ended = False
        self.killed = False
        self.left_behind = 0
        self.stdin = self.stdout = self.stderr = None
        self._guard = threading.Lock()

    @property
    def process_started(self) -> float:
        """When the job's own process was made: before the rollover, so earlier
        than the job record's `started_at` (mc/job_restart_notice.py reads it)."""
        return self._root_ctime

    def mirror_to(self, log_file: Any) -> None:
        """Copy the job's output file into `log_file` (the job's own log under
        agent_job_logs) while it runs, so the job row and the job route show
        real output."""
        self._mirror = log_file

    def _copy_output(self) -> None:
        if self._mirror is None or not self._output_file:
            return
        try:
            with open(self._output_file, 'rb') as fh:
                fh.seek(self._copied)
                data = fh.read()
            if data:
                self._mirror.write(data)
                self._mirror.flush()
                self._copied += len(data)
        except FileNotFoundError:
            pass
        except Exception as e:
            _log(f"[kept-jobs] copying output of pid {self.pid} failed: {e}")
            self._mirror = None

    def _alive_holders(self) -> List[Any]:
        return [h for h in self._holders if _alive(h)]

    def _note_tree(self, alive: List[Any]) -> None:
        """Remember the processes now under the job, so the ones it leaves
        behind can be ended by identity later. Ended ones are dropped."""
        fresh: Dict[int, Any] = {}
        for h in alive:
            try:
                for child in h.children(recursive=True):
                    fresh[child.pid] = child
            except Exception:
                continue
        for pid, proc in self._tree.items():
            if pid not in fresh and _alive(proc):
                fresh[pid] = proc
        self._tree = fresh

    def _end_processes(self, procs: List[Any]) -> int:
        count = 0
        for p in procs:
            try:
                if p.name().lower() in _LEAVE_ALONE or not p.is_running():
                    continue
                p.kill()    # psutil refuses a pid that was reused
                count += 1
            except Exception:
                continue
        return count

    def _finish(self) -> None:
        with self._guard:
            if self.ended:
                return
            code = self._exit.exit_code()
            self.code_known = code is not None
            self.returncode = code
            self.left_behind = self._end_processes(list(self._tree.values()))
            self._copy_output()
            self._exit.close()
            self._old_cli = None
            self.ended = True

    def poll(self) -> Optional[int]:
        if self.ended:
            return self.returncode
        if self._alive_holders():
            return None
        self._finish()
        return self.returncode

    def wait(self, timeout: Optional[float] = None) -> Optional[int]:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            alive = [] if self.ended else self._alive_holders()
            if not alive:
                self._finish()
                return self.returncode
            self._note_tree(alive)
            self._copy_output()
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                raise subprocess.TimeoutExpired(f'kept job pid {self.pid}', timeout or 0)
            time.sleep(POLL_SECONDS if left is None else max(0.05, min(POLL_SECONDS, left)))

    def kill(self) -> None:
        """End the job's whole tree: its recorded processes and all that is
        under them. Used by the time limit, Stop, and the Process Manager."""
        self.killed = True
        alive = self._alive_holders()
        self._note_tree(alive)
        self._end_processes(list(self._tree.values()) + alive)

    terminate = kill


class TrackerHandle:
    """What the process tracker holds for a kept job. Its `poll()` is never
    None once the job has ended, also when the exit code could not be read:
    the Process Manager takes None for "still running" and would then end
    whatever process has the pid by now."""

    ENDED_CODE_UNKNOWN = -1

    def __init__(self, kept: KeptProcess):
        self._kept = kept
        self.pid = kept.pid

    def poll(self) -> Optional[int]:
        code = self._kept.poll()
        return self.ENDED_CODE_UNKNOWN if code is None and self._kept.ended else code

    def wait(self, timeout: Optional[float] = None) -> Optional[int]:
        return self._kept.wait(timeout)

    def kill(self) -> None:
        self._kept.kill()

    terminate = kill


# ── choosing what to keep ────────────────────────────────────────────────────

def plan(session: Dict[str, Any], old_proc: Any) -> List[Dict[str, Any]]:
    """The background jobs of `session` to keep through the roll that is about
    to end `old_proc`. [] when none qualifies; then the caller kills the whole
    tree as before. Stamps `ended_before_roll` on a recorded job that had
    already ended by itself. Never raises."""
    try:
        return _plan(session, old_proc)
    except Exception as e:
        _log(f"[kept-jobs] planning failed, nothing is kept: {e}")
        return []


def _plan(session: Dict[str, Any], old_proc: Any) -> List[Dict[str, Any]]:
    psutil = _psutil()
    jobs = session.get('_mt_bg_jobs') or []
    # Only a plain Popen of our own: a shim proxy's pid is not the CLI's.
    if psutil is None or not jobs or not isinstance(old_proc, _POPEN):
        return []
    under_cli = {c.pid: c for c in psutil.Process(old_proc.pid).children(recursive=True)}
    limit_s = time_limit_minutes() * 60
    now = time.time()
    keeps: List[Dict[str, Any]] = []
    claimed: set = set()
    for job in jobs:
        recorded = job.get('holders')
        if job.get('kept_job_id') or not isinstance(recorded, list) or not recorded:
            continue
        live = []
        for h in recorded:
            try:
                proc = under_cli.get(int(h['pid']))
                if proc is not None and _matches(proc, h['create_time']):
                    live.append(proc)
            except Exception:
                continue
        if not live:
            if not any(_pid_exists(psutil, h) for h in recorded):
                job['ended_before_roll'] = True
            continue
        pids = {p.pid for p in live}
        roots = [p for p in live if _parent_pid(p) not in pids]
        started = job.get('started')
        if len(roots) != 1 or pids & claimed or not isinstance(started, (int, float)):
            continue
        remaining_s = limit_s - (now - float(started))
        if remaining_s < 60:
            continue    # at or past its limit: it ends with the tree
        claimed |= pids
        keeps.append({'job': job, 'root': roots[0], 'holders': live,
                      'remaining_minutes': remaining_s / 60.0})
    return keeps


def _pid_exists(psutil: Any, holder: Dict[str, Any]) -> bool:
    try:
        return _matches(psutil.Process(int(holder['pid'])), holder['create_time'])
    except Exception:
        return False


def _parent_pid(proc: Any) -> Optional[int]:
    try:
        return proc.ppid()
    except Exception:
        return None


# ── ending the old CLI around the kept jobs ──────────────────────────────────

def _spared_pids(keeps: List[Dict[str, Any]]) -> set:
    spared: set = set()
    for k in keeps:
        for h in k['holders']:
            spared.add(h.pid)
            try:
                spared.update(c.pid for c in h.children(recursive=True))
            except Exception:
                continue
    return spared


def _victims(old_proc: Any, spared: set) -> List[Any]:
    """Everything under the old CLI that is not a kept job, found BEFORE the
    CLI is ended (afterwards its children can no longer be listed). On Linux
    and macOS also the other members of the CLI's own process group, which the
    group kill used today reaches."""
    psutil = _psutil()
    if psutil is None:
        return []
    found = {c.pid: c for c in psutil.Process(old_proc.pid).children(recursive=True)}
    if not _IS_WIN:
        try:
            from mc import proc_kill
            pgid = os.getpgid(old_proc.pid)  # pyright: ignore[reportAttributeAccessIssue]
            if proc_kill._group_is_ours_to_kill(old_proc.pid, pgid):
                for p in psutil.process_iter():
                    try:
                        if os.getpgid(p.pid) == pgid:  # pyright: ignore[reportAttributeAccessIssue]
                            found.setdefault(p.pid, p)
                    except Exception:
                        continue
        except Exception as e:
            _log(f"[kept-jobs] process group of pid {old_proc.pid} not read: {e}")
    me = os.getpid()
    ancestors = {me}
    try:
        ancestors.update(a.pid for a in psutil.Process(me).parents())
    except Exception:
        pass
    return [p for pid, p in found.items()
            if pid not in spared and pid != old_proc.pid and pid not in ancestors]


def end_cli_sparing(old_proc: Any, keeps: List[Dict[str, Any]]) -> Dict[str, int]:
    """End `old_proc` and all under it except the kept jobs and their own
    children. The CLI goes first, so it can start nothing new and cannot
    delete the jobs' output files on a tidy exit. Never raises."""
    ended = failed = 0
    try:
        victims = _victims(old_proc, _spared_pids(keeps))
    except Exception as e:
        _log(f"[kept-jobs] listing the tree of pid {old_proc.pid} failed: {e}")
        victims = []
    try:
        old_proc.kill()
    except Exception as e:
        _log(f"[kept-jobs] could not end CLI pid {old_proc.pid}: {e}")
    for p in victims:
        try:
            if p.name().lower() in _LEAVE_ALONE:
                continue
            p.kill()    # psutil refuses a pid that was reused
            ended += 1
        except Exception as e:
            if type(e).__name__ != 'NoSuchProcess':
                failed += 1
    try:
        old_proc.wait(timeout=10)
    except Exception as e:
        _log(f"[kept-jobs] CLI pid {old_proc.pid} did not exit: {e}")
    return {'ended': ended, 'failed': failed}


# ── handing a kept job to the job machinery ──────────────────────────────────

def keep(session: Dict[str, Any], old_proc: Any, keeps: List[Dict[str, Any]], *,
         log_dir: Path, cwd: str, on_complete: Callable[[Dict[str, Any]], None],
         register: Callable[..., Any], unregister: Callable[[int], Any],
         identity: Callable[[int], Any]) -> List[str]:
    """Adopt each planned job as a server-owned job, then end the old CLI
    around them on a background thread. Returns the new job ids.

    The jobs are adopted FIRST: a job that cannot be adopted drops out of
    `keeps` and so dies with the tree, instead of being left unowned.
    `register`/`unregister`/`identity` are the process tracker's
    (agent_routes._register_process and friends); `on_complete` is
    agent_routes._job_on_complete."""
    project_id = session.get('project_id', '')
    session_id = session.get('session_id', '')
    adopted: List[Dict[str, Any]] = []
    for k in keeps:
        try:
            job_id = _adopt(k, old_proc, project_id=project_id, session_id=session_id,
                            log_dir=log_dir, cwd=cwd, on_complete=on_complete,
                            register=register, unregister=unregister, identity=identity)
        except Exception as e:
            _log(f"[kept-jobs] {session_id[:12]}: a job could not be kept and ends with "
                 f"the old process: {e}")
            continue
        k['job']['kept_job_id'] = job_id
        adopted.append(k)
    ender = threading.Thread(target=end_cli_sparing, args=(old_proc, adopted), daemon=True,
                             name=f'kept-jobs-roll-{session_id[:8]}')
    with _lock:
        _ending[session_id] = ender
    ender.start()
    return [k['job']['kept_job_id'] for k in adopted]


def settle(session_id: str, timeout: float = 10.0) -> None:
    """Wait until the old CLI of this chat's roll has been ended. The state
    block is built right after `keep`; without this, a job that was NOT kept
    could still be seen alive for a moment and be reported as a survivor.
    Returns at once when no roll is ending anything. Never raises."""
    with _lock:
        ender = _ending.get(session_id)
    if ender is None:
        return
    try:
        ender.join(timeout)
    except Exception as e:
        _log(f"[kept-jobs] waiting for the old CLI of {session_id[:12]} failed: {e}")
    with _lock:
        if _ending.get(session_id) is ender and not ender.is_alive():
            _ending.pop(session_id, None)


def _adopt(k: Dict[str, Any], old_proc: Any, *, project_id: str, session_id: str,
           log_dir: Path, cwd: str, on_complete: Callable[[Dict[str, Any]], None],
           register: Callable[..., Any], unregister: Callable[[int], Any],
           identity: Callable[[int], Any]) -> str:
    entry = k['job']
    kept = KeptProcess(k['root'], k['holders'], entry.get('output_file'), old_cli=old_proc)
    command = str(entry.get('input') or '(command not recorded)')
    info: Dict[str, Any] = {
        'proc': kept, 'session_id': session_id, 'project_id': project_id,
        'output_file': entry.get('output_file'), 'task_id': entry.get('task_id'),
        'started': float(entry['started']), 'adopted': time.time(), 'cancelled': None,
    }

    def _popen(_argv, **kwargs):
        kept.mirror_to(kwargs.get('stdout'))
        return kept

    def _done(result: Dict[str, Any]) -> None:
        try:
            unregister(kept.pid)
        except Exception as e:
            _log(f"[kept-jobs] unregister of pid {kept.pid} failed: {e}")
        if info['cancelled']:
            _forget_restart_record(result)
            return
        on_complete(result)

    job = agent_jobs.start_job(
        project_id=project_id, session_id=session_id, command=command, cwd=cwd,
        timeout_minutes=k['remaining_minutes'], log_dir=log_dir,
        kill_fn=lambda proc: proc.kill(), on_complete=_done, popen=cast(Any, _popen),
        reports_to_chat=True)
    with _lock:
        _kept[job['job_id']] = info
    try:
        register(TrackerHandle(kept), f"kept job {job['job_id'][:8]}", 'agent_job',
                 session_id, project_id, command, identity=identity(kept.pid))
    except Exception as e:
        # Unregistered, the job would be missed by a shutdown and by the next
        # boot's reaper. It still has its watcher and its time limit.
        _log(f"[kept-jobs] job {job['job_id'][:8]} not in the process tracker: {e}")
    _log(f"[kept-jobs] {session_id[:12]}: kept pid {kept.pid} through the rollover as job "
         f"{job['job_id'][:8]}, {k['remaining_minutes']:.0f} min left of its limit")
    return job['job_id']


def _forget_restart_record(result: Dict[str, Any]) -> None:
    from mc import job_restart_notice
    job_restart_notice.forget(result)


# ── what other modules ask ───────────────────────────────────────────────────

def is_kept(job_id: Any) -> bool:
    with _lock:
        return job_id in _kept


def row_outcome(job: Any) -> Optional[tuple]:
    """(state, words) for the row of a kept job that ended in a way the job
    route's own words would get wrong: stopped with its chat, or ended with an
    exit code nobody could read (that is not "Failed"). None for every other
    job (mc/job_view.py)."""
    with _lock:
        info = _kept.get(str((job or {}).get('job_id') or ''))
    if info is None:
        return None
    if info['cancelled']:
        return ('unknown', f"Stopped: {info['cancelled']}")
    if info['proc'].killed:
        return ('unknown', 'Stopped from the Process Manager')
    if info['proc'].ended and not info['proc'].code_known:
        return ('unknown', 'Ended (exit code not known)')
    return None


def end_for_session(session_id: str, reason: str) -> int:
    """End every kept job of this chat that still runs, with no follow-up
    turn: the chat was stopped or closed, or its roll did not complete.
    Returns how many. The processes are ended on a background thread (the
    caller may hold the project lock). Never raises."""
    try:
        with _lock:
            mine = [(jid, info) for jid, info in _kept.items()
                    if info['session_id'] == session_id and not info['cancelled']
                    and agent_jobs.is_running(jid)]
            for item in mine:
                item[1]['cancelled'] = reason
        if not mine:
            return 0

        def _end():
            for jid, info in mine:
                try:
                    info['proc'].kill()
                    _log(f"[kept-jobs] ended job {jid[:8]} (pid {info['proc'].pid}): {reason}")
                except Exception as e:
                    _log(f"[kept-jobs] ending job {jid[:8]} failed: {e}")

        threading.Thread(target=_end, daemon=True,
                         name=f'kept-jobs-end-{session_id[:8]}').start()
        return len(mine)
    except Exception as e:
        _log(f"[kept-jobs] end_for_session failed: {e}")
        return 0


def roll_line(job_ids: List[str], open_tasks: List[str]) -> str:
    """The chat line for the background work of a roll that planned to keep
    jobs; '' when there is nothing to say. `open_tasks` is what
    background_tasks.drain returned."""
    if not job_ids:
        return (f"[interrupt stopped {len(open_tasks)} background task(s) with the old "
                f"process: {'; '.join(open_tasks)}]" if open_tasks else '')
    n = len(job_ids)
    text = (f"[Rollover kept {n} background job{'s' if n != 1 else ''} running. "
            f"{'Their results arrive' if n != 1 else 'Its result arrives'} here when "
            f"{'they end' if n != 1 else 'it ends'}.")
    others = len(open_tasks) - n
    if others > 0:
        text += (f" {others} other background task{'s' if others != 1 else ''} ended with "
                 "the old process.")
    return text + ']'


def state_line(entry: Dict[str, Any], now: Optional[float] = None) -> str:
    """One background job's "process:" line in the rollover state block, for
    a job this module knows more about than its process ids say; '' for any
    other job (mc/bg_job_liveness.py then reports what it sees)."""
    job_id = entry.get('kept_job_id')
    if not job_id:
        if entry.get('ended_before_roll'):
            return ("  process: ENDED by itself before a rollover -> Read the output file "
                    "for its result. Do not start it again unless a new run is needed.")
        return ''
    job = agent_jobs.public_job(job_id)
    if job is None:
        return (f"  process: was kept through an earlier rollover as job {job_id}; the server "
                "has restarted since and no longer knows it -> check the output file before "
                "starting it again.")
    if job.get('status') == 'running':
        now = time.time() if now is None else now
        left = float(job.get('timeout_minutes') or 0) - (now - float(job.get('started_at') or now)) / 60
        return (f"  process: STILL RUNNING. Clayrune kept it through the rollover as job {job_id} "
                "-> do NOT start it again; you will get its result as a new message in this "
                f"chat when it ends (time limit: {max(0, int(left))} more min).")
    return (f"  process: ENDED after the rollover that kept it (job {job_id}, "
            f"{_outcome(job, job_id)}) -> its result was sent to this chat as a message. "
            "Do not start it again unless a new run is needed.")


def kept_ids(entries: Any) -> frozenset:
    """Job ids of the kept jobs among these `_mt_bg_jobs` entries."""
    return frozenset(e['kept_job_id'] for e in entries or [] if e.get('kept_job_id'))


def _outcome(job: Dict[str, Any], job_id: str) -> str:
    with _lock:
        info = _kept.get(job_id)
    if info and info['cancelled']:
        return f"ended by Clayrune: {info['cancelled']}"
    if job.get('timed_out'):
        return 'timed out and was stopped'
    if info and info['proc'].killed:
        return 'stopped from the Process Manager'
    if info is None or not info['proc'].code_known:
        return 'exit code unknown'
    return f"exit code {job.get('exit_code')}"


def _tail(path: Optional[str]) -> str:
    if not path:
        return ''
    try:
        with open(path, 'rb') as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - TAIL_BYTES))
            return fh.read().decode('utf-8', errors='replace')
    except OSError:
        return ''


def _run_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 90:
        return f'{seconds:.0f} s'
    minutes = int(seconds // 60)
    return f'{minutes} min' if minutes < 60 else f'{minutes // 60} h {minutes % 60} min'


def finish_message(result: Dict[str, Any]) -> str:
    """The follow-up turn for a kept job that ended; '' for a job this module
    did not keep (agent_routes._job_on_complete then writes its own).

    States an exit code only when it was read from the job's own process."""
    with _lock:
        info = _kept.get(str(result.get('job_id') or ''))
    if info is None:
        return ''
    proc = info['proc']
    # From the job's own start: the part before the roll counts too.
    ran = _run_time(info['adopted'] - info['started'] + float(result.get('duration_s') or 0))
    if result.get('timed_out'):
        how = (f"reached its time limit after running {ran} and was stopped by Clayrune. "
               "It did not finish")
    elif proc.killed:
        # A stopped shell reports exit code 1, the same as a failed command.
        how = (f"was stopped from the Process Manager after running {ran}. "
               "It did not finish")
    elif proc.code_known:
        how = (f"ended after running {ran}, exit code {proc.returncode} (read from the job's "
               f"own shell process, pid {proc.pid})")
    else:
        how = (f"ended after running {ran}. Its exit code is UNKNOWN: "
               + ("this system does not report the exit code of a process the server did not "
                  "start" if not _IS_WIN else "it could not be read from the process")
               + ". Do not assume it succeeded; judge it by its output")
    output_file = info['output_file'] or '(not recorded)'
    tail = _tail(info['output_file']) or result.get('tail') or ''
    left = (f"\n{proc.left_behind} process(es) the job left running were ended with it."
            if proc.left_behind else '')
    return (
        f"[background job finished] job {result.get('job_id')} {how}.{left}\n"
        f"Command: {result.get('command')}\n\n"
        f"Output file: {output_file}\n"
        f"Copy kept by Clayrune: {result.get('log_path')}\n\n"
        f"Last output:\n{tail if tail else '(no output)'}\n\n"
        "This is the job you started with run_in_background before the context rollover. "
        "Clayrune kept it running through the rollover. Continue the work it was part of.")
