"""A test that leaves its job running must not leave processes behind (MC-1299)."""
from __future__ import annotations

import psutil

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
