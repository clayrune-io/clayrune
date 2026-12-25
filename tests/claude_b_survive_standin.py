"""Stand-in Clayrune server for tests/test_reader_state_b_restart.py (MC-1150).
Not a test module (pytest only collects test_*.py).

    claude_b_survive_standin.py start <work_dir> <session_id> <script.json> [crash_point]
    claude_b_survive_standin.py adopt <work_dir> <session_id> <wait_for>
    claude_b_survive_standin.py control <work_dir> <session_id> <script.json> <wait_for>

`start` is the server that dies. It turns the survive-restart flag on, runs one
scripted Claude Mode B CLI (tests/fake_claude_b_script.py) under a real
interactive shim through the production `spawn_engine_proc`, reads it with the
production `_read_agent_stream_b`, runs the production checkpointer, and sleeps
until the test kills it. `crash_point` makes it end itself at a completion
boundary instead: `before_complete`, `mid_complete` (stamped, not acknowledged)
or `after_complete`.

`adopt` is the server that comes back: the boot phases of server.py in their
order (`claim_all`, `start_all`, `replay_pending`), with the production registry
of restorable reader paths. It waits for `wait_for` (`idle`, `completed`,
`question` or `nothing`), then reports what the chat holds.

`control` is the same turn with no restart: one server reads the whole script
and writes the same report. The test compares the two, so "the restarted chat
ends where an uninterrupted one does" is checked field by field.

All append one line per finished completion to <work_dir>/completions.log, so
the test counts completions across processes. A completion the dying server
began and did not finish is not a row: the replay that finishes it is. MC_DATA_DIR points at
<work_dir>/data: nothing touches the real data folder or the live server.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

FAKE = str(REPO / 'tests' / 'fake_claude_b_script.py')
PROJECT = 'p_survive'


def _write(path, rec):
    tmp = str(path) + '.tmp'
    Path(tmp).write_text(json.dumps(rec), encoding='utf-8')
    # Windows refuses the replace while the test has the file open to read. One
    # refusal must not end this stand-in server.
    for left in range(100, -1, -1):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if not left:
                raise
            time.sleep(0.02)


def _note(work, kind, session):
    with open(work / 'completions.log', 'a', encoding='utf-8') as f:
        f.write(f"{kind} {os.getpid()} {session.get('session_id')} {session.get('status')}\n")


def _boot(work):
    """Import the server modules against a private data folder, flag on."""
    os.environ['MC_DATA_DIR'] = str(work / 'data')
    os.environ['MC_PORT'] = '0'
    (work / 'data').mkdir(exist_ok=True)
    import server  # noqa: F401  (wires agent_routes; nothing listens on import)
    from mc import agent_spawn as S
    from mc import state
    import mc.blueprints.agent_routes as R
    state.CONFIG['agent_survive_restart_enabled'] = True
    S.set_root(work / 'shims')
    return R, state


def _count(work, R, crash_point=''):
    """Record every completion, live or replayed. `crash_point` ends this process
    at that boundary of the turn completion."""
    from mc import agent_shim_completion as comp
    live_turn, live_exit = R._complete_agent_turn, R._log_agent_completion
    replay_turn, replay_exit = R._replay_turn_completion, R._replay_exit_completion
    real_ack = comp.ack

    def turn(session):
        if crash_point == 'before_complete':
            os._exit(0)
        live_turn(session)
        _note(work, 'turn', session)
        if crash_point == 'after_complete':
            os._exit(0)

    def ack(session, **kw):
        if crash_point == 'mid_complete':
            os._exit(0)
        return real_ack(session, **kw)

    def exit_(session):
        live_exit(session)
        _note(work, 'exit', session)

    def r_turn(session):
        out = replay_turn(session)
        _note(work, 'replay-turn', session)
        return out

    def r_exit(session):
        out = replay_exit(session)
        _note(work, 'replay-exit', session)
        return out

    R._complete_agent_turn, R._log_agent_completion = turn, exit_
    R._replay_turn_completion, R._replay_exit_completion = r_turn, r_exit
    comp.ack = ack


def _launch(work, sid, script, R, state):
    """One scripted Mode B CLI under a real interactive shim, read by the
    production reader, checkpointed by the production checkpointer."""
    from mc import agent_shim_adopt as A
    from mc.agent_spawn import spawn_engine_proc
    from mc.core import TimestampedLines
    session = {
        'session_id': sid, 'project_id': PROJECT, 'status': 'running', 'mode': 'B',
        'provider': 'claude', 'task': 'survive a restart', 'log_lines': TimestampedLines(),
        'started_at': '2026-12-24T10:00:00', 'process_alive': True,
        'stdin_lock': threading.Lock(), 'last_output_time': time.time(),
        'last_status_change_time': time.time(),
    }
    proc = spawn_engine_proc([sys.executable, FAKE, script, str(work / 'go')], session_id=sid,
                             engine='claude', cwd=str(work), interactive=True)
    session['proc'] = proc
    state.agent_sessions[sid] = session
    R.get_manager(PROJECT).session_ids.add(sid)
    threading.Thread(target=R._read_agent_stream_b, args=(proc, session), daemon=True).start()
    A.Checkpointer(lambda: state.agent_sessions, tick_s=0.1, heartbeat_s=0.5).start()
    _write(work / 'start.json', {'pid': os.getpid(), 'shim_proc': type(proc).__name__ == 'ShimProc'})
    return session


def start(work, sid, script, crash_point):
    R, state = _boot(work)
    _count(work, R, crash_point)
    session = _launch(work, sid, script, R, state)
    while True:
        # What the dying server's chat holds, for the test to read after the kill.
        _write(work / 'live.json', {'lines': [str(x) for x in session['log_lines']],
                                    'status': session.get('status')})
        time.sleep(0.1)


def _done(session, wait_for, work):
    if session is None or wait_for == 'nothing':
        return True
    if wait_for == 'question':
        return bool(session.get('waiting_for_question'))
    if wait_for == 'completed':
        return session.get('status') == 'completed'
    return session.get('status') == 'idle' and any(r in ('turn', 'replay-turn') for r in _rows(work))


def adopt(work, sid, wait_for):
    R, state = _boot(work)
    from mc import agent_shim_adopt as A
    from mc import agent_shim_completion as comp
    _count(work, R)
    ck = A.read_checkpoint(work / 'shims' / sid) or {}
    claimed = A.claim_all(work / 'shims')
    deps = A.default_deps()
    deps.register_process = lambda *a, **k: None     # the real one needs a listening server's ledger
    started = A.start_all(deps)
    replay = comp.replay_pending(work / 'shims')
    session = state.agent_sessions.get(sid)
    adopted_status = session.get('status') if session else None
    end = time.monotonic() + 40
    while not _done(session, wait_for, work) and time.monotonic() < end:
        time.sleep(0.05)
    time.sleep(1.0)                                  # a second completion would land here
    _write(work / 'adopt.json', {
        **_chat(session or {}, work),
        'pid': os.getpid(), 'claimed': claimed.claimed, 'claim_skipped': claimed.skipped,
        'started': started.started, 'start_skipped': started.skipped,
        'replayed': replay.replayed, 'replay_retained': replay.retained,
        'adopted': bool((session or {}).get('_adopted')), 'adopted_status': adopted_status,
        'checkpoint_reader': (ck.get('session') or {}).get('_survive_reader_b'),
        'checkpoint_offset': ck.get('consumed_offset'),
    })


def _rows(work):
    log = work / 'completions.log'
    return [r.split()[0] for r in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []


def _chat(s, work):
    """What the chat holds at the end: the fields a restart must not change.
    `rows` is read now, before this process ends and its exit hooks stop the CLI."""
    return {
        'rows': _rows(work),
        'status': s.get('status'), 'lines': [str(x) for x in s.get('log_lines', [])],
        'pending_questions': [{k: v for k, v in q.items() if k != 'question_id'}
                              for q in (s.get('pending_questions') or []) if isinstance(q, dict)],
        'waiting_for_question': bool(s.get('waiting_for_question')),
        'num_turns': s.get('num_turns'), 'cost_usd': s.get('cost_usd'),
        'claude_session_id': s.get('claude_session_id'),
        'tool_id_name': s.get('_tool_id_name') or {},
        'process_alive': bool(s.get('process_alive')),
    }


def control(work, sid, script, wait_for):
    R, state = _boot(work)
    _count(work, R)
    session = _launch(work, sid, script, R, state)
    end = time.monotonic() + 40
    while not _done(session, wait_for, work) and time.monotonic() < end:
        time.sleep(0.05)
    time.sleep(1.0)
    _write(work / 'control.json', {**_chat(session, work), 'pid': os.getpid()})


if __name__ == '__main__':
    cmd, work_dir, session_id = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    if cmd == 'start':
        start(work_dir, session_id, sys.argv[4], sys.argv[5] if len(sys.argv) > 5 else '')
    elif cmd == 'control':
        control(work_dir, session_id, sys.argv[4], sys.argv[5])
    else:
        adopt(work_dir, session_id, sys.argv[4])
