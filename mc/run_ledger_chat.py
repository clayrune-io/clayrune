"""Run ledger rows for chats: one row per TURN (dac7c0e5).

Two feeds, no per-route hooks:
  * `boundary` wraps `mc.agent_spawn.spawn_engine_proc`, the one factory every
    chat engine is started through. The row is on disk before the CLI starts.
  * `tick` (a daemon thread, every `POLL_S`) compares the open rows with
    `state.agent_sessions`: it opens a row for a turn that needed no new
    process (a follow-up to a live CLI, a turn the CLI started by itself) and
    closes rows whose turn is over.

PRIVATE FIRST. At spawn time a session may not be registered yet, so nobody
can say whether it is incognito. The row is written with vendor and time only;
its project, session and cause are filled in once the live session says it is
NOT incognito. A row that never learns that stays as it is.
"""
from __future__ import annotations

import functools
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from mc import run_ledger as _ledger
from mc.core import _log

POLL_S = 2.0
# A spawned turn's session dict may be registered, or marked running, a moment
# after the process starts.
_SETTLE_S = 20.0
_RUNNING = 'running'
# `session['usage']` is a running total for these, and one turn's own figure
# for every other engine.
_CUMULATIVE = {'claude', 'codex'}

_FEATURES = {
    'schedule': 'scheduled run', 'workflow': 'workflow step', 'dispatch': 'dispatched agent',
    'hivemind_orchestrator': 'hivemind', 'hivemind_worker': 'hivemind',
}

_lock = threading.RLock()
_open: dict[str, '_Turn'] = {}
_thread: Optional[threading.Thread] = None


class _Turn:
    def __init__(self, run: '_ledger.Run', session_id: str):
        self.run, self.session_id = run, session_id
        self.proc: Any = None
        self.known = False                # identity filled in (or confirmed private)
        self.seen_running = False
        self.opened = time.monotonic()
        self.usage_before: tuple = (None, None)


def _sessions() -> dict:
    from mc import state
    return state.agent_sessions


def identity(session: dict) -> dict:
    """What a non-incognito row says about its chat: ids and kinds, no text."""
    trigger = str(session.get('trigger_type') or 'manual')
    trigger_id = str(session.get('trigger_id') or '')
    parent = str(session.get('_notify_session') or '')
    cause = (f'{trigger}:{trigger_id}' if trigger_id else
             f'session:{parent}' if parent else trigger)
    housekeeping = bool(session.get('housekeeping'))
    return {
        'project_id': session.get('project_id'), 'session_id': session.get('session_id'),
        'cause': cause, 'model': session.get('observed_model') or session.get('model') or None,
        'housekeeping': 1 if housekeeping else 0,
        'feature': 'memory condense' if housekeeping else _FEATURES.get(trigger, 'chat'),
    }


def because_of(session: dict) -> Any:
    """`run_ledger.because` for a side call made on behalf of a chat (choosing
    its model, describing its image). Private when the chat is incognito."""
    return _ledger.because(f"session:{session.get('session_id') or ''}",
                           project_id=session.get('project_id'), private=bool(session.get('incognito')))


def _identify(turn: _Turn, session: Optional[dict]) -> None:
    if turn.known or not session:
        return
    turn.known = True
    turn.usage_before = _ledger.tokens_of(session.get('usage'))
    if not session.get('incognito'):
        _ledger.reveal(turn.run, identity(session))


def _spent(turn: _Turn, session: dict) -> tuple[Optional[int], Optional[int]]:
    """Tokens of this turn. Unknown (None) when the engine reported nothing new."""
    after = _ledger.tokens_of(session.get('usage'))
    if after == turn.usage_before:
        return None, None
    if turn.run.provider not in _CUMULATIVE:
        return after
    out = []
    for before, now in zip(turn.usage_before, after):
        out.append(None if now is None else now - before if before and now >= before else now)
    return out[0], out[1]


def _close(turn: _Turn, session: Optional[dict], status: str) -> None:
    if _open.get(turn.session_id) is turn:
        del _open[turn.session_id]
    _identify(turn, session)
    code = getattr(turn.proc, 'returncode', None) if turn.proc is not None else None
    tokens = _spent(turn, session) if session else (None, None)
    model = (session or {}).get('observed_model') or ''
    turn.run.close(status, exit_code=code if isinstance(code, int) else None,
                   tokens=tokens, model=model)


