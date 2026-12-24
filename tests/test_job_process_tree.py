"""A test that leaves its job running must not leave processes behind (MC-1299)."""
from __future__ import annotations

import subprocess
import sys

import psutil
import pytest

import job_process_tree
from test_background_job_endpoint import _end_job_threads, _py, _wait_for, client  # noqa: F401

SLEEP = _py('import time; time.sleep(30)')


def test_the_teardown_ends_what_the_shell_started(client):  # noqa: F811
    body = client.post('/api/project/p1/agent/s1/job', json={'command': SLEEP}).get_json()
    shell = psutil.Process(body['pid'])
    assert _wait_for(lambda: any('python' in c.name().lower() for c in shell.children(recursive=True)))
    started = shell.children(recursive=True)

    _end_job_threads()

    _gone, alive = psutil.wait_procs(started, timeout=5)
    for left in alive:      # this test's own processes: end them before failing
        left.kill()
    assert not alive, [p.pid for p in alive]


@pytest.fixture
def sleeper():
    proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    yield proc
    proc.kill()
    proc.wait(timeout=10)


def _refuse(self):
    raise psutil.AccessDenied(self.pid)


def test_a_refused_suspend_still_ends_the_tree(sleeper, monkeypatch):
    monkeypatch.setattr(psutil.Process, 'suspend', _refuse)
    job_process_tree.kill_tree(sleeper)
    assert sleeper.poll() is not None


def test_a_survivor_is_reported_and_not_ignored(sleeper, monkeypatch):
    monkeypatch.setattr(psutil.Process, 'kill', _refuse)
    monkeypatch.setattr(sleeper, 'wait', lambda timeout=None: None)
    monkeypatch.setattr(psutil, 'wait_procs', lambda procs, timeout: ([], [p for p in procs if p.is_running()]))
    with pytest.raises(AssertionError, match='still running'):
        job_process_tree.kill_tree(sleeper)
    monkeypatch.undo()
