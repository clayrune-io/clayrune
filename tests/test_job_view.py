"""Background jobs on the chat, the Floor and the project tile (MC-1236)."""
from __future__ import annotations

import sys
import threading
import time

import pytest
from flask import Flask

import mc.agent_jobs as aj
from job_process_tree import kill_tree
from mc import job_view, state
from mc.blueprints import floor_routes, job_view_routes, project_routes, test_run_routes
from mc.test_run_store import TestRunStore

SID = 'job-session'
PID = 'p-job'


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(aj, '_jobs', {})
    monkeypatch.setattr(job_view, '_covered', set())
    monkeypatch.setattr(job_view, '_uncovered', set())
    monkeypatch.setitem(state.CONFIG, job_view.TEST_RUN_FLAG, False)
    yield
    for job in list(aj._jobs.values()):
        proc = job.get('proc')
        if proc is not None:
            kill_tree(proc)


@pytest.fixture
def session(monkeypatch):
    record = {'session_id': SID, 'project_id': PID, 'status': 'idle', 'task': 'ship it'}
    monkeypatch.setitem(state.agent_sessions, SID, record)
    return record


# Runs until the test writes `go` into the job's folder. A fixed run time made
# the first look at a "running" job a race on a busy computer.
UNTIL_GO = 'import os, time\nwhile not os.path.exists("go"): time.sleep(0.02)'


def _start(tmp_path, code, minutes=1.0, kill_fn=lambda p: p.kill()):
    done = threading.Event()
    # argv, not a shell string: this machine's shells must not decide the exit code.
    job = aj.start_job(
        project_id=PID, session_id=SID, command=f'python -c "{code}"',
        direct_argv=[sys.executable, '-c', code], cwd=str(tmp_path), timeout_minutes=minutes,
        log_dir=tmp_path / 'logs', kill_fn=kill_fn,
        on_complete=lambda _: done.set())
    return job, done


def _record(job_id='j1', **extra):
    return {'job_id': job_id, 'project_id': PID, 'session_id': SID, 'command': 'npm run build',
            'status': 'running', 'started_at': time.time() - 5, 'finished_at': None,
            'exit_code': None, 'timed_out': False, 'timeout_minutes': 10, 'log_path': 'x.log',
            **extra}


def _surfaces(session):
    tile = project_routes._project_live_agent(PID)
    assert tile is not None
    return floor_routes._figure(session), tile


def _assert_working(session):
    figure, tile = _surfaces(session)
    assert figure['state'] == 'working'
    assert figure['job_wait'] == 'Running a background job'
    assert figure['activity'] == ''
    assert tile['state'] == 'working' and tile['job'] == 'Running a background job'


def _assert_quiet(session):
    figure, tile = _surfaces(session)
    assert figure['state'] == 'idle' and figure['job_wait'] == ''
    assert tile['state'] == 'idle' and 'job' not in tile
    assert not job_view.view(state.agent_sessions)['jobs'] or all(
        r['state'] != 'running' for r in job_view.view(state.agent_sessions)['jobs'])


def test_running_job_with_no_turn_reads_as_a_background_job_and_clears_on_exit(tmp_path, session):
    job, done = _start(tmp_path, UNTIL_GO)
    _assert_working(session)
    [row] = job_view.view(state.agent_sessions)['jobs']
    assert row['state'] == 'running' and row['job_id'] == job['job_id']
    assert list(session['log_lines']) == [f'[background-job:{job["job_id"]}]']

    (tmp_path / 'go').touch()
    assert done.wait(15)
    _assert_quiet(session)
    [row] = job_view.view(state.agent_sessions)['jobs']
    assert (row['state'], row['outcome'], row['recent']) == ('finished', 'Finished (exit code 0)', True)


def test_failed_job_says_its_exit_code(tmp_path, session):
    _job, done = _start(tmp_path, 'raise SystemExit(3)')
    assert done.wait(15)
    [row] = job_view.view(state.agent_sessions)['jobs']
    assert (row['state'], row['outcome']) == ('failed', 'Failed (exit code 3)')
    _assert_quiet(session)


