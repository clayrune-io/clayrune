"""MC-1174: the stall guard is wired into the real turn boundary.

`agent_routes._complete_agent_turn` is where a Mode B turn ends. These tests run
it for real (the surrounding completion bookkeeping stubbed) and check that a
session with pending plan units and nothing in flight gets the "[Plan check]"
follow-up through the real `deliver_via_followup` path, and that a session with
no plan record gets nothing.
"""
import sys
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import server
    from flask import jsonify, request
    from mc import plan_record, state
    from mc.blueprints import agent_routes as ar

    monkeypatch.setattr(plan_record, 'plan_dir', lambda: tmp_path / 'plan_records')
    monkeypatch.setitem(state.CONFIG, plan_record.CONFIG_KEY, True)
    monkeypatch.setattr(ar._limit_resume, 'finalizing', lambda s: True)
    monkeypatch.setattr(ar, '_hold_notify_for_background', lambda s: True)
    monkeypatch.setattr(ar._agent_shim_completion, 'ack', lambda *a, **k: None)
    monkeypatch.setattr(ar, '_spawner_notify_owed', lambda s: False)
    monkeypatch.setattr(ar, '_open_agent_job_count', lambda s: 0)
    monkeypatch.setattr(ar._bg_tasks, 'held_tasks', lambda s: [])

    delivered = []

    def fake_followup(project_id):
        body = request.get_json()
        delivered.append((project_id, body['session_id'], body['message']))
        return jsonify({'ok': True, 'session_id': body['session_id']})

    monkeypatch.setattr(ar, 'agent_followup', fake_followup)
    monkeypatch.setattr(ar, '_delegation_app', server.app)
    sessions = {}
    monkeypatch.setattr(ar, 'agent_sessions', sessions)
    return type('Env', (), {'ar': ar, 'plan_record': plan_record, 'delivered': delivered,
                            'sessions': sessions})


def _session(sid='S1'):
    return {'session_id': sid, 'project_id': 'p1', 'status': 'idle', 'log_lines': []}


def _wait(delivered, n, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end and len(delivered) < n:
        time.sleep(0.02)


def test_turn_end_delivers_a_plan_check_for_pending_units(env):
    s = _session()
    env.sessions['S1'] = s
    env.plan_record.write('S1', 'p1', [{'id': 'u1', 'title': 't', 'state': 'pending'}])
    env.ar._complete_agent_turn(s)
    _wait(env.delivered, 1)
    assert len(env.delivered) == 1
    pid, sid, msg = env.delivered[0]
    assert (pid, sid) == ('p1', 'S1')
    assert msg.startswith('[Plan check] 1 unit(s) still pending and nothing is in flight: u1.')


def test_turn_end_without_a_plan_record_delivers_nothing(env):
    s = _session()
    env.sessions['S1'] = s
    env.ar._complete_agent_turn(s)
    time.sleep(0.3)
    assert env.delivered == []


def test_turn_end_with_an_open_agent_job_delivers_nothing(env, monkeypatch):
    s = _session()
    env.sessions['S1'] = s
    env.plan_record.write('S1', 'p1', [{'id': 'u1', 'title': 't', 'state': 'pending'}])
    monkeypatch.setattr(env.ar, '_open_agent_job_count', lambda sess: 1)
    env.ar._complete_agent_turn(s)
    time.sleep(0.3)
    assert env.delivered == []
