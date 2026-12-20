"""A failed resume that restarts fresh must not send the spawner a final callback.

`_auto_recover_failed_resume` re-launches a resumed session that died before
producing a turn, in the SAME session dict (same session id, same
`_notify_session`, same `_delegation_turn`). But the reader `finally` ran
`_log_agent_completion` first, so the dying resume process sent the spawner
'[dispatched agent finished] ... status=error' while the fresh process was
still doing the work -- and latched `_notify_session_sent`, so the fresh
process's real outcome was swallowed (and would have collided on the same
durable event id anyway). Quill, 2026-10-14: "Dave's error callback was a
hand-off, builders running".

The callback is HELD while the hand-off is in flight and delivered once, for
the process that really ends the work. If the hand-off cannot start, the
failure is the final outcome and is delivered then.
"""
from __future__ import annotations

import importlib
import io
import json
import time

import pytest

import mc.state as state

state.CONFIG.setdefault('port', 5199)

SID = 'cli-sess-handoff'


def _assistant(text):
    return json.dumps({'type': 'assistant', 'session_id': SID,
                       'message': {'content': [{'type': 'text', 'text': text}]}})


def _result(text):
    return json.dumps({'type': 'result', 'subtype': 'success', 'session_id': SID,
                       'result': text, 'num_turns': 1,
                       'usage': {'input_tokens': 10, 'output_tokens': 5}})


class _Stdin:
    def write(self, _s):
        return 0

    def flush(self):
        pass


class _Proc:
    pid = -1

    def __init__(self, lines=(), rc=0):
        self.stdout = io.StringIO(''.join(l + '\n' for l in lines))
        self.stdin = _Stdin()
        self._rc = rc

    def wait(self):
        return self._rc

    def poll(self):
        return self._rc

    def kill(self):
        pass


@pytest.fixture
def ar(tmp_data_dir, tmp_path, monkeypatch):
    server = importlib.import_module('server')
    importlib.reload(server)
    mod = importlib.import_module('mc.blueprints.agent_routes')
    monkeypatch.setattr(mod, '_write_session_memory', lambda *a, **k: True)
    monkeypatch.setattr(mod, '_maybe_checkpoint', lambda s: None)
    monkeypatch.setattr(mod, 'load_project', lambda pid: {'project_path': str(tmp_path)})
    monkeypatch.setattr(mod, '_fresh_context_for', lambda *a, **k: '')
    monkeypatch.setattr(mod, '_resolve_claude', lambda: 'claude')
    monkeypatch.setattr(mod, '_build_claude_flags', lambda *a, **k: [])
    monkeypatch.setattr(mod, '_sysprompt_file_args', lambda ctx: ([], None))
    monkeypatch.setattr(mod, '_sysprompt_cleanup', lambda *a, **k: None)
    monkeypatch.setattr(mod, '_register_process', lambda *a, **k: None)
    monkeypatch.setattr(mod, '_hide_windows_delayed', lambda *a, **k: None)
    return mod


class _Handoff:
    """Drives one failed resume and whatever fresh process replaces it."""

    def __init__(self, ar, monkeypatch, mode, fresh_lines=(), fresh_rc=0,
                 popen_raises=False):
        self.ar, self.mode, self.monkeypatch = ar, mode, monkeypatch
        self.sent = []          # (summary, status) of each durable callback
        self.readers = []       # (reader, proc, session) the recovery started
        monkeypatch.setattr(
            ar, '_notify_agent_spawner',
            lambda pid, nsid, child, summary: self.sent.append((summary, child.get('status'))))
        self.reader_name = '_read_agent_stream_b' if mode == 'B' else '_read_agent_stream'
        self._real_reader = getattr(ar, self.reader_name)
        # The recovery starts its reader on a thread; capture it and run it
        # inline so the order is deterministic.
        monkeypatch.setattr(ar, self.reader_name,
                            lambda proc, session: self.readers.append((proc, session)))

        def popen(*a, **k):
            if popen_raises:
                raise OSError('claude binary vanished')
            return _Proc(fresh_lines, fresh_rc)
        monkeypatch.setattr(ar.subprocess, 'Popen', popen)

    def session(self, **extra):
        s = {'project_id': 'p-handoff', 'session_id': 'child-handoff', 'status': 'running',
             'mode': self.mode, 'provider': 'claude', 'log_lines': [],
             '_notify_session': 'parent-handoff', 'task': 'build it',
             '_resume_id': 'old-native-sid', '_dispatch_time': time.time(),
             # Every real launch claims one before it spawns (DeliveryAttempt.capture).
             '_delivery_attempt_id': 'attempt-1',
             'last_output_time': 0.0, 'last_status_change_time': 0.0}
        s.update(extra)
        return s

    def run_first(self, session, lines=(), rc=1):
        proc = _Proc(lines, rc)
        session['proc'] = proc
        # The recovery only replaces the process of the registered session.
        self.monkeypatch.setitem(self.ar.agent_sessions, session['session_id'], session)
        self._real_reader(proc, session)

    def run_fresh(self):
        """Run the reader the recovery started, as its thread would."""
        assert len(self.readers) == 1, 'recovery did not start exactly one fresh reader'
        proc, session = self.readers.pop()
        self._real_reader(proc, session)


