"""A launcher run inside a Clayrune job must be bound to that job's id.

Grouping two manifests into one flow rests on one fact about real process
trees: the caller that attribution names for a command run by a job is the
job's root process. Real shell, real sockets, real psutil.
"""
import socket
import sys
from pathlib import Path

import pytest

from mc import agent_jobs, caller_attribution

CLIENT = ("import socket, sys\n"
          "socket.create_connection(('127.0.0.1', int(sys.argv[1]))).recv(1)\n")


def test_every_command_of_a_job_is_attributed_to_the_job_root(tmp_path):
    pytest.importorskip('psutil')
    if agent_jobs.resolve_shell(None)['shell'] != 'bash':
        pytest.skip('jobs do not run under bash on this host')
    client = tmp_path / 'client.py'
    client.write_text(CLIENT, encoding='utf-8')
    server = socket.socket()
    server.bind(('127.0.0.1', 0))
    server.listen()
    server.settimeout(30)
    port = server.getsockname()[1]
    one = f'"{Path(sys.executable).as_posix()}" "{client.as_posix()}" {port}'
    job = agent_jobs.start_job(
        project_id='p', session_id='s1', command=f'{one}; {one}', cwd=str(tmp_path),
        timeout_minutes=1, log_dir=tmp_path / 'logs')
    try:
        for _ in range(2):          # a suite split into two manifests
            conn, peer = server.accept()
            with conn:
                caller = caller_attribution.attribute_caller(
                    peer[0], peer[1], port, {job['pid']: 's1'})
                assert caller.pid == job['pid'], caller
                assert agent_jobs.job_for_process(job['pid'], 's1') == job['job_id']
                assert agent_jobs.job_for_process(job['pid'], 'other') is None
                conn.send(b'x')
        job['proc'].wait(timeout=30)
    finally:
        server.close()
        if job['proc'].poll() is None:
            job['proc'].kill()      # our own child, by its handle
