"""PID-reuse guard on the Process Manager's externally registered processes
(mc/blueprints/system_routes.py: /api/processes/register, list, kill).

An external registration is known only by PID. Windows recycles PIDs fast, so
once the registered process exits, `taskkill /T /PID <pid>` ends whatever now
owns the number (the 2026-08-29 PROCESS HYGIENE incident class: a browser and
the Clayrune server). Registration now records the process identity (image +
creation time, the mc/process_ledger.py check) and list/kill require the live
process to still match.

Every reuse test replaces the kill primitive with a recorder and stubs
`process_ledger._proc_identity`; nothing real is killed. The one real-process
test spawns and kills a child this test owns.
"""
from __future__ import annotations

import importlib
import subprocess
import sys

import pytest

ORIG = ('python.exe', 1_700_000_000.0)       # image + creation epoch at registration
STRANGER = ('chrome.exe', 1_700_050_000.0)   # who owns the PID after reuse
PID = 424242


@pytest.fixture
def env(tmp_data_dir, monkeypatch):
    import server
    importlib.reload(server)
    from mc.blueprints import system_routes as sr
    from mc import process_ledger, state

    before = dict(state.tracked_processes)
    state.tracked_processes.clear()
    kills = []
    monkeypatch.setattr(sr, '_kill_pid', lambda pid, tree=False: kills.append((pid, tree)) or True)
    monkeypatch.setattr(sr, 'load_project', lambda pid: None)
    live = {'identity': ORIG, 'alive': True}
    monkeypatch.setattr(process_ledger, '_proc_identity', lambda pid: live['identity'])
    monkeypatch.setattr(sr, '_pid_is_alive', lambda pid: live['alive'])
    client = server.app.test_client()
    yield client, state, kills, live
    state.tracked_processes.clear()
    state.tracked_processes.update(before)


def _register(client, pid=PID):
    r = client.post('/api/processes/register', json={'pid': pid, 'name': 'dev server', 'project_id': 'p'})
    assert r.status_code == 200
    return r


def _list_entry(client, pid=PID):
    return next(p for p in client.get('/api/processes').get_json() if p['pid'] == pid)


def test_register_records_identity(env):
    client, state, _kills, _live = env
    _register(client)
    e = state.tracked_processes[PID]
    assert (e['identity_image'], e['identity_create_time']) == ORIG


def test_registered_identity_is_not_ledgered_for_startup_reap(env):
    """os_image/create_time feed the PID ledger the startup reaper kills from;
    an agent-registered external process must not gain them."""
    client, state, _kills, _live = env
    _register(client)
    e = state.tracked_processes[PID]
    assert e.get('os_image') is None and e.get('create_time') is None


def test_kill_matching_identity_still_kills(env):
    client, state, kills, _live = env
    _register(client)
    r = client.post(f'/api/processes/{PID}/kill')
    assert r.status_code == 200
    assert r.get_json() == {'ok': True}
    assert kills == [(PID, True)]
    assert PID not in state.tracked_processes


def test_kill_after_pid_reuse_does_not_kill(env):
    """Fails on 904ed207: the old route called _kill_pid(pid, tree=True) on
    whatever held the PID."""
    client, state, kills, live = env
    _register(client)
    live['identity'] = STRANGER                  # registered process exited; PID reused
    r = client.post(f'/api/processes/{PID}/kill')
    assert kills == []
    assert r.status_code == 200
    body = r.get_json()
    assert body['ok'] is True and body['already_dead'] is True
    assert body['killed'] is False and body['pid_reused'] is True
    assert PID not in state.tracked_processes


def test_kill_after_same_image_new_instance_does_not_kill(env):
    """Same image name, different creation time: still a stranger."""
    client, _state, kills, live = env
    _register(client)
    live['identity'] = (ORIG[0], ORIG[1] + 3600)
    client.post(f'/api/processes/{PID}/kill')
    assert kills == []


def test_kill_after_registered_process_exited_and_pid_free(env):
    client, state, kills, live = env
    _register(client)
    live['identity'] = (None, None)
    live['alive'] = False
    r = client.post(f'/api/processes/{PID}/kill')
    assert kills == []
    body = r.get_json()
    assert body['already_dead'] is True and body['pid_reused'] is False
    assert PID not in state.tracked_processes


def test_list_alive_false_on_identity_mismatch(env):
    client, _state, _kills, live = env
    _register(client)
    assert _list_entry(client)['alive'] is True
    live['identity'] = STRANGER
    assert _list_entry(client)['alive'] is False


def test_dead_at_register_refuses_kill(env):
    client, state, kills, live = env
    live['identity'] = (None, None)
    live['alive'] = False
    _register(client)
    e = state.tracked_processes[PID]
    assert e['identity_image'] is None
    assert _list_entry(client)['alive'] is False
    # The number is later handed to an unrelated live process.
    live['identity'] = STRANGER
    live['alive'] = True
    r = client.post(f'/api/processes/{PID}/kill')
    assert kills == []
    assert r.status_code == 409
    assert r.get_json()['killed'] is False
    assert PID in state.tracked_processes        # unverifiable but running: entry kept


def test_dead_at_register_and_still_dead_is_dropped(env):
    client, state, kills, live = env
    live['identity'] = (None, None)
    live['alive'] = False
    _register(client)
    r = client.post(f'/api/processes/{PID}/kill')
    assert kills == []
    assert r.get_json()['already_dead'] is True
    assert PID not in state.tracked_processes


def test_popen_entry_kill_path_unchanged(env):
    """Entries with a live handle are pinned to their PID; identity is not consulted."""
    client, state, kills, live = env

    class _Proc:
        pid = PID
        killed = False
        def poll(self): return None
        def kill(self): self.killed = True

    proc = _Proc()
    state.tracked_processes[PID] = {
        'pid': PID, 'name': 'Agent', 'type': 'agent', 'session_id': '', 'project_id': 'p',
        'project_name': 'p', 'command_preview': '', 'started_at': 'x', 'proc': proc}
    live['identity'] = STRANGER                  # irrelevant for a handle-backed entry
    r = client.post(f'/api/processes/{PID}/kill')
    assert r.get_json() == {'ok': True}
    assert kills == [(PID, True)] and proc.killed


def test_real_child_register_list_kill(tmp_data_dir):
    """No mocks on identity or kill: a child this test owns, registered and
    killed through the route."""
    import server
    importlib.reload(server)
    from mc import state
    before = dict(state.tracked_processes)
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
    try:
        client = server.app.test_client()
        assert client.post('/api/processes/register',
                           json={'pid': child.pid, 'name': 'real child'}).status_code == 200
        assert state.tracked_processes[child.pid]['identity_image']
        row = next(p for p in client.get('/api/processes').get_json() if p['pid'] == child.pid)
        assert row['alive'] is True
        r = client.post(f'/api/processes/{child.pid}/kill')
        assert r.get_json() == {'ok': True}
        child.wait(timeout=15)
        assert child.poll() is not None
    finally:
        if child.poll() is None:
            child.kill()
        state.tracked_processes.clear()
        state.tracked_processes.update(before)