@pytest.fixture(params=['A', 'B'])
def mode(request):
    return request.param


# ── the defect ──────────────────────────────────────────────────────────────

def test_failed_resume_sends_nothing_while_the_fresh_session_runs(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode)
    s = h.session()
    h.run_first(s)
    assert s['_resume_id'] is None and s['status'] == 'running'    # handed off
    assert h.sent == []


def test_handed_off_session_finishing_sends_one_real_completion(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode,
                 fresh_lines=[_assistant('built it'), _result('built it')], fresh_rc=0)
    s = h.session()
    h.run_first(s)
    h.run_fresh()
    assert len(h.sent) == 1
    summary, status = h.sent[0]
    assert 'built it' in summary
    # Mode B reports at the turn boundary ('idle'); Mode A at exit.
    assert status in ('completed', 'idle')


def test_handed_off_session_also_failing_sends_exactly_one_failed_callback(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode, fresh_lines=[], fresh_rc=1)
    s = h.session()
    h.run_first(s)
    assert h.sent == []
    h.run_fresh()
    assert len(h.sent) == 1
    assert h.sent[0][1] == 'error'
    assert s.get('_resume_recovery_attempted') is True      # no third attempt


def test_fresh_launch_failure_sends_exactly_one_failed_callback(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode, popen_raises=True)
    s = h.session()
    h.run_first(s)
    assert len(h.sent) == 1
    summary, status = h.sent[0]
    assert status == 'error'
    assert 'claude binary vanished' in summary


def test_hand_off_that_cannot_start_for_a_missing_project_sends_the_failure(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode)
    monkeypatch.setattr(ar, 'load_project', lambda pid: None)
    s = h.session()
    h.run_first(s)
    assert h.readers == []                                  # nothing was handed off
    assert len(h.sent) == 1 and h.sent[0][1] == 'error'


# ── the plain cases stay as they were ───────────────────────────────────────

def test_successful_resume_sends_one_completion(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode)
    s = h.session()
    h.run_first(s, lines=[_assistant('resumed ok'), _result('resumed ok')], rc=0)
    assert h.readers == []
    assert len(h.sent) == 1
    assert 'resumed ok' in h.sent[0][0] and h.sent[0][1] in ('completed', 'idle')


def test_resume_dying_after_producing_a_turn_is_final_not_a_hand_off(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode)
    s = h.session()
    h.run_first(s, lines=[_assistant('partial'), _result('partial')], rc=1)
    assert h.readers == []
    assert len(h.sent) == 1


def test_late_resume_failure_is_final_not_a_hand_off(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode)
    s = h.session(_dispatch_time=time.time() - 600)
    h.run_first(s)
    assert h.readers == []
    assert len(h.sent) == 1 and h.sent[0][1] == 'error'


def test_failure_of_a_plain_dispatch_without_resume_sends_one_error(ar, monkeypatch, mode):
    h = _Handoff(ar, monkeypatch, mode)
    s = h.session(_resume_id=None)
    h.run_first(s)
    assert h.readers == []
    assert len(h.sent) == 1 and h.sent[0][1] == 'error'


# ── a queued follow-up takes the place of the fresh restart (Mode A) ─────────

def test_queued_follow_up_replaces_the_hand_off_and_reports_once(ar, monkeypatch):
    """The follow-up starts inside the dying resume's own exit block. The hold
    must end there: it used to keep the dead process's id(), which Python gives
    to a later process, and that one's good report was then held back."""
    h = _Handoff(ar, monkeypatch, 'A')
    follow_up = _Proc([_assistant('answered'), _result('answered')], 0)

    def dispatch(session, _msg):
        session.update(proc=follow_up, status='running', _resume_id=None)
    monkeypatch.setattr(ar, '_auto_dispatch_followup', dispatch)
    s = h.session(pending_followups=['and the tests too'])
    h.run_first(s)
    assert h.readers == [] and h.sent == []
    assert ar._RESUME_HANDOFF_KEY not in s
    h._real_reader(follow_up, s)
    assert len(h.sent) == 1
    assert 'answered' in h.sent[0][0] and h.sent[0][1] == 'completed'


def test_the_hold_is_bound_to_the_process_not_to_its_id(ar, monkeypatch):
    """A later process that got the freed id of the dead one is not held."""
    dead, later = _Proc(), _Proc()
    monkeypatch.setattr(ar, 'id', lambda _o: 4711, raising=False)
    s = {'proc': dead, ar._RESUME_HANDOFF_KEY: dead}
    assert ar._resume_handoff_held(s)
    s['proc'] = later
    assert not ar._resume_handoff_held(s)