def test_timeout_is_its_own_outcome_and_clears(tmp_path, session):
    looked = threading.Event()      # the job counts as running until its kill returns

    def kill(proc):
        looked.wait(15)
        kill_tree(proc)

    _job, done = _start(tmp_path, 'import time; time.sleep(60)', minutes=0.02, kill_fn=kill)
    _assert_working(session)
    looked.set()
    assert done.wait(20)
    [row] = job_view.view(state.agent_sessions)['jobs']
    assert row['state'] == 'timeout'
    assert row['outcome'].startswith('Timed out after 0.02 min')
    _assert_quiet(session)


def test_after_a_restart_a_job_that_died_with_the_server_is_gone(session, monkeypatch):
    aj._jobs['j1'] = _record()
    _assert_working(session)
    monkeypatch.setattr(aj, '_jobs', {})        # a new server process holds no jobs
    _assert_quiet(session)
    assert job_view.view(state.agent_sessions)['jobs'] == []


def test_a_turn_in_progress_keeps_its_own_wording(session):
    aj._jobs['j1'] = _record()
    session['status'] = 'running'
    figure, tile = _surfaces(session)
    assert figure['job_wait'] == '' and 'job' not in tile and tile['state'] == 'working'


def test_ended_session_with_a_running_job_still_shows(session):
    aj._jobs['j1'] = _record()
    session['status'] = 'completed'
    _assert_working(session)
    assert job_view.recently_active(SID)


def test_job_with_a_test_flow_gets_no_job_row(session, monkeypatch, tmp_path):
    aj._jobs['tests'] = _record('tests')
    aj._jobs['build'] = _record('build')
    monkeypatch.setitem(state.CONFIG, job_view.TEST_RUN_FLAG, True)
    store = TestRunStore(tmp_path)
    monkeypatch.setattr(test_run_routes, '_storage', lambda: store)
    store.create(PID, observed_at=1, job_id='tests', runner='launcher')
    view = job_view.view(state.agent_sessions)
    assert [r['job_id'] for r in view['jobs']] == ['build']
    assert [r['job_id'] for r in view['covered']] == ['tests']


def test_job_ids_are_the_launcher_parents_only(tmp_path):
    store = TestRunStore(tmp_path)
    parent = store.create(PID, observed_at=1, job_id='a', runner='launcher')
    store.create(PID, observed_at=2, job_id='b', runner='pytest')
    store.create(PID, observed_at=3, job_id='c', runner='launcher', parent_run_id=parent['run_id'])
    assert store.runtime_covered_jobs(PID, {'a', 'b', 'c'}) == {'a'}
    assert store.runtime_covered_jobs(PID, {'b'}) == set()


def test_incognito_work_is_not_listed(session):
    session['incognito'] = True
    aj._jobs['j1'] = _record()
    assert job_view.view(state.agent_sessions)['jobs'] == []


@pytest.mark.parametrize('command, short', [
    ('npm run build', 'npm run build'),
    ('cd /d/x && npm run build', 'npm run build'),
    ('FOO=1 BAR="a b" python /a/b/c/tool.py --x', 'python tool.py --x'),
    ('"C:\\apps\\py\\python.exe" "C:\\repo\\tools\\test-run.py" --project p --port 1 -- '
     'node tools/smoke/boot-smoke.mjs', 'node boot-smoke.mjs'),
    ('', 'command'),
    ('   ', 'command'),
    ('""', 'command'),
])
def test_short_command_is_stable_and_never_empty(command, short):
    assert job_view.short_command(command) == short
    assert job_view.short_command(command) == job_view.short_command(command)


def test_short_command_is_bounded():
    text = job_view.short_command('echo ' + 'word ' * 100)
    assert 0 < len(text) <= job_view.SHORT_CHARS and text.endswith('\u2026')


def test_route_returns_the_rows(session):
    aj._jobs['j1'] = _record()
    app = Flask(__name__)
    app.register_blueprint(job_view_routes.bp)
    body = app.test_client().get('/api/background-jobs').get_json()
    assert [r['short'] for r in body['jobs']] == ['npm run build']
    assert body['covered'] == []
