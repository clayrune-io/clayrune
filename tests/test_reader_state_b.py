"""MC-1150: what the Claude Mode B reader keeps outside the session dict rides
in the checkpoint (mc/reader_state_b.py). The restart itself is exercised end to
end in tests/test_reader_state_b_restart.py; this file pins the pieces.

No test here starts a process: a ShimProc is built over a manifest of made-up
pids, and nothing signals them.

Run:  .venv/Scripts/python.exe -m pytest tests/test_reader_state_b.py -q
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from mc import agent_shim as shim  # noqa: E402
from mc import agent_shim_adopt as A  # noqa: E402
from mc import agent_shim_client as C  # noqa: E402
from mc import reader_state_b as RB  # noqa: E402
from mc import rollover_fresh_floor  # noqa: E402
from mc.terminal_delivery import TerminalDeliveryGate  # noqa: E402


class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def _shim_proc(tmp_path, name='s1'):
    d = tmp_path / name
    d.mkdir()
    return C.ShimProc(d, client=None, manifest={'schema': shim.SCHEMA, 'launch_id': 'L1',
                                                'cli_pid': 4243, 'cli_ct': 2.0,
                                                'shim_pid': 4242, 'shim_ct': 1.0})


def _session(proc, **over):
    s = {'session_id': 's1', 'project_id': 'p', 'status': 'running', 'mode': 'B', 'proc': proc,
         'stdin_lock': threading.Lock(), 'log_lines': []}
    s.update(over)
    return s


def _probe(proc, clock=None):
    return rollover_fresh_floor.FloorProbe(proc, **({'clock': clock} if clock else {}))


def _wire(session):
    """The session as checkpoint.json holds it."""
    RB.publish(session)
    return json.loads(json.dumps(A.project_session(session)))


# ─────────────── flag off: a plain process leaves no trace ───────────────────
def test_a_plain_process_gets_its_state_object_and_the_session_gains_nothing():
    proc = object()                                   # a Popen, as with the flag off
    session = _session(proc)
    before = dict(session)
    state = RB.begin(session, proc, _probe(proc))
    assert state.billing_halted is False
    assert session == before, 'the flag-off reader must not put anything on the session'
    RB.publish(session)
    assert session == before, 'and publish is a no-op for a process no shim runs'


def test_a_mode_a_session_is_never_published(tmp_path):
    proc = _shim_proc(tmp_path)
    session = _session(proc, mode='A')
    RB.publish(session)
    assert RB.KEY not in session


# ───────────────────── publish, checkpoint, restore ──────────────────────────
def test_the_reader_state_round_trips_through_a_checkpoint(tmp_path):
    proc = _shim_proc(tmp_path)
    session = _session(proc)
    clock = _Clock(1000.0)
    probe = _probe(proc, clock)
    probe.native, probe.seen, probe.settled, probe.cwd = 'cc-1', True, False, 'C:/work/here'
    probe.deadline = 1012.5
    RB.begin(session, proc, probe)

    wire = _wire(session)
    assert RB.LIVE not in wire and RB.ADOPT not in wire, 'live objects must not be projected'
    assert RB.LIVE not in wire.get('_skipped', []), 'and must not be reported as lost state either'
    assert wire[RB.KEY] == {'started': True, 'billing_halted': False, 'gate': 'none',
                            'floor': {'native': 'cc-1', 'seen': True, 'settled': False,
                                      'cwd': 'C:/work/here', 'deadline_left': 12.5}}
    assert RB.refusal(wire) == ''

    # The server that comes back: another process object, another monotonic clock.
    new_proc = _shim_proc(tmp_path, 's2')
    adopted = A.restore_session(wire)
    adopted['proc'] = new_proc
    RB.carry(wire, adopted, new_proc)
    assert RB.KEY not in adopted, 'the old reader state must not sit on the adopted session'
    new_clock = _Clock(50.0)
    new_probe = _probe(new_proc, new_clock)
    state = RB.begin(adopted, new_proc, new_probe)
    assert (new_probe.native, new_probe.seen, new_probe.settled, new_probe.cwd) == (
        'cc-1', True, False, 'C:/work/here')
    assert new_probe.deadline == 62.5, 'the time left on the probe carries, not the old clock value'
    assert state.billing_halted is False
    assert RB.ADOPT not in adopted, 'the carried state is taken exactly once'
    assert adopted[RB.LIVE] is state


def test_a_second_reader_on_the_same_session_does_not_inherit_adopted_state(tmp_path):
    proc = _shim_proc(tmp_path)
    session = _session(proc)
    session[RB.ADOPT] = {'started': True, 'billing_halted': False, 'gate': 'none',
                         'floor': {'native': 'cc-1', 'seen': True, 'settled': True, 'cwd': 'C:/a',
                                   'deadline_left': 0.0}}
    RB.begin(session, proc, _probe(proc))
    respawned = _shim_proc(tmp_path, 's2')
    fresh = _probe(respawned)
    RB.begin(session, respawned, fresh)
    assert (fresh.native, fresh.seen, fresh.cwd) == ('', False, None)


def test_a_floor_probe_that_cannot_be_restored_leaves_the_reader_running(tmp_path):
    proc = _shim_proc(tmp_path)
    session = _session(proc)
    session[RB.ADOPT] = {'started': True, 'floor': {'deadline_left': 'soon'}}
    state = RB.begin(session, proc, _probe(proc))
    assert state.billing_halted is False


# ──────────────── checkpoints no reader could resume from ────────────────────
def test_a_checkpoint_taken_before_the_reader_started_is_refused(tmp_path):
    session = _session(_shim_proc(tmp_path))
    wire = _wire(session)
    assert wire[RB.KEY] == {'started': False}
    assert 'had not started' in RB.refusal(wire)


def test_a_reader_on_an_earlier_process_does_not_count_as_started(tmp_path):
    old = _shim_proc(tmp_path)
    session = _session(old)
    RB.begin(session, old, _probe(old))
    session['proc'] = _shim_proc(tmp_path, 's2')      # respawned; its reader has not begun
    assert 'had not started' in RB.refusal(_wire(session))


def test_a_checkpoint_with_no_reader_state_at_all_is_refused():
    assert RB.refusal({'status': 'running', 'mode': 'B'})
    assert RB.refusal({RB.KEY: 'started'})
    assert RB.refusal({RB.KEY: {'started': True}}), 'a missing gate verdict fails closed'


def test_a_billing_halt_is_carried_and_refused(tmp_path):
    proc = _shim_proc(tmp_path)
    session = _session(proc)
    state = RB.begin(session, proc, _probe(proc))
    state.billing_halted = True
    wire = _wire(session)
    assert wire[RB.KEY]['billing_halted'] is True
    assert 'billing' in RB.refusal(wire)


def test_an_unconfirmed_first_message_is_refused_and_a_confirmed_one_is_not(tmp_path):
    proc = _shim_proc(tmp_path)
    gate = TerminalDeliveryGate(lambda exc: None)
    session = _session(proc, **{RB.GATE: (proc, gate)})
    RB.begin(session, proc, _probe(proc))
    ran = []
    gate.submit(lambda: ran.append('result'))         # a result the reader has consumed, held back
    wire = _wire(session)
    assert wire[RB.KEY]['gate'] == 'pending' and ran == []
    assert 'not yet confirmed' in RB.refusal(wire)
    gate.accept()                                     # the write landed: the held result runs
    wire = _wire(session)
    assert ran == ['result'] and wire[RB.KEY]['gate'] == 'open'
    assert RB.refusal(wire) == ''


def test_a_gate_that_belongs_to_another_process_is_ignored(tmp_path):
    proc = _shim_proc(tmp_path)
    session = _session(proc, **{RB.GATE: (object(), TerminalDeliveryGate(lambda exc: None))})
    RB.begin(session, proc, _probe(proc))
    assert _wire(session)[RB.KEY]['gate'] == 'none'


@pytest.mark.parametrize('key', ['_interrupting', '_respawn_in_flight'])
def test_a_process_that_is_being_replaced_is_refused(tmp_path, key):
    proc = _shim_proc(tmp_path)
    session = _session(proc, **{key: True})
    RB.begin(session, proc, _probe(proc))
    assert 'being replaced' in RB.refusal(_wire(session))
    assert RB.live_refusal(session)


# ───────────────────────── wiring in the adopter ─────────────────────────────
def test_the_adopter_knows_claude_mode_b_and_only_it():
    assert A.RESTORABLE_READER_PATHS == frozenset({'claude:B'})
    assert A.READER_STATE == {'claude:B': RB}
    assert set(A.READER_STATE) <= set(A.RESTORABLE_READER_PATHS)
    assert {RB.LIVE, RB.ADOPT} <= A._DENY


def test_build_checkpoint_publishes_the_reader_state(tmp_path):
    proc = _shim_proc(tmp_path)
    session = _session(proc)
    RB.begin(session, proc, _probe(proc))
    ck = A.build_checkpoint(session)
    assert ck is not None and ck['session'][RB.KEY]['started'] is True
    json.dumps(ck)


def test_adoption_keeps_an_idle_chat_idle_and_collects_the_shim(tmp_path, monkeypatch):
    from mc import agent_spawn_interactive
    collected = []
    monkeypatch.setattr(agent_spawn_interactive, 'start_collector', collected.append)
    snapshot = {'status': 'idle', 'mode': 'B', RB.KEY: {'started': True, 'gate': 'open'}}
    proc = _shim_proc(tmp_path)
    proc._client = object()  # type: ignore[assignment]  # an interactive shim: it has a socket client
    session = {'status': 'running', RB.KEY: snapshot[RB.KEY]}
    RB.carry(snapshot, session, proc)
    assert session['status'] == 'idle', 'nothing in Mode B would set an idle chat back from running'
    assert session[RB.ADOPT] == {'started': True, 'gate': 'open'}
    assert collected == [proc]

    oneshot = _shim_proc(tmp_path, 's2')              # no client: nothing to collect
    session = {'status': 'running'}
    RB.carry({'status': 'running', 'mode': 'B'}, session, oneshot)
    assert session['status'] == 'running' and collected == [proc]
