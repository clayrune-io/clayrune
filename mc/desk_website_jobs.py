"""Run a site build, deploy or push in Clayrune's tracked job runner."""
from __future__ import annotations

import ctypes
import os
import subprocess
from pathlib import Path

from mc import agent_jobs, desk


def start(label: str, argv: list[str], worktree: Path, project: str, version: str, complete) -> None:
    from mc.blueprints import agent_routes, secrets_routes

    job_handle = None
    session_id = f'desk-website:{version}'

    def kill(proc):
        secrets_routes._kill_process_tree(proc, job_handle)

    def spawn(args, **kwargs):
        nonlocal job_handle
        if os.name == 'nt':
            kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            kwargs['start_new_session'] = True
        proc = subprocess.Popen(args, **kwargs)
        try:
            if os.name == 'nt':
                job_handle = secrets_routes._win_job_object_for(proc.pid)
            agent_routes._register_process(proc, label, 'agent_job', session_id, project)
        except Exception:
            kill(proc)
            proc.wait(timeout=10)
            raise
        return proc

    def done(result):
        try:
            if job_handle:
                from ctypes import wintypes
                ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(job_handle))
            agent_routes._unregister_process(result['pid'])
        finally:
            complete(result)

    if desk.STORE_PATH is None:
        raise RuntimeError('The Desk store is unavailable.')
    agent_jobs.start_job(project_id=project, session_id=session_id, command=label, cwd=str(worktree),
                         timeout_minutes=10, log_dir=desk.STORE_PATH.parent / 'agent_job_logs',
                         direct_argv=argv, popen=spawn, kill_fn=kill, on_complete=done)


def shell_argv(command: str) -> list[str]:
    shell = agent_jobs.resolve_shell('bash')
    if shell['shell'] != 'bash':
        raise ValueError('Install Bash to run this website connection’s build and deploy commands.')
    return agent_jobs.build_argv(shell['shell'], shell['path'], command)
