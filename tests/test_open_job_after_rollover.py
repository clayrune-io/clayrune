"""A fresh chat after a rollover knows the jobs it left running.

2026-12-21, session eae7898aae84: the suite was started through the job route,
the chat rolled a minute later, the note did not name the job, GET .../job
answered 405, and the same suite was started a second time.
"""
from __future__ import annotations

import time

import pytest

from mc import agent_jobs, midturn_rollover
from mc.agent_runtime import strip_injected_preamble
from mc.blueprints import agent_routes as ar
from test_background_job_endpoint import _py, _wait_for, client  # noqa: F401

URL = '/api/project/p1/agent/s1/job'
SLEEP = _py('import time; time.sleep(60)')


@pytest.fixture(autouse=True)
def jobs(monkeypatch):
    monkeypatch.setattr(agent_jobs, '_jobs', {})
    yield agent_jobs._jobs
    for job in agent_jobs._jobs.values():
        if job.get('proc') is not None:
            ar._kill_pid(job['pid'], tree=True)
            job['proc'].wait(timeout=10)


def _record(job_id, **over):
    job = {'job_id': job_id, 'project_id': 'p1', 'session_id': 's1', 'command': 'pytest -q',
           'cwd': 'C:/work', 'pid': 1, 'proc': None, 'status': 'running', 'reports_to_chat': True,
           'started_at': time.time() - 754, 'finished_at': None, 'exit_code': None,
           'log_path': f'C:/logs/{job_id}.log', **over}
    agent_jobs._jobs[job_id] = job
    return job


def _note(**session):
    return midturn_rollover.build_state_block(
        {'project_id': 'p1', 'session_id': 's1', 'task': 't', **session}, '.')


def _jobs_part(block):
    return block.split('--- Background jobs ---\n', 1)[1]


def test_the_note_names_a_running_job_and_says_not_to_start_it_again():
    _record('a' * 32)
    part = _jobs_part(_note())
    line = next(ln for ln in part.splitlines() if 'a' * 32 in ln)
    assert 'RUNNING for 12 min' in line and 'pytest -q' in line and 'C:/work' in line
    assert 'do NOT start it again' in line and 'reports into this chat by itself' in line
    assert '/api/project/p1/agent/s1/job/<job id>' in part


def test_the_note_leaves_out_other_sessions_and_finished_jobs():
    _record('mine')
    _record('other-session', session_id='s2')
    _record('other-project', project_id='p2')
    _record('ended', status='completed', finished_at=time.time(), exit_code=0)
    _record('killed', status='timeout', finished_at=time.time(), timed_out=True)
    part = _jobs_part(_note())
    assert 'mine' in part
    for gone in ('other-session', 'other-project', 'ended', 'killed'):
        assert gone not in part


def test_no_running_job_leaves_the_note_as_it_was():
    _record('ended', status='completed', finished_at=time.time(), exit_code=0)
    assert _jobs_part(_note()).startswith('(none)\n')


def test_the_note_keeps_the_cli_jobs_and_names_the_list_route():
    _record('mine')
    part = _jobs_part(_note(_mt_bg_jobs=[{'tool': 'Bash', 'input': 'npm run build'}]))
    assert part.index('mine') < part.index('npm run build') < part.index('Job route')
    assert 'GET the same address lists the jobs of this chat' in part


def test_a_long_command_is_cut_and_stays_on_one_line():
    _record('mine', command='echo one\n=== not a heading ===\n' + 'x' * 5000)
    part = _jobs_part(_note())
    line = next(ln for ln in part.splitlines() if 'mine' in ln)
    assert line.endswith('[... cut]') and len(line) < 700


def test_a_job_that_reports_elsewhere_is_not_promised_to_report_here():
    _record('harness', reports_to_chat=False)
    part = _jobs_part(_note())
    assert 'does not report here' in part and 'by itself' not in part


def _handoff(monkeypatch, quoted=''):
    monkeypatch.setattr(ar, '_build_handoff_context', lambda *a, **k: ('PRIOR TURNS', {}))
    monkeypatch.setattr(ar._mail_rollover, 'expect', lambda *a, **k: None)
    return ar._auto_fresh_handoff('.', 'codex', 'old', 'p1', 's1', reason='tokens',
                                  detail=200000, quoted=quoted)[0]


def test_the_handoff_between_two_turns_names_it_too(monkeypatch):
    _record('mine')
    _record('other', session_id='s2')
    text = _handoff(monkeypatch)
    assert '=== Still running: 1 background job(s)' in text
    assert 'job mine: RUNNING for 12 min; do NOT start it again' in text
    assert 'job other' not in text


def test_a_mid_task_roll_names_it_once(monkeypatch):
    _record('mine')
    note = _note()
    assert (_handoff(monkeypatch, quoted=note) + note).count('job mine') == 1


def test_the_section_is_not_shown_as_the_users_words(monkeypatch):
    _record('mine')
    section = _handoff(monkeypatch).split('PRIOR TURNS\n\n', 1)[1]
    assert strip_injected_preamble(f'{section}\n\nplease go on') == 'please go on'


def test_the_list_route_answers_with_this_sessions_jobs(client):  # noqa: F811
    _record('old', status='completed', started_at=100.0, finished_at=160.0, exit_code=1)
    _record('mine', command='y' * 5000)
    _record('other', session_id='s2')
    body = client.get(URL).get_json()
    assert [(j['job_id'], j['status']) for j in body['jobs']] == [
        ('mine', 'running'), ('old', 'completed')]
    assert (body['running'], body['total']) == (1, 2)
    assert body['jobs'][1]['elapsed_seconds'] == 60 and body['jobs'][1]['exit_code'] == 1
    assert len(body['jobs'][0]['command']) < 400


def test_the_list_route_without_jobs_and_for_an_unknown_session(client):  # noqa: F811
    assert client.get(URL).get_json() == {'jobs': [], 'running': 0, 'total': 0}
    assert client.get('/api/project/p1/agent/nope/job').status_code == 404
    assert client.get('/api/project/p2/agent/s1/job').status_code == 404


def test_the_same_command_twice_answers_with_the_running_job(client):  # noqa: F811
    first = client.post(URL, json={'command': SLEEP}).get_json()
    again = client.post(URL, json={'command': SLEEP}).get_json()
    assert again['job_id'] == first['job_id'] and again['already_running'] is True
    assert again['pid'] == first['pid']
    assert len(agent_jobs._jobs) == 1


def test_a_second_one_starts_when_asked_for_or_when_it_differs(client, tmp_path):  # noqa: F811
    ids = [client.post(URL, json=body).get_json()['job_id'] for body in (
        {'command': SLEEP}, {'command': SLEEP, 'allow_duplicate': True},
        {'command': SLEEP, 'cwd': str(tmp_path)}, {'command': SLEEP + ' #x'},
        {'command': SLEEP, 'timeout_minutes': 5})]
    assert len(set(ids)) == 5


def test_a_finished_job_does_not_hold_back_the_next_one(client):  # noqa: F811
    first = client.post(URL, json={'command': _py('print(1)')}).get_json()['job_id']
    assert _wait_for(lambda: not agent_jobs.is_running(first))
    second = client.post(URL, json={'command': _py('print(1)')}).get_json()
    assert second['job_id'] != first and 'already_running' not in second
    assert _wait_for(lambda: not agent_jobs.is_running(second['job_id']))
