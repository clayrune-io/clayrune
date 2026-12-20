"""A Mode B process that dies on arrival must not be recorded 'completed'.

Real CLI (claude 2.1.289), `claude -p -r <unknown uuid> --input-format
stream-json --output-format stream-json --verbose` with one user message on
stdin: stderr "No conversation found with session ID: ...", then exactly ONE
event, {type: result, subtype: error_during_execution, is_error: true,
num_turns: 0, total_cost_usd: 0}, then exit 1. Captured to
tests/fixtures/modeb_failed_resume_result.jsonl.

`_read_agent_stream_b` used to set 'idle' on every `result`, so the exit path
read rc=1 as post-turn teardown (claude-fable-5 exits 1 after a SUCCESSFUL
turn, 2026-06-10) and recorded 'completed'. `_auto_recover_failed_resume`
(gate: status == 'error') never ran, and the spawner was told the child
finished. Mode A already recovered.
"""
from __future__ import annotations

import importlib
import io
import json
import time
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / 'fixtures' / 'modeb_failed_resume_result.jsonl'
# What the CLI writes to stderr; Clayrune merges stderr into the stream
# (Popen stderr=STDOUT), so the reader sees it as a non-JSON line first.
STDERR_LINE = 'No conversation found with session ID: 00000000-0000-4000-8000-179119504642'


def _result(n, is_error=False, sid='sess-modeb'):
    return json.dumps({'type': 'result',
                       'subtype': 'error_during_execution' if is_error else 'success',
                       'is_error': is_error, 'session_id': sid, 'num_turns': n,
                       'usage': {'input_tokens': 10, 'output_tokens': 5}})


def _assistant(text, sid='sess-modeb'):
    return json.dumps({'type': 'assistant', 'session_id': sid,
                       'message': {'content': [{'type': 'text', 'text': text}]}})


class _FakeProc:
    def __init__(self, lines, rc=0):
        self.stdout = io.StringIO('\n'.join(lines) + '\n' if lines else '')
        self.pid = -1
        self._rc = rc

    def wait(self):
        return self._rc

    def poll(self):
        return self._rc

    def kill(self):
        pass


@pytest.fixture
def env(tmp_data_dir, monkeypatch):
    server = importlib.import_module('server')
    importlib.reload(server)
    ar = importlib.import_module('mc.blueprints.agent_routes')
    # No model turn, no Scribe call, no real delivery store.
    monkeypatch.setattr(ar, '_write_session_memory', lambda *a, **k: True)
    recover, notes, boundaries = [], [], []

    def fake_notify(project_id, notify_sid, child, summary):
        from mc.delegation_delivery import callback_payload
        notes.append({'status': child.get('status'), 'summary': summary,
                      'message': callback_payload(child, summary, 'evt')['message']})

    monkeypatch.setattr(ar, '_auto_recover_failed_resume',
                        lambda s, **k: recover.append(dict(status=s.get('status'))))
    monkeypatch.setattr(ar, '_notify_agent_spawner', fake_notify)
    monkeypatch.setattr(ar, '_write_usage_breakdown_turn_checkpoint',
                        lambda s: boundaries.append(s.get('status')))
    return type('Env', (), dict(server=server, ar=ar, recover=recover,
                                notes=notes, boundaries=boundaries))


def _session(**extra):
    s = {'project_id': 'p-modeb', 'session_id': 'child-1', 'status': 'running',
         'log_lines': [], 'last_output_time': 0.0, 'last_status_change_time': 0.0,
         'provider': 'claude', 'mode': 'B', 'task': 'answer the question',
         '_notify_session': 'parent-1', 'process_alive': True}
    s.update(extra)
    return s


def _run(env, session, lines, rc):
    proc = _FakeProc(lines, rc)
    session['proc'] = proc
    env.server._read_agent_stream_b(proc, session)


def _failed_resume_lines():
    return [STDERR_LINE, FIXTURE.read_text(encoding='utf-8').strip()]


# ── the bug ─────────────────────────────────────────────────────────────────

