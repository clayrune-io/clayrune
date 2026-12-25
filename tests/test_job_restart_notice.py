"""A server restart that cuts off a background job must tell the chat that waits for it.

The promise of a follow-up turn lives in the memory of the server that started the
job. mc/job_restart_notice.py keeps a small record beside the job's log while it runs;
a record found at boot becomes one message through the delivery outbox.
"""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from mc import agent_jobs, job_restart_notice, off_record, process_ledger
from mc.blueprints import agent_routes as ar
from mc.delegation_delivery import DeliveryStore

SLEEP = [sys.executable, '-c', 'import time; time.sleep(120)']


def _wait_for(predicate, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline and not predicate():
        time.sleep(0.05)
    return predicate()


@pytest.fixture()
def env(monkeypatch, tmp_path):
    import server  # noqa: F401  (wires the modules; before the patches, it would undo them)
    store = DeliveryStore(tmp_path / 'delivery.db')
    logs = tmp_path / 'agent_jobs'
    logs.mkdir()
    monkeypatch.setattr(ar, '_delivery_store', store)
    monkeypatch.setattr(ar, '_job_log_dir', lambda: logs)
    monkeypatch.setattr(ar, '_unregister_process', lambda pid: None)
    monkeypatch.setattr(off_record, 'snapshot', lambda: frozenset({'secret-chat'}))
    monkeypatch.setattr(process_ledger, 'last_reap',
                        {'ended': set(), 'left': set(), 'owner_alive': False})
    started = []

    def start(argv=None, session='s1', reports=True, project='p1', command='sleep 120', popen=None):
        job = agent_jobs.start_job(
            project_id=project, session_id=session, command=command, cwd=str(tmp_path),
            timeout_minutes=5, log_dir=logs, reports_to_chat=reports,
            popen=popen or (lambda _argv, **kw: subprocess.Popen(argv or SLEEP, **kw)),
            on_complete=lambda result: ar._job_on_complete(result) if old_server['yes'] else None)
        started.append(job)
        return job

    old_server = {'yes': True}

    def restart(ended=(), reap=None):
        """The old server's memory and its watcher are gone; the reaper ended `ended`
        (or `reap` runs the real one)."""
        old_server['yes'] = False
        with agent_jobs._lock:
            for job in started:
                agent_jobs._jobs.pop(job['job_id'], None)
        if reap is not None:
            reap()
        else:
            process_ledger.last_reap['ended'] = {job['pid'] for job in ended}
        return job_restart_notice.deliver()

    yield start, restart, store, logs
    old_server['yes'] = False
    for job in started:
        if job['proc'].poll() is None:
            job['proc'].kill()
        job['proc'].wait(10)
        with agent_jobs._lock:
            agent_jobs._jobs.pop(job['job_id'], None)


def _outbox(store):
    with store._db() as db:
        return [dict(r) for r in db.execute(
            'SELECT event_id,project_id,parent_session_id,payload FROM outbox')]


def _message(row):
    return json.loads(row['payload'])['payload']['message']


def _records(logs):
    return list(logs.glob('*.running.json'))


def test_a_cut_off_job_is_told_once_to_its_chat(env):
    start, restart, store, logs = env
    job = start()
    assert restart(ended=[job]) == 1
    (row,) = _outbox(store)
    assert (row['event_id'], row['project_id'], row['parent_session_id']) == (
        f"job:{job['job_id']}", 'p1', 's1')
    text = _message(row)
    assert 'server restarted' in text and 'cut off' in text and 'less than a minute' in text
    assert 'Command: sleep 120' in text and job['log_path'] in text
    assert 'NOT started again' in text
    assert _records(logs) == []


def test_a_second_start_of_the_server_sends_nothing_again(env):
    start, restart, store, logs = env
    job = start()
    record = _records(logs)[0]
    saved = record.read_text(encoding='utf-8')
    restart(ended=[job])
    assert restart() == 0
    # Also when the server died between the message and the removal of the record.
    record.write_text(saved, encoding='utf-8')
    assert restart() == 0
    assert len(_outbox(store)) == 1 and _records(logs) == []


def test_a_job_that_finished_before_the_restart_is_not_told_again(env):
    start, restart, store, logs = env
    job = start(argv=[sys.executable, '-c', 'print(1)'], command='print 1')
    assert _wait_for(lambda: _outbox(store) and not _records(logs))
    assert restart(ended=[job]) == 0
    (row,) = _outbox(store)
    assert _message(row).startswith('[background job finished]')


def test_a_delivered_end_wins_over_a_record_that_was_left(env):
    start, restart, store, logs = env
    job = start()
    ar._job_on_complete({**job, 'timed_out': False, 'exit_code': 0, 'duration_s': 1.0, 'tail': ''})
    job_restart_notice.remember(job)
    assert restart(ended=[job]) == 0
    assert len(_outbox(store)) == 1 and _records(logs) == []


@pytest.mark.parametrize('kw', [
    {'reports': False}, {'session': 'secret-chat'}, {'project': '_incognito'}])
def test_no_message_and_nothing_on_disk(env, kw):
    start, restart, store, logs = env
    job = start(command='echo hunter2', **kw)
    assert not any('hunter2' in p.read_text(encoding='utf-8') for p in logs.iterdir())
    assert restart(ended=[job]) == 0
    assert _outbox(store) == []


UNKNOWN_END = 'How it ended is not known'
PERHAPS = 'may still be running'


def test_a_job_that_was_gone_before_the_reaper_has_an_unknown_end(env):
    start, restart, store, _ = env
    job = start()

    def gone():
        job['proc'].kill()
        job['proc'].wait(10)
    assert restart(reap=gone) == 1
    text = _message(_outbox(store)[0])
    assert UNKNOWN_END in text and PERHAPS not in text and 'this job was cut off' not in text


def test_a_live_job_the_reaper_did_not_note_is_said_to_run_perhaps(env):
    start, restart, store, _ = env
    job = start()
    assert restart() == 1
    assert job['proc'].poll() is None
    text = _message(_outbox(store)[0])
    assert PERHAPS in text and UNKNOWN_END not in text and 'no longer running' not in text
    assert f"First check whether pid {job['pid']} still runs" in text


def test_a_stranger_under_the_same_pid_is_not_the_job(env, monkeypatch):
    start, restart, store, _ = env
    job = start()
    monkeypatch.setattr(process_ledger, '_proc_identity',
                        lambda pid: ('python.exe', job['started_at'] + 3600))
    assert restart() == 1
    text = _message(_outbox(store)[0])
    assert UNKNOWN_END in text and PERHAPS not in text


def test_a_live_process_whose_start_cannot_be_read_may_be_the_job(env, monkeypatch):
    start, restart, store, _ = env
    start()
    monkeypatch.setattr(process_ledger, '_proc_identity', lambda pid: (None, None))
    assert restart() == 1
    assert PERHAPS in _message(_outbox(store)[0])


class _Kept:
    """A job kept through a context rollover, as mc/rollover_kept_jobs.KeptProcess
    hands it to the job runner: a process made `age` seconds before the job row."""

    def __init__(self, age):
        self._proc = subprocess.Popen(SLEEP)
        self.pid = self._proc.pid
        self.process_started = time.time() - age
        self.stdin = self.stdout = self.stderr = None

    def __getattr__(self, name):
        return getattr(self._proc, name)


def _start_kept(env, monkeypatch, age=600.0):
    kept = _Kept(age)
    job = env[0](popen=lambda _argv, **kw: kept)
    assert job['proc'] is kept
    # What the process table says about a process made `age` seconds ago.
    monkeypatch.setattr(process_ledger, '_proc_identity',
                        lambda pid: ('python.exe', kept.process_started))
    return job


def test_a_plain_jobs_record_and_notice_are_unchanged(env):
    start, restart, store, logs = env
    job = start()
    row = json.loads(_records(logs)[0].read_text(encoding='utf-8'))
    assert 'kept' not in row and 'proc_started' not in row
    assert restart(ended=[job]) == 1
    text = _message(_outbox(store)[0])
    assert text.endswith('This is the job you started with POST .../agent/<session_id>/job.')


def test_a_kept_jobs_record_says_so_and_holds_when_its_process_was_made(env, monkeypatch):
    logs = env[3]
    job = _start_kept(env, monkeypatch)
    row = json.loads(_records(logs)[0].read_text(encoding='utf-8'))
    assert row['kept'] is True and row['proc_started'] == job['proc'].process_started
    assert row['started_at'] - row['proc_started'] > job_restart_notice.SAME_START_SECONDS


def test_a_kept_job_is_not_told_it_was_started_with_the_job_route(env, monkeypatch):
    _, restart, store, _ = env
    job = _start_kept(env, monkeypatch)
    assert restart(ended=[job]) == 1
    text = _message(_outbox(store)[0])
    assert 'POST' not in text and '/job' not in text.split('Log so far:')[1]
    assert 'background command you started yourself in this chat' in text
    assert 'kept it running when the chat\'s context rolled over' in text
    assert 'cut off, about 10 min after it started' in text, 'age is counted from the process, not the keep'


def test_a_live_kept_job_is_not_reported_as_gone(env, monkeypatch):
    """Its process was made long before the job row, so comparing the process
    create time with `started_at` called a live job a stranger under its pid."""
    _, restart, store, _ = env
    job = _start_kept(env, monkeypatch)
    assert restart() == 1
    assert job['proc'].poll() is None
    text = _message(_outbox(store)[0])
    assert PERHAPS in text and UNKNOWN_END not in text and 'no longer running' not in text


def test_a_stranger_under_a_kept_jobs_pid_is_still_not_the_job(env, monkeypatch):
    _, restart, store, _ = env
    job = _start_kept(env, monkeypatch)
    monkeypatch.setattr(process_ledger, '_proc_identity',
                        lambda pid: ('python.exe', job['started_at']))   # made at the keep, not before
    assert restart() == 1
    text = _message(_outbox(store)[0])
    assert UNKNOWN_END in text and PERHAPS not in text


def test_a_job_that_could_not_be_ended_is_said_to_run_perhaps(env):
    start, restart, store, _ = env
    job = start()
    process_ledger.last_reap['left'] = {job['pid']}
    assert restart() == 1
    text = _message(_outbox(store)[0])
    assert PERHAPS in text and 'First check whether pid' in text


def test_beside_a_live_server_nothing_is_said_and_the_record_stays(env):
    start, restart, store, logs = env
    start()
    process_ledger.last_reap['owner_alive'] = True
    assert restart() == 0
    assert _outbox(store) == [] and len(_records(logs)) == 1


def test_a_job_of_this_server_is_left_alone(env):
    start, _, store, logs = env
    start()
    assert job_restart_notice.deliver() == 0
    assert _outbox(store) == [] and len(_records(logs)) == 1


def test_a_broken_record_is_dropped_and_the_next_one_still_told(env):
    start, restart, store, logs = env
    (logs / '0000.running.json').write_text('{"job_id": ', encoding='utf-8')
    (logs / '0001.running.json').write_text('[]', encoding='utf-8')
    job = start()
    assert restart(ended=[job]) == 1
    assert len(_outbox(store)) == 1 and _records(logs) == []


def test_a_refusing_store_keeps_the_record_for_the_next_boot(env, monkeypatch):
    start, restart, store, logs = env
    job = start()
    with monkeypatch.context() as m:
        def boom(*a, **k):
            raise RuntimeError('store down')
        m.setattr(store, 'committed_payload', boom)
        assert restart(ended=[job]) == 0
    assert len(_records(logs)) == 1
    assert restart(ended=[job]) == 1


def test_the_command_in_the_record_is_bounded(env):
    start, _, _, logs = env
    start(command='x' * 50_000)
    assert _records(logs)[0].stat().st_size < job_restart_notice.COMMAND_CHARS + 1000


def test_the_job_starts_when_its_record_cannot_be_written(env, monkeypatch):
    start, _, _, logs = env

    def full(*a, **k):
        raise OSError('disk full')
    monkeypatch.setattr(job_restart_notice, '_atomic_write_text', full)
    assert start()['proc'].poll() is None
    assert _records(logs) == []


def _ledger_of_a_dead_server(monkeypatch, tmp_path, job):
    dead = subprocess.Popen([sys.executable, '-c', ''])
    dead.wait(20)
    image, created = process_ledger._proc_identity(job['pid'])
    ledger = Path(tmp_path / 'mc_child_pids.json')
    ledger.write_text(json.dumps({'mc_pid': dead.pid, 'children': [
        {'pid': job['pid'], 'type': 'agent_job', 'os_image': image, 'create_time': created}]}))
    monkeypatch.setattr(process_ledger, '_PID_LEDGER_PATH', ledger)


def test_the_real_reaper_ends_the_job_and_the_notice_says_cut_off(env, monkeypatch, tmp_path):
    """No stand-in for the reaper: a live process, in the ledger of a server that is gone."""
    start, restart, store, _ = env
    job = start()
    _ledger_of_a_dead_server(monkeypatch, tmp_path, job)
    assert restart(reap=process_ledger._reap_prior_instance_strays) == 1
    assert job['proc'].wait(20) is not None
    assert process_ledger.last_reap['ended'] == {job['pid']}
    assert 'this job was cut off' in _message(_outbox(store)[0])


@pytest.mark.parametrize('dies', [True, False])
def test_a_kill_that_reports_an_error_is_judged_by_the_process(env, monkeypatch, tmp_path, dies):
    """taskkill /T fails when a child of the tree ended a moment earlier, job dead or not."""
    start, restart, store, _ = env
    job = start()
    _ledger_of_a_dead_server(monkeypatch, tmp_path, job)

    def kill(pid, tree=False):
        if dies:
            job['proc'].kill()
        return False
    monkeypatch.setattr(process_ledger, '_kill_pid', kill)
    assert restart(reap=process_ledger._reap_prior_instance_strays) == 1
    reap, text = process_ledger.last_reap, _message(_outbox(store)[0])
    assert (reap['ended'], reap['left']) == (({job['pid']}, set()) if dies else (set(), {job['pid']}))
    assert ('this job was cut off' in text) is dies and (PERHAPS in text) is not dies


def test_boot_tells_after_the_reaper_and_the_delivery_store():
    import server
    src = inspect.getsource(server.boot)
    assert (src.index('_reap_prior_instance_strays') < src.index("'delegation delivery'")
            < src.index("'job restart notices'"))


def test_the_notice_is_not_taken_for_the_persons_own_words():
    from mc import agent_mail_conversation_line, project_ledger_context
    assert job_restart_notice.PREFIX in agent_mail_conversation_line._MACHINE_PREFIXES
    assert project_ledger_context._task(
        {'task': f'{job_restart_notice.PREFIX} job abc'}) == 'Background job follow-up'