def _begin(session_id: str, provider: str, at: str = '') -> _Turn:
    run = _ledger.start(provider=provider, kind='chat', feature='chat', private=True, at=at)
    turn = _Turn(run, session_id)
    if session_id:
        _open[session_id] = turn
    return turn


# ── feed 1: a process starts ─────────────────────────────────────────────────

def boundary(fn: Callable) -> Callable:
    @functools.wraps(fn)
    def spawn(cmd: Any, **kwargs: Any) -> Any:
        if not _ledger.enabled():
            return fn(cmd, **kwargs)
        turn = None
        try:
            _watch_spawns()
            turn = _started(str(kwargs.get('session_id') or ''), str(kwargs.get('engine') or ''))
        except Exception as e:
            _log(f'[run-ledger] chat row not opened: {type(e).__name__}: {e}', flush=True)
        if turn is None:
            return fn(cmd, **kwargs)
        try:
            with _ledger.inside(turn.run):
                proc = fn(cmd, **kwargs)
        except BaseException as e:
            with _lock:
                _open.pop(turn.session_id, None)
            turn.run.close('failed', error_type=type(e).__name__)
            raise
        turn.proc = proc
        if not turn.session_id:
            threading.Thread(target=_wait_unnamed, args=(turn,), daemon=True,
                             name='run-ledger-wait').start()
        return proc
    return spawn


def starting(session_id: str, engine: str, launch: Callable[[], Any]) -> Any:
    """For the two chat starts that do not go through `spawn_engine_proc`."""
    return boundary(lambda _cmd, **_: launch())((), session_id=session_id, engine=engine)


def _watch_spawns() -> None:
    from mc import run_ledger_spawn_watch
    run_ledger_spawn_watch.install()


def _started(session_id: str, engine: str) -> _Turn:
    with _lock:
        session = _sessions().get(session_id)
        earlier = _open.get(session_id) if session_id else None
        if earlier is not None:
            # A new process for the same chat: the turn before it is over
            # (a respawn, or a roll into a fresh context).
            _close(earlier, session, 'ok')
        turn = _begin(session_id, engine)
        _identify(turn, session)
        return turn


def _wait_unnamed(turn: _Turn) -> None:
    """A spawn that named no session: its process is all there is to follow."""
    try:
        turn.run.close(exit_code=turn.proc.wait())
    except Exception as e:
        turn.run.close('end_unknown')
        _log(f'[run-ledger] unnamed spawn could not be followed: {e}', flush=True)


# ── feed 2: the poll ─────────────────────────────────────────────────────────

def tick() -> None:
    sessions = _sessions()
    with _lock:
        for sid, session in list(sessions.items()):
            if not isinstance(session, dict):
                continue
            running = session.get('status') == _RUNNING
            turn = _open.get(sid)
            if turn is None:
                if running:
                    turn = _begin(sid, session.get('provider') or 'claude', _turn_start(session))
                    turn.proc = session.get('proc')
                    turn.seen_running = True
                    _identify(turn, session)
                continue
            _identify(turn, session)
            if running:
                turn.seen_running = True
            elif turn.seen_running or time.monotonic() - turn.opened > _SETTLE_S:
                _close(turn, session, 'failed' if session.get('status') == 'error' else
                       'stopped' if session.get('status') in ('stopped', 'interrupted') else 'ok')
        for sid, turn in list(_open.items()):
            if sid not in sessions and _gone(turn):
                _close(turn, None, '')


def _gone(turn: _Turn) -> bool:
    try:
        return turn.proc is None and time.monotonic() - turn.opened > _SETTLE_S \
            or turn.proc is not None and turn.proc.poll() is not None
    except Exception as e:
        _log(f'[run-ledger] chat process state unreadable: {e}', flush=True)
        return False


def _turn_start(session: dict) -> str:
    """When the session was marked running, if that was a moment ago."""
    changed = session.get('last_status_change_time')
    if isinstance(changed, (int, float)) and 0 <= time.time() - changed <= 60:
        return datetime.fromtimestamp(changed, timezone.utc).isoformat()
    return ''


def _loop() -> None:
    while True:
        try:
            if _ledger.enabled():
                tick()
        except Exception as e:
            _log(f'[run-ledger] chat poll failed: {type(e).__name__}: {e}', flush=True)
        time.sleep(POLL_S)


def start_polling() -> None:
    """Called once by the server; tests call `tick` themselves."""
    global _thread
    if _thread is None:
        _thread = threading.Thread(target=_loop, daemon=True, name='run-ledger-chat')
        _thread.start()
