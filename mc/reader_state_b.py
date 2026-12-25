"""Per-turn state of the Claude Mode B reader, carried across a server restart
(MC-1150). Design: docs/AGENT_SURVIVE_RESTART_DESIGN.md section 6.3.

`agent_routes._read_agent_stream_b` keeps a little state that is not in the
session dict. A reader started on an adopted process at the checkpoint offset
must begin with the same values, or it reaches a different verdict than the
reader that died. Inventory (2026-12-24, journal ebbb15a7-mc1150.md):

  floor probe      `rollover_fresh_floor.FloorProbe`: the working directory the
                   CLI reported at init (used on every assistant line), and
                   where the fresh-floor read stands. Carried.
  billing halt     a `result` told the reader to end this process. Carried, and
                   such a checkpoint is refused: the process is being ended.
  delivery gate    `terminal_delivery.TerminalDeliveryGate`. Once accepted and
                   drained it only passes events through, the same as having
                   none. Before that it can hold a `result` the reader has
                   already consumed, in a closure. That cannot be written to
                   disk, so a checkpoint taken then is refused.
  cost and turn    `agent_shim_adopt.reader_counters` (P4) already carries them.
  counters

The reader's other locals are rebuilt from the line being read.

With `agent_survive_restart_enabled` off no session runs under a shim, so
`begin` only builds the small object the reader's flag lives on: nothing is put
on the session, and `publish` is never called.

One reader, one module: another reader path gets its own file like this one and
its own entry in `agent_shim_adopt.READER_STATE`.
"""
from __future__ import annotations

from typing import Any, Dict, Mapping

from mc import agent_shim_client as _client

PATH = 'claude:B'
KEY = '_survive_reader_b'        # JSON, on the session: rides in every checkpoint
LIVE = '_reader_b_live'          # the live ReaderState (agent_shim_adopt._DENY keeps it out)
ADOPT = '_adopt_reader_b'        # set by adoption, taken once by `begin`
GATE = '_terminal_delivery_gate'

_FLOOR_FIELDS = ('native', 'seen', 'settled', 'cwd')


def _log(msg: str) -> None:
    _client._log(msg)


class ReaderState:
    """What one Mode B reader holds outside the session dict."""
    __slots__ = ('proc', 'floor_probe', 'billing_halted')

    def __init__(self, proc: Any, floor_probe: Any) -> None:
        self.proc = proc
        self.floor_probe = floor_probe
        self.billing_halted = False


def begin(session: Dict[str, Any], proc: Any, floor_probe: Any) -> ReaderState:
    """Called once by the reader, before its first line. For a shim-run process
    the state is made visible to `publish`; for an adopted one it starts from
    what the checkpoint held."""
    state = ReaderState(proc, floor_probe)
    carried = session.pop(ADOPT, None)
    if isinstance(proc, _client.ShimProc):
        if isinstance(carried, dict):
            _restore(state, carried)
        session[LIVE] = state
    return state


def _restore(state: ReaderState, carried: Mapping[str, Any]) -> None:
    state.billing_halted = bool(carried.get('billing_halted'))
    floor = carried.get('floor')
    probe = state.floor_probe
    if not isinstance(floor, dict) or probe is None:
        return
    try:
        probe.native = str(floor.get('native') or '')
        probe.seen = bool(floor.get('seen'))
        probe.settled = bool(floor.get('settled'))
        probe.cwd = floor.get('cwd') if isinstance(floor.get('cwd'), str) else None
        # A monotonic clock does not survive a process, so the time left does.
        probe.deadline = probe.clock() + max(0.0, float(floor.get('deadline_left') or 0.0))
    except Exception as e:
        _log(f'[reader-state-b] floor probe restore failed: {type(e).__name__}: {e}')


def _gate_state(session: Mapping[str, Any], proc: Any) -> str:
    """'none', 'open' (accepted and empty: a pass-through) or 'pending'."""
    held = session.get(GATE)
    if not isinstance(held, tuple) or len(held) != 2 or held[0] is not proc:
        return 'none'
    try:
        return 'open' if held[1].settled() else 'pending'
    except Exception as e:
        _log(f'[reader-state-b] delivery gate state unreadable: {type(e).__name__}: {e}')
        return 'pending'


def publish(session: Dict[str, Any]) -> None:
    """Write the reader's state onto the session as plain JSON. Called by
    `agent_shim_adopt.build_checkpoint` just before it projects the session,
    with the reader at a line boundary, so the values belong to the same
    instant as the offset. Never raises."""
    try:
        proc = session.get('proc')
        if session.get('mode') != 'B' or not isinstance(proc, _client.ShimProc):
            return
        live = session.get(LIVE)
        if not isinstance(live, ReaderState) or live.proc is not proc:
            # No Mode B reader has started on this process yet (or another
            # reader is on it). Its startup steps have not run, and an adopted
            # reader skips them, so this instant cannot be resumed from.
            session[KEY] = {'started': False}
            return
        probe = live.floor_probe
        floor: Dict[str, Any] = {name: getattr(probe, name, None) for name in _FLOOR_FIELDS}
        floor['deadline_left'] = max(0.0, float(getattr(probe, 'deadline', 0.0)) - probe.clock())
        session[KEY] = {'started': True, 'billing_halted': bool(live.billing_halted),
                        'gate': _gate_state(session, proc), 'floor': floor}
    except Exception as e:
        _log(f'[reader-state-b] publish failed: {type(e).__name__}: {e}')
        session[KEY] = {'started': False}


def refusal(snapshot: Mapping[str, Any]) -> str:
    """Why a reader could NOT resume from this session state ('' when it can).
    `snapshot` is a checkpoint's projection, or a live session after `publish`.
    Fails closed: state that is missing or unreadable is a refusal."""
    state = snapshot.get(KEY)
    if not isinstance(state, dict) or state.get('started') is not True:
        return 'the Mode B reader had not started on this process at the checkpoint'
    if state.get('billing_halted'):
        return 'the process was being ended after a billing error'
    if state.get('gate') not in ('none', 'open'):
        return 'the first message to the process was not yet confirmed written'
    if snapshot.get('_interrupting') or snapshot.get('_respawn_in_flight'):
        return 'the process was being replaced (interrupt or respawn in flight)'
    return ''


def live_refusal(session: Dict[str, Any]) -> str:
    """`refusal` for a live session, from its state right now."""
    publish(session)
    return refusal(session)


def carry(snapshot: Mapping[str, Any], session: Dict[str, Any], proc: Any) -> None:
    """Adoption: hand the checkpointed state to the reader about to start, keep
    an idle chat idle, and collect the shim when its CLI exits."""
    state = snapshot.get(KEY)
    if isinstance(state, dict):
        session[ADOPT] = dict(state)
    session.pop(KEY, None)
    # Mode B does not exit at a turn boundary, so nothing would set an idle chat
    # (adopted because its CLI holds a background task) back from 'running'.
    if snapshot.get('status') == 'idle':
        session['status'] = 'idle'
    # An interactive shim waits for its owner to collect the CLI's exit; the
    # server that started the collector is gone.
    if getattr(proc, '_client', None) is not None:
        try:
            from mc import agent_spawn_interactive as _interactive
            _interactive.start_collector(proc)
        except Exception as e:
            _log(f'[reader-state-b] exit collector not started: {type(e).__name__}: {e}')
