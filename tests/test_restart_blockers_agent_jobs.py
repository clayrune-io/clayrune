"""Open agent jobs block a restart (backlog af6cc23f).

A session parked on a Clayrune job (`POST agent/<sid>/job`, mc/agent_jobs.py)
is idle, so `_get_active_restart_blockers` used to ignore it -- yet `_jobs` is
in-memory, so a restart orphans the subprocess and drops the completion
callback that would wake the session. Open jobs now appear as rows in
`active_sessions`, which every restart/shutdown/update caller already blocks on
and which `force` already overrides.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from flask import Flask

import mc.agent_jobs as aj
import mc.blueprints.system_routes as sr
from mc import caller_attribution as ca
from tests.test_caller_attribution import FakePsutil, _conn


RESTART = '/api/system/restart'
PEER_PORT = 51234
SERVER_PORT = 5199
JOB_PID = 9001
CURL_PID = 9002


def _job(job_id, session_id='s1', project_id='p1', status='running', command='pytest -q',
         age_s=125, pid=JOB_PID, exit_code=None):
    return {'job_id': job_id, 'session_id': session_id, 'project_id': project_id,
            'command': command, 'status': status, 'started_at': time.time() - age_s,
            'pid': pid, 'proc': SimpleNamespace(poll=lambda: exit_code)}


@pytest.fixture()
def env(monkeypatch):
    jobs = {}
    monkeypatch.setattr(aj, '_jobs', jobs)
    monkeypatch.setattr(sr, 'load_projects', lambda: [{'id': 'p1', 'name': 'Proj One'}])
    monkeypatch.setattr(sr, 'agent_sessions', {'s1': {'session_id': 's1', 'status': 'idle',
                                                      'project_id': 'p1'}})
    monkeypatch.setattr(sr, '_hivemind_sessions', {})
    monkeypatch.setattr(sr, '_is_cf_tunneled_request', lambda: False)  # injected by server wiring
    app =Flask('restart-blockers-jobs-test')
    app.register_blueprint(sr.bp)
    return {'jobs': jobs, 'client': app.test_client()}


def test_list_open_jobs_skips_finished_and_orders_oldest_first(env):
    env['jobs']['new'] = _job('new', age_s=10)
    env['jobs']['old'] = _job('old', age_s=500)
    env['jobs']['done'] = _job('done', status='completed')
    env['jobs']['late'] = _job('late', status='timeout')
    rows = aj.list_open_jobs()
    assert [r['job_id'] for r in rows] == ['old', 'new']
    assert all('proc' not in r for r in rows)


def test_open_job_is_listed_as_blocker_with_session_job_command_and_age(env):
    env['jobs']['abcdef1234567890'] = _job('abcdef1234567890', command='pytest -q tests/' + 'x' * 100)
    out = sr._get_active_restart_blockers()
    assert out['active_hiveminds'] == []
    (row,) = out['active_sessions']
    assert row['session_id'] == 's1'
    assert row['project_name'] == 'Proj One'
    assert row['job_id'] == 'abcdef1234567890'
    assert row['status'] == 'job_running'
    assert row['task_preview'].startswith('job abcdef12 running 2m: pytest -q tests/')
    assert row['task_preview'].endswith('…')


def test_finished_job_is_not_a_blocker(env):
    env['jobs']['j1'] = _job('j1', status='completed')
    env['jobs']['j2'] = _job('j2', status='timeout')
    assert sr._get_active_restart_blockers() == {'active_sessions': [], 'active_hiveminds': []}


def test_job_row_survives_the_adoption_partition_as_a_blocker(env, monkeypatch):
    # Flag ON and the session "adoptable": the job row is appended after the
    # partition, so it cannot be moved to adoptable_sessions (shim adoption does
    # not carry jobs).
    import mc.agent_shim_adopt as adopt
    monkeypatch.setattr(adopt, 'enabled_now', lambda: True)
    monkeypatch.setattr(adopt, 'is_adoptable_session', lambda *_a, **_k: True)
    monkeypatch.setattr(adopt, 'running_hivemind_workers', lambda: {})
    env['jobs']['j1'] = _job('j1')
    out = sr._get_active_restart_blockers()
    assert [r['job_id'] for r in out['active_sessions']] == ['j1']
    assert 'j1' not in [r.get('job_id') for r in out.get('adoptable_sessions', [])]


def test_status_route_200_and_empty_with_no_jobs(env):
    resp = env['client'].get('/api/system/restart/status')
    assert resp.status_code == 200
    assert resp.get_json() == {'active_sessions': [], 'active_hiveminds': []}


def test_status_route_lists_the_job(env):
    env['jobs']['j1'] = _job('j1')
    body = env['client'].get('/api/system/restart/status').get_json()
    assert [r['job_id'] for r in body['active_sessions']] == ['j1']


def test_restart_409_with_open_job_and_force_still_proceeds(env, monkeypatch):
    fired = []
    monkeypatch.setattr(sr, '_perform_server_restart_async', lambda entry: fired.append(entry))
    monkeypatch.setattr(sr.state, '_LAST_RESTART_TIME', 0)
    env['jobs']['j1'] = _job('j1')

    resp = env['client'].post('/api/system/restart', json={'confirmed': True})
    assert resp.status_code == 409
    assert resp.get_json()['active_sessions'][0]['job_id'] == 'j1'
    assert fired == []

    resp = env['client'].post('/api/system/restart', json={'confirmed': True, 'force': True})
    assert resp.status_code == 202
    assert len(fired) == 1 and fired[0]['forced'] is True


def test_restart_proceeds_without_force_when_no_jobs(env, monkeypatch):
    fired = []
    monkeypatch.setattr(sr, '_perform_server_restart_async', lambda entry: fired.append(entry))
    monkeypatch.setattr(sr.state, '_LAST_RESTART_TIME', 0)
    resp = env['client'].post('/api/system/restart', json={'confirmed': True})
    assert resp.status_code == 202
    assert len(fired) == 1


@pytest.fixture
def job_restart(env, monkeypatch):
    fired = []
    monkeypatch.setattr(sr, '_perform_server_restart_async', fired.append)
    monkeypatch.setattr(sr.state, '_LAST_RESTART_TIME', 0)
    psutil = FakePsutil(conns=[_conn(PEER_PORT, SERVER_PORT, CURL_PID)],
                       parents={CURL_PID: [JOB_PID]})
    monkeypatch.setattr(ca, '_load_psutil', lambda: psutil)

    def post(**body):
        return env['client'].post(
            RESTART, json={'confirmed': True, **body},
            environ_overrides={'REMOTE_ADDR': '127.0.0.1', 'REMOTE_PORT': str(PEER_PORT),
                               'SERVER_PORT': str(SERVER_PORT)})

    return post, fired


def test_restart_ignores_only_the_calling_job(env, job_restart):
    post, fired = job_restart
    # Another job with the same command and parent session still blocks.
    env['jobs']['caller'] = _job('caller')
    env['jobs']['other'] = _job('other', pid=9003)

    status = env['client'].get(RESTART + '/status').get_json()
    assert {row['job_id'] for row in status['active_sessions']} == {'caller', 'other'}
    resp = post(job_id='other')
    assert resp.status_code == 409
    assert [row['job_id'] for row in resp.get_json()['active_sessions']] == ['other']
    assert not fired

    del env['jobs']['other']
    assert post().status_code == 202
    assert len(fired) == 1 and fired[0]['forced'] is False


def test_restart_still_blocks_on_the_calling_jobs_active_session(env, job_restart):
    post, fired = job_restart
    env['jobs']['caller'] = _job('caller')
    sr.agent_sessions['s1']['status'] = 'running'

    resp = post()
    assert resp.status_code == 409
    (blocker,) = resp.get_json()['active_sessions']
    assert (blocker['session_id'], blocker['status']) == ('s1', 'running')
    assert not fired


@pytest.mark.parametrize('attributed', [True, False])
def test_restart_keeps_job_when_caller_cannot_be_verified(env, job_restart, monkeypatch,
                                                         attributed):
    post, fired = job_restart
    env['jobs']['caller'] = _job('caller', exit_code=0 if attributed else None)
    if not attributed:
        monkeypatch.setattr(ca, '_load_psutil', lambda: None)

    resp = post(job_id='caller')
    assert resp.status_code == 409
    assert [row['job_id'] for row in resp.get_json()['active_sessions']] == ['caller']
    assert not fired


@pytest.mark.usefixtures('env')
def test_job_scan_failure_degrades_to_the_old_payload(monkeypatch):
    def boom():
        raise RuntimeError('nope')
    monkeypatch.setattr(aj, 'list_open_jobs', boom)
    assert sr._get_active_restart_blockers() == {'active_sessions': [], 'active_hiveminds': []}