def test_failed_resume_is_error_and_recovers(env):
    s = _session(_resume_id='00000000-0000-4000-8000-179119504642',
                 _dispatch_time=time.time())
    _run(env, s, _failed_resume_lines(), rc=1)
    assert s['status'] == 'error'
    assert env.recover == [{'status': 'error'}]
    assert s['num_turns'] == 0


def test_failed_resume_tells_the_spawner_error_not_completed(env):
    s = _session(_resume_id='00000000-0000-4000-8000-179119504642',
                 _dispatch_time=time.time())
    _run(env, s, _failed_resume_lines(), rc=1)
    assert len(env.notes) == 1
    note = env.notes[0]
    assert note['status'] == 'error'
    assert 'status=error' in note['message']
    assert 'status=idle' not in note['message']
    assert 'status=completed' not in note['message']
    assert 'No conversation found' in note['summary']


def test_failed_resume_is_not_a_turn_boundary(env):
    s = _session(_resume_id='x', _dispatch_time=time.time())
    _run(env, s, _failed_resume_lines(), rc=1)
    assert env.boundaries == []          # no usage checkpoint for a turn that never ran
    assert any('before producing a turn' in l and 'No conversation found' in l
               for l in s['log_lines'])


def test_failed_resume_without_recovery_gate_is_still_error(env):
    """Follow-up respawns clear _resume_id, and a resume older than 60 s is not
    retried (gate unchanged): the status must still be honest."""
    s = _session(_resume_id=None, _dispatch_time=time.time())
    _run(env, s, _failed_resume_lines(), rc=1)
    assert s['status'] == 'error'
    assert env.recover == []
    s2 = _session(_resume_id='x', _dispatch_time=time.time() - 120)
    _run(env, s2, _failed_resume_lines(), rc=1)
    assert s2['status'] == 'error'
    assert env.recover == []


def test_recovery_not_retried_twice(env):
    s = _session(_resume_id='x', _dispatch_time=time.time(),
                 _resume_recovery_attempted=True)
    _run(env, s, _failed_resume_lines(), rc=1)
    assert s['status'] == 'error'
    assert env.recover == []


# ── what must stay as it was ────────────────────────────────────────────────

def test_fable5_exit_1_after_successful_turn_stays_completed(env):
    """2026-06-10: claude-fable-5 exits 1 after every SUCCESSFUL turn. The
    result is is_error false with num_turns >= 1, so it is post-turn teardown,
    not a failure."""
    s = _session(_resume_id='x', _dispatch_time=time.time())
    _run(env, s, [_assistant('done'), _result(1)], rc=1)
    assert s['status'] == 'completed'
    assert env.recover == []
    assert [n['status'] for n in env.notes] == ['idle']   # at the turn boundary, as before
    assert env.boundaries == ['idle']


def test_normal_successful_turn(env):
    s = _session(_dispatch_time=time.time())
    _run(env, s, [_assistant('all good'), _result(2)], rc=0)
    assert s['status'] == 'completed'
    assert s['num_turns'] == 2
    assert env.recover == []
    assert len(env.notes) == 1 and 'all good' in env.notes[0]['summary']


def test_later_turn_error_on_a_live_process_stays_idle(env):
    """An is_error result AFTER the process has produced turns is a real turn
    boundary on a process that is still alive and accepting messages (e.g.
    error_max_turns, an API error mid-turn). Only the first result of a process
    with zero turns is read as dead-on-arrival."""
    s = _session(_resume_id='x', _dispatch_time=time.time())
    _run(env, s, [_assistant('first'), _result(1),
                  _assistant('second'), _result(3, is_error=True)], rc=0)
    assert env.boundaries == ['idle', 'idle']
    assert s['status'] == 'completed'     # clean exit afterwards, as before
    assert env.recover == []


def test_usage_limit_before_the_first_turn_keeps_its_own_handling(env):
    """An exhausted allowance also ends in an error result with no turn. The
    process is alive and mc/limit_resume.py decides about the wait, so it must
    not be read as dead on arrival."""
    s = _session(_resume_id='x', _dispatch_time=time.time(),
                 _limit_resume_exhaustion={'reset_at': time.time() + 3600})
    _run(env, s, [_result(0, is_error=True)], rc=0)
    assert not any('before producing a turn' in l for l in s['log_lines'])
    assert env.recover == []
