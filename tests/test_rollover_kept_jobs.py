"""MC-1149 phase 2: a background job that runs when a chat's context rolls over
keeps running, and its result reaches the chat afterwards.

Every process here is this test's own. The "CLI" is a python child that starts
a "job" (it holds an output file open and writes to it until the test lets it
go, then exits with a chosen code) and one more child nothing has a record of.
No model CLI is started. Everything is ended by the handle it was made with.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from job_process_tree import kill_tree  # noqa: E402
from mc import agent_jobs, job_view  # noqa: E402
from mc import bg_job_liveness as bl  # noqa: E402
from mc import rollover_kept_jobs as rk  # noqa: E402
from test_midturn_rollover import _session, env  # noqa: E402,F401

_REAL_POPEN = subprocess.Popen
WIN = sys.platform == 'win32'
# The base interpreter: the venv's python.exe is a launcher on Windows and the
# real python would be its child (see tests/test_bg_job_liveness.py).
EXE = getattr(sys, '_base_executable', None) or sys.executable
QUIET = 'stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL'

FAKE_CLI = f'''
import json, subprocess, sys, time
exe, job_py, out, release, code, grandchild = sys.argv[1:7]
job = subprocess.Popen([exe, job_py, exe, out, release, code, grandchild], {QUIET})
stray = subprocess.Popen([exe, '-c', 'import time; time.sleep(300)'], {QUIET})
sys.stdout.write(json.dumps({{'job': job.pid, 'stray': stray.pid}}) + chr(10))
sys.stdout.flush()
time.sleep(300)
'''

FAKE_JOB = f'''
import os, subprocess, sys, time
exe, out, release, code, grandchild = sys.argv[1:6]
f = open(out, 'a')
if grandchild == '1':
    child = subprocess.Popen([exe, '-c', 'import time; time.sleep(300)'], {QUIET})
    f.write('child %d' % child.pid + chr(10))
f.write('started' + chr(10))
f.flush()
while not os.path.exists(release):
    f.write('tick' + chr(10))
    f.flush()
    time.sleep(0.05)
f.write('DONE-MARKER' + chr(10))
f.flush()
sys.exit(int(code))
'''


def _wait(pred, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


def _gone(proc: psutil.Process) -> bool:
    try:
        return not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(agent_jobs, '_jobs', {})
    monkeypatch.setattr(rk, '_kept', {})
    monkeypatch.setattr(rk, 'POLL_SECONDS', 0.1)
    yield
    for info in list(rk._kept.values()):
        info['proc'].kill()
    for thread in threading.enumerate():
        if thread.name.startswith(('agent-job-', 'kept-jobs-')):
            thread.join(timeout=20)
            assert not thread.is_alive(), f'{thread.name} did not end'


@pytest.fixture()
def tree(tmp_path):
    """Makes a fake CLI with one job and one unrecorded child under it."""
    cli_py, job_py = tmp_path / 'fake_cli.py', tmp_path / 'fake_job.py'
    cli_py.write_text(FAKE_CLI, encoding='utf-8')
    job_py.write_text(FAKE_JOB, encoding='utf-8')
    made: list[psutil.Process] = []
    clis = []

    def _make(code=7, grandchild=False, name='job'):
        out, release = tmp_path / f'{name}.output', tmp_path / f'{name}.release'
        cli = _REAL_POPEN([EXE, str(cli_py), EXE, str(job_py), str(out), str(release),
                           str(code), '1' if grandchild else '0'],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        clis.append(cli)
        assert cli.stdout is not None
        pids = json.loads(cli.stdout.readline())
        t = SimpleNamespace(cli=cli, job=psutil.Process(pids['job']),
                            stray=psutil.Process(pids['stray']), out=out, release=release,
                            child=None)
        made.extend([t.job, t.stray])
        assert _wait(lambda: out.exists() and 'tick' in out.read_text()), 'the job never wrote'
        if grandchild:
            found = re.search(r'child (\d+)', out.read_text())
            assert found, 'the job did not name its child'
            t.child = psutil.Process(int(found.group(1)))
            made.append(t.child)
        return t

    yield _make
    for cli in clis:
        if cli.poll() is None:
            cli.kill()
        cli.wait(timeout=10)
        for pipe in (cli.stdin, cli.stdout):
            if pipe is not None:
                pipe.close()
    for proc in made:
        try:
            if proc.is_running():   # psutil checks the create time: never a reused pid
                proc.kill()
        except psutil.NoSuchProcess:
            pass
    _gone_all, alive = psutil.wait_procs(made, timeout=10)
    assert not alive, f'still running: {[p.pid for p in alive]}'


def _entry(t, **over):
    return {'tool': 'Bash', 'input': 'python suite.py', 'tool_use_id': 'bg1',
            'output_file': str(t.out), 'task_id': 'bg1', 'moved_on_timeout': False,
            'started': time.time() - 30,
            'holders': [{'pid': t.job.pid, 'create_time': t.job.create_time(),
                         'name': t.job.name()}], **over}


class Roll:
    """The roll as agent_interrupt does it, with the tracker and the delivery
    path replaced by lists."""

    def __init__(self, tmp_path):
        self.tmp, self.done, self.registered, self.unregistered = tmp_path, [], [], []

    def session(self, t, **entry):
        return {'project_id': 'p1', 'session_id': 's1', 'proc': t.cli,
                '_mt_bg_jobs': [_entry(t, **entry)]}

    def keep(self, session, cli, keeps):
        return rk.keep(session, cli, keeps, log_dir=self.tmp / 'logs', cwd=str(self.tmp),
                       on_complete=self.done.append,
                       register=lambda proc, *a, **k: self.registered.append(proc),
                       unregister=self.unregistered.append,
                       identity=lambda pid: ('python.exe', 0.0))

    def roll(self, t, **entry):
        session = self.session(t, **entry)
        keeps = rk.plan(session, t.cli)
        assert len(keeps) == 1, 'the recorded job was not planned to be kept'
        ids = self.keep(session, t.cli, keeps)
        assert len(ids) == 1
        assert _wait(lambda: t.cli.poll() is not None), 'the old CLI was not ended'
        return session, ids[0]


@pytest.fixture()
def roll(tmp_path):
    return Roll(tmp_path)


# ── the roll itself ──────────────────────────────────────────────────────────

def test_a_recorded_job_survives_the_roll_and_an_unrecorded_child_does_not(tree, roll):
    t = tree()
    # The record as phase 1 makes it: the processes under the CLI that hold the file.
    holders = bl.holder_pids(str(t.out), t.cli.pid)
    assert holders is not None and [h['pid'] for h in holders] == [t.job.pid], holders
    session, job_id = roll.roll(t, holders=holders)

    assert _wait(lambda: _gone(t.stray)), 'a child with no record outlived the roll'
    assert not _gone(t.job), 'the recorded job died with the old CLI'
    size = t.out.stat().st_size
    assert _wait(lambda: t.out.stat().st_size > size), 'the job stopped writing its output'
    assert agent_jobs.is_running(job_id) and session['_mt_bg_jobs'][0]['kept_job_id'] == job_id
    assert [p.pid for p in roll.registered] == [t.job.pid], 'not in the process tracker'
    assert roll.done == []

    t.release.touch()
    assert _wait(lambda: roll.done), 'the end of the job was never reported'
    result = roll.done[0]
    message = rk.finish_message(result)
    assert message.startswith(f'[background job finished] job {job_id} ')
    assert 'Command: python suite.py' in message and f'Output file: {t.out}' in message
    assert 'DONE-MARKER' in message.split('Last output:')[1], 'the last lines are missing'
    # The 30 s before the roll count as run time.
    assert re.search(r'after running 3\d s', message), message
    if WIN:
        assert result['exit_code'] == 7 and 'exit code 7 (read from' in message
    else:
        assert result['exit_code'] is None and 'UNKNOWN' in message
    assert 'DONE-MARKER' in Path(result['log_path']).read_text(), 'no copy of the output'
    assert roll.unregistered == [t.job.pid]
    time.sleep(0.5)
    assert len(roll.done) == 1, 'reported more than once'


def test_a_reused_pid_with_another_create_time_is_not_spared(tree, roll):
    t = tree()
    stale = [{'pid': t.job.pid, 'create_time': t.job.create_time() - 3600, 'name': 'python'}]
    session = roll.session(t, holders=stale)
    assert rk.plan(session, t.cli) == []
    assert 'kept_job_id' not in session['_mt_bg_jobs'][0]


def test_nothing_is_kept_without_a_usable_record(tree, roll):
    t, other = tree(), tree(name='other')
    for holders in (None, [], [{'pid': 'x'}],
                    # A live process of ours with the right create time, but not under this CLI.
                    [{'pid': other.job.pid, 'create_time': other.job.create_time()}]):
        assert rk.plan(roll.session(t, holders=holders), t.cli) == [], holders
    # No start time, or a job already at its time limit: it ends with the tree.
    limit_s = rk.time_limit_minutes() * 60
    assert rk.plan(roll.session(t, started=None), t.cli) == []
    assert rk.plan(roll.session(t, started=time.time() - limit_s + 30), t.cli) == []
    assert len(rk.plan(roll.session(t, started=time.time() - limit_s + 600), t.cli)) == 1
    # Not our own Popen (a shim proxy): nothing is kept.
    assert rk.plan(roll.session(t), SimpleNamespace(pid=t.cli.pid)) == []
    assert not _gone(t.job) and not _gone(other.job), 'planning must not end anything'


def test_the_jobs_own_children_are_spared_and_ended_with_it(tree, roll):
    t = tree(grandchild=True, code=0)
    roll.roll(t)
    assert _wait(lambda: _gone(t.stray))
    time.sleep(0.5)
    assert not _gone(t.child), "the job's own child was ended at the roll"
    t.release.touch()
    assert _wait(lambda: roll.done)
    assert _wait(lambda: _gone(t.child)), 'a process the job left behind has no owner'
    assert '1 process(es) the job left running were ended with it' in rk.finish_message(
        roll.done[0])


# ── after the roll ───────────────────────────────────────────────────────────

def test_stop_after_the_roll_ends_the_job_and_sends_no_result(tree, roll):
    t = tree()
    _session_, job_id = roll.roll(t)
    assert rk.end_for_session('another-chat', rk.CHAT_STOPPED) == 0
    time.sleep(0.3)
    assert not _gone(t.job)

    assert rk.end_for_session('s1', rk.CHAT_STOPPED) == 1
    assert _wait(lambda: _gone(t.job)), 'Stop left the kept job running'
    assert _wait(lambda: not agent_jobs.is_running(job_id))
    assert _wait(lambda: roll.unregistered == [t.job.pid])
    assert roll.done == [], 'a stopped job must not start a new turn'
    row = job_view.public(agent_jobs.public_job(job_id) or {}, time.time())
    assert (row['state'], row['outcome']) == ('unknown', 'Stopped: the chat was stopped')
    assert rk.end_for_session('s1', rk.CHAT_STOPPED) == 0


def test_the_result_is_delivered_once_across_two_rolls(tree, roll):
    t = tree()
    session, job_id = roll.roll(t)
    entry = session['_mt_bg_jobs'][0]
    assert 'STILL RUNNING' in rk.state_line(entry) and 'do NOT start it again' in rk.state_line(entry)

    # The second roll: a new CLI, which has no job of its own on record.
    second = tree(name='second')
    session['proc'] = second.cli
    assert rk.plan(session, second.cli) == [], 'a kept job must not be adopted twice'
    kill_tree(second.cli)     # so the second roll ends its whole tree, as today
    time.sleep(0.5)
    assert not _gone(t.job), 'the second roll ended the kept job'
    assert agent_jobs.is_running(job_id) and 'STILL RUNNING' in rk.state_line(entry)

    t.release.touch()
    assert _wait(lambda: roll.done)
    time.sleep(0.5)
    assert [r['job_id'] for r in roll.done] == [job_id], 'not delivered exactly once'
    line = rk.state_line(entry)
    assert 'ENDED after the rollover that kept it' in line
    assert ('exit code 7' if WIN else 'exit code unknown') in line


def test_an_exit_code_that_cannot_be_read_is_reported_as_unknown(tree, roll, monkeypatch):
    # What Linux and macOS always give, and Windows when no handle could be opened.
    monkeypatch.setattr(rk._ExitHandle, 'exit_code', lambda self: None)
    t = tree(code=0)
    _session_, job_id = roll.roll(t)
    t.release.touch()
    assert _wait(lambda: roll.done)
    result = roll.done[0]
    message = rk.finish_message(result)
    assert result['exit_code'] is None
    assert 'Its exit code is UNKNOWN' in message and 'Do not assume it succeeded' in message
    assert 'exit code 0' not in message and 'exited' not in message
    row = job_view.public(agent_jobs.public_job(job_id) or {}, time.time())
    assert (row['state'], row['outcome']) == ('unknown', 'Ended (exit code not known)')
    # The process tracker must not take an ended job for a running one.
    assert roll.registered[0].poll() == rk.TrackerHandle.ENDED_CODE_UNKNOWN


def test_a_kept_job_is_stopped_at_its_time_limit(tree, roll):
    t = tree()
    session = roll.session(t)
    keeps = rk.plan(session, t.cli)
    assert 0 < keeps[0]['remaining_minutes'] <= rk.time_limit_minutes() - 0.5
    keeps[0]['remaining_minutes'] = 0.02
    roll.keep(session, t.cli, keeps)
    assert _wait(lambda: roll.done), 'the time limit never ended the job'
    assert _gone(t.job) and roll.done[0]['timed_out'] is True
    message = rk.finish_message(roll.done[0])
    assert 'reached its time limit' in message and 'It did not finish' in message
    assert 'exit code' not in message


def test_a_job_stopped_from_the_process_manager_is_not_called_a_failure(tree, roll):
    t = tree()
    roll.roll(t)
    roll.registered[0].kill()       # what POST /api/processes/<pid>/kill does
    assert _wait(lambda: roll.done)
    message = rk.finish_message(roll.done[0])
    assert 'was stopped from the Process Manager' in message and 'exit code' not in message


# ── what the new context is told ─────────────────────────────────────────────

def test_a_job_that_ended_before_the_roll_is_reported_as_ended(tree, roll):
    t = tree()
    session = roll.session(t)
    t.release.touch()
    assert _wait(lambda: _gone(t.job))
    assert rk.plan(session, t.cli) == []
    entry = session['_mt_bg_jobs'][0]
    assert entry.get('ended_before_roll') is True
    assert 'ENDED by itself before a rollover' in rk.state_line(entry)
    text = bl.render_jobs([entry], job_url='URL', kept_line=rk.state_line)
    assert 'ENDED by itself' in text and 'DEAD' not in text


def test_the_chat_line_counts_kept_and_ended_tasks():
    assert rk.roll_line(['a'], ['x']) == (
        '[Rollover kept 1 background job running. Its result arrives here when it ends.]')
    assert rk.roll_line(['a', 'b'], ['x', 'y', 'z']) == (
        '[Rollover kept 2 background jobs running. Their results arrive here when they end. '
        '1 other background task ended with the old process.]')
    assert rk.roll_line([], ['x']) == (
        '[interrupt stopped 1 background task(s) with the old process: x]')
    assert rk.roll_line([], []) == ''
    assert '\u2014' not in rk.roll_line(['a', 'b'], ['x', 'y', 'z'])


# ── through the real route ───────────────────────────────────────────────────

def _route_roll(env, t, monkeypatch, tmp_path):  # noqa: F811
    ar = env['ar']
    monkeypatch.setattr(ar, '_job_log_dir', lambda: tmp_path / 'job_logs')
    monkeypatch.setattr(ar, '_proc_identity', lambda pid: ('python.exe', 0.0))
    # A second job on record that cannot be kept (no start time): it ends with the tree.
    lost = {'tool': 'Bash', 'input': 'python other.py', 'tool_use_id': 'bg2',
            'output_file': str(tmp_path / 'other.output'), 'started': None,
            'holders': [{'pid': t.stray.pid, 'create_time': t.stray.create_time()}]}
    session = _session(t.cli, _mt_main_tokens=250_000, _mt_bg_jobs=[_entry(t), lost])
    env['sessions']['worker-1'] = session
    payload, status = ar.agent_interrupt('p1', _internal={
        'session_id': 'worker-1', 'message': 'm', 'midturn': True, 'proc': t.cli,
        'tokens': 250_000,
        'build_state': lambda cwd: ar._midturn.build_roll_state_block(session, cwd)})
    assert status == 200, payload
    env['join_respawns']()
    return ar, session, session['_mt_bg_jobs'][0].get('kept_job_id')


def test_route_a_midturn_roll_keeps_the_job_and_its_result_reaches_the_chat(
        env, tree, monkeypatch, tmp_path):  # noqa: F811
    t = tree()
    ar, session, job_id = _route_roll(env, t, monkeypatch, tmp_path)
    assert job_id, 'the roll did not keep the recorded job'
    assert env['events'] == [], 'the whole-tree kill ran at a roll that kept a job'
    assert _wait(lambda: t.cli.poll() is not None), 'the old CLI was not ended'
    assert _wait(lambda: _gone(t.stray)), 'a child with no record outlived the roll'
    assert not _gone(t.job), 'the recorded job died with the old CLI'
    assert ('[Rollover kept 1 background job running. Its result arrives here when it ends.]'
            in session['log_lines'])
    assert f'[background-job:{job_id}]' in session['log_lines'], 'no row for the job in the chat'

    assert _wait(lambda: env['new_proc'].stdin.written), 'the fresh session got no prompt'
    prompt = json.loads(env['new_proc'].stdin.written[0])['message']['content']
    jobs_part = prompt.split('--- Background jobs ---', 1)[1]
    assert 'STILL RUNNING' in jobs_part and 'do NOT start it again' in jobs_part
    assert f'as job {job_id}' in jobs_part and str(t.out) in jobs_part
    assert jobs_part.count(job_id) == 1, 'the kept job is listed twice'
    # The job that was not kept is reported dead, never as a survivor: the
    # block waits until the old CLI and the rest of its tree are gone.
    other = jobs_part.split('python other.py', 1)[1]
    assert 'process: DEAD' in other and 'ALIVE' not in jobs_part
    assert jobs_part.count('process: DEAD') == 1

    event = (f'job:{job_id}', 'p1', 'worker-1')
    assert ar._delivery_store.completion_source_payload(*event) is None
    t.release.touch()
    assert _wait(lambda: ar._delivery_store.completion_source_payload(*event) is not None)
    message = ar._delivery_store.completion_source_payload(*event)['message']
    assert 'DONE-MARKER' in message and 'before the context rollover' in message
    assert ('exit code 7' if WIN else 'UNKNOWN') in message
    # The outbox row is written just after the source row, by the job's watcher thread.
    assert _wait(lambda: ar._delivery_store.status('outbox', event[0], 'p1') is not None)


def test_route_stop_after_a_roll_ends_the_kept_job(env, tree, monkeypatch, tmp_path):  # noqa: F811
    import server
    t = tree()
    ar, _session_, job_id = _route_roll(env, t, monkeypatch, tmp_path)
    assert job_id and not _gone(t.job)
    with server.app.test_request_context(json={'session_id': 'worker-1'}):
        assert ar.agent_stop('p1').get_json()['ok']
    assert _wait(lambda: _gone(t.job)), 'Stop left the kept job running'
    assert _wait(lambda: not agent_jobs.is_running(job_id))
    time.sleep(0.3)
    assert ar._delivery_store.completion_source_payload(
        f'job:{job_id}', 'p1', 'worker-1') is None, 'a stopped job must not start a new turn'


def test_route_closing_the_chat_after_a_roll_ends_the_kept_job(
        env, tree, monkeypatch, tmp_path):  # noqa: F811
    import server
    from mc import agent_mail_deletion
    t = tree()
    ar, _session_, job_id = _route_roll(env, t, monkeypatch, tmp_path)
    assert job_id and not _gone(t.job)
    # The new "CLI" is a stand-in with a made-up pid: nothing real may be killed for it.
    monkeypatch.setattr(ar, '_kill_pid', lambda *a, **k: None)
    monkeypatch.setattr(agent_mail_deletion, 'revoke_session', lambda *a, **k: None)
    with server.app.test_request_context(json={'session_id': 'worker-1'}):
        assert ar.agent_session_delete('p1').get_json()['ok']
    assert 'worker-1' not in env['sessions']
    assert _wait(lambda: _gone(t.job)), 'closing the chat left the kept job running'
    assert _wait(lambda: not agent_jobs.is_running(job_id))


def test_route_a_roll_whose_new_session_does_not_start_ends_the_kept_job(
        env, tree, monkeypatch, tmp_path):  # noqa: F811
    def _boom(*a, **k):
        raise RuntimeError('no CLI')
    monkeypatch.setattr(env['ar'], '_build_claude_flags', _boom)
    t = tree()
    _ar, session, job_id = _route_roll(env, t, monkeypatch, tmp_path)
    assert job_id and session['status'] == 'error'
    assert _wait(lambda: _gone(t.job)), 'a job was left running with no chat to report to'


def test_route_an_ordinary_interrupt_still_ends_the_whole_tree(
        env, tree, monkeypatch, tmp_path):  # noqa: F811
    ar = env['ar']
    t = tree()
    session = _session(t.cli, _mt_bg_jobs=[_entry(t)])
    env['sessions']['worker-1'] = session
    payload, status = ar.agent_interrupt('p1', _internal={
        'session_id': 'worker-1', 'message': 'a new message', 'midturn': False,
        'proc': t.cli, 'tokens': 0, 'build_state': lambda cwd: ''})
    assert status == 200, payload
    env['join_respawns']()
    assert env['events'] == ['kill'], 'a user interrupt must use the whole-tree kill'
    assert 'kept_job_id' not in session['_mt_bg_jobs'][0] and rk._kept == {}
