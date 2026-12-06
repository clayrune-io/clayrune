"""Plan record + stall guard for a session that owns a multi-unit plan (MC-1174).

Why: on 2026-11-12 a Dave session ended a turn with ready plan units and zero
children in flight, so nothing woke it for 3h20m. `/goal` has a stop gate that
checks the stated condition; the normal flow has nothing outside the model that
asks "is the work finished?". This module is that check for sessions that opt in.

Opt-in is a structured plan record, not the journal: the stop check is a
deterministic read of states, never another model judgment. A session that
never writes a plan is untouched.

  data/plan_records/<session_id>.json     (sibling of data/projects, never in it:
                                           CLAUDE.md DATA_DIR rule)
  {session_id, project_id, updated_at,
   units: [{id, title, state, child_session_id?}],
   guard: {hash, unchanged, checks_sent, stalled, last_check_at}}   <- server-owned

unit state: pending | dispatched | done | waiting_ron | dropped.

At a turn's end (`on_turn_end`, called from agent_routes._complete_agent_turn)
the check fires ONE follow-up turn into the session when ALL hold:
  * the flag `plan_stall_guard_enabled` is on (default on);
  * some unit is `pending` and none is `waiting_ron`;
  * no session it spawned is still running (and no open agent job / held
    background task), so nothing is in flight that will wake it.
A `dispatched` unit whose child has ended is NOT the plan check's business: the
existing spawner callback covers it.

Loop guard: the check compares the plan to the one it last prompted about. Two
consecutive checks that find it UNCHANGED stop the re-prompting; `guard.stalled`
is set (read via `is_stalled`, shown by GET .../plan) until the plan changes.

Leaf module: no Flask, no session store import. The caller passes the live
sessions mapping, the config, and a `deliver(session, message) -> (ok, err)`.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Tuple

from mc.core import _atomic_write_text, _log

CONFIG_KEY = 'plan_stall_guard_enabled'
STATES = ('pending', 'dispatched', 'done', 'waiting_ron', 'dropped')
UNCHANGED_LIMIT = 2
MAX_UNITS = 200
MAX_ID = 64
MAX_TITLE = 300
MARKER = '[Plan check]'

_SID_RE = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
_lock = threading.Lock()          # one writer at a time: read-modify-write of a record
_inflight: set = set()            # sessions with a check thread running (no overlap)


def enabled(config: Optional[Mapping[str, Any]]) -> bool:
    """Default ON: the guard is inert for any session that never writes a plan."""
    return bool((config or {}).get(CONFIG_KEY, True))


def plan_dir() -> Path:
    """Sibling to `DATA_DIR` (`data/projects/`), never inside it. Same
    resolution as mc.midturn_rollover._log_dir."""
    from mc import memory as _mem
    try:
        base = _mem.DATA_DIR.parent
    except Exception:
        base = Path(__file__).resolve().parent.parent / 'data'
    return base / 'plan_records'


def plan_path(session_id: str, base: Optional[Path] = None) -> Path:
    """The record's file. Raises ValueError for an id that is not a plain token
    (a path component from a URL must never address a file)."""
    if not isinstance(session_id, str) or not _SID_RE.match(session_id):
        raise ValueError('invalid session id')
    return (base if base is not None else plan_dir()) / f'{session_id}.json'


def has_plan(session_id: str, base: Optional[Path] = None) -> bool:
    try:
        return plan_path(session_id, base).is_file()
    except (ValueError, OSError):
        return False


def read(session_id: str, base: Optional[Path] = None) -> Optional[dict]:
    """The record, or None when absent or unreadable. Never raises for a bad file."""
    path = plan_path(session_id, base)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        _log(f'[plan-record] unreadable plan for {session_id[:12]}: {e}', flush=True)
        return None
    return data if isinstance(data, dict) and isinstance(data.get('units'), list) else None


def normalize_units(units: Any) -> Tuple[Optional[list], str]:
    """(clean units, '') or (None, reason). Keeps only the known keys."""
    if not isinstance(units, list):
        return None, 'units must be a list'
    if len(units) > MAX_UNITS:
        return None, f'too many units (max {MAX_UNITS})'
    out, seen = [], set()
    for i, u in enumerate(units):
        if not isinstance(u, dict):
            return None, f'unit {i} must be an object'
        uid, title = u.get('id'), u.get('title', '')
        if not isinstance(uid, str) or not uid.strip() or len(uid) > MAX_ID:
            return None, f'unit {i}: id must be a non-empty string up to {MAX_ID} chars'
        if uid in seen:
            return None, f'duplicate unit id {uid!r}'
        seen.add(uid)
        if not isinstance(title, str) or len(title) > MAX_TITLE:
            return None, f'unit {uid!r}: title must be text up to {MAX_TITLE} chars'
        if u.get('state') not in STATES:
            return None, f'unit {uid!r}: state must be one of {", ".join(STATES)}'
        clean = {'id': uid, 'title': title, 'state': u['state']}
        child = u.get('child_session_id')
        if child not in (None, ''):
            if not isinstance(child, str) or not _SID_RE.match(child):
                return None, f'unit {uid!r}: child_session_id must be a session id'
            clean['child_session_id'] = child
        out.append(clean)
    return out, ''


def units_hash(units: list) -> str:
    """Identity of the plan for the loop guard: ids, states, children (not titles)."""
    key = [(u.get('id'), u.get('state'), u.get('child_session_id', '')) for u in units]
    return hashlib.sha1(json.dumps(key).encode('utf-8')).hexdigest()[:16]


def _guard_of(plan: Optional[dict]) -> dict:
    g = (plan or {}).get('guard')
    return g if isinstance(g, dict) else {}


def _save(session_id: str, plan: dict, base: Optional[Path]) -> None:
    path = plan_path(session_id, base)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, json.dumps(plan, indent=2))


def write(session_id: str, project_id: str, units: Any,
          base: Optional[Path] = None) -> Tuple[Optional[dict], str]:
    """Replace the session's plan. (record, '') or (None, reason); nothing is
    written on a refusal. The server-owned `guard` survives a write that leaves
    the plan unchanged and is cleared by one that changes it (progress re-arms)."""
    clean, err = normalize_units(units)
    if clean is None:
        return None, err
    with _lock:
        guard = _guard_of(read(session_id, base))
        if guard.get('hash') != units_hash(clean):
            guard = {}
        plan = {'session_id': session_id, 'project_id': project_id,
                'updated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'units': clean}
        if guard:
            plan['guard'] = guard
        _save(session_id, plan, base)
    return plan, ''


def is_stalled(session_id: str, base: Optional[Path] = None) -> bool:
    """True while the loop guard has stopped re-prompting an unchanged plan.
    The Floor can read this later; GET .../plan already returns it."""
    try:
        plan = read(session_id, base)
    except ValueError:
        return False
    if plan is None:
        return False
    guard = _guard_of(plan)
    return bool(guard.get('stalled')) and guard.get('hash') == units_hash(plan['units'])


def live_children(session_id: str, sessions: Mapping[str, Any], plan: Optional[dict] = None) -> list:
    """Ids of sessions this one spawned (or named in its plan) that are still in
    flight: running, or parked on a question to a person."""
    named = {u.get('child_session_id') for u in (plan or {}).get('units', []) if u.get('child_session_id')}
    out = []
    for sid, s in list(sessions.items()):
        if sid == session_id or not isinstance(s, dict):
            continue
        if not (s.get('_spawned_by') == session_id or s.get('_notify_session') == session_id
                or sid in named):
            continue
        if s.get('status') == 'running' or s.get('waiting_for_question'):
            out.append(sid)
    return out


def _message(pending: list) -> str:
    return (f'{MARKER} {len(pending)} unit(s) still pending and nothing is in flight: '
            f'{", ".join(pending)}. Dispatch the next one, mark it done/dropped/waiting_ron, '
            f'or say why it is blocked. (Plan record: PUT /api/project/<project_id>/agent/'
            f'<your_session_id>/plan with the full units list.)')


def check_turn_end(session: dict, sessions: Mapping[str, Any], config: Optional[Mapping[str, Any]],
                   deliver: Callable[[dict, str], Tuple[bool, str]], *,
                   extra_in_flight: Optional[Callable[[dict], int]] = None,
                   base: Optional[Path] = None) -> str:
    """Run the stop check for one session whose turn just ended. Returns why it
    did or did not fire: sent | stalled | deliver_failed | disabled | no_plan |
    nothing_pending | waiting_ron | child_in_flight | not_idle."""
    if not enabled(config):
        return 'disabled'
    sid = session.get('session_id') or ''
    plan = read(sid, base)
    if plan is None:
        return 'no_plan'
    if session.get('status') not in ('idle', 'completed') or session.get('waiting_for_question'):
        return 'not_idle'
    units = plan['units']
    pending = [u['id'] for u in units if u.get('state') == 'pending']
    if not pending:
        return 'nothing_pending'
    if any(u.get('state') == 'waiting_ron' for u in units):
        return 'waiting_ron'
    in_flight = len(live_children(sid, sessions, plan))
    if extra_in_flight is not None:
        in_flight += int(extra_in_flight(session) or 0)
    if in_flight:
        return 'child_in_flight'
    with _lock:
        fresh = read(sid, base) or plan
        guard = _guard_of(fresh)
        h = units_hash(fresh['units'])
        unchanged = (int(guard.get('unchanged', 0)) + 1) if guard.get('hash') == h else 0
        if unchanged >= UNCHANGED_LIMIT:
            if not guard.get('stalled'):
                _log(f'[plan-record] {sid[:12]} stalled: {len(pending)} pending unit(s), plan '
                     f'unchanged across {UNCHANGED_LIMIT} plan checks; not re-prompting', flush=True)
            fresh['guard'] = {**guard, 'hash': h, 'unchanged': unchanged, 'stalled': True}
            _save(sid, fresh, base)
            return 'stalled'
    ok, err = deliver(session, _message(pending))
    if not ok:
        _log(f'[plan-record] plan check for {sid[:12]} not delivered: {err}', flush=True)
        return 'deliver_failed'
    with _lock:
        fresh = read(sid, base) or plan
        fresh['guard'] = {'hash': h, 'unchanged': unchanged, 'stalled': False,
                          'checks_sent': int(guard.get('checks_sent', 0)) + 1,
                          'last_check_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
        _save(sid, fresh, base)
    return 'sent'


def on_turn_end(session: dict, sessions: Mapping[str, Any], config: Optional[Mapping[str, Any]],
                deliver: Callable[[dict, str], Tuple[bool, str]], *,
                extra_in_flight: Optional[Callable[[dict], int]] = None,
                base: Optional[Path] = None, spawn: Any = threading.Thread) -> bool:
    """The single call site for the turn boundary. Cheap gate here (flag + one
    stat for the record), then the check itself on a daemon thread so the reader
    thread, which holds the project lock, never waits on a follow-up delivery.
    True when a check was scheduled. Never raises."""
    try:
        if not enabled(config):
            return False
        sid = session.get('session_id') or ''
        if not sid or not has_plan(sid, base):
            return False
        with _lock:
            if sid in _inflight:
                return False
            _inflight.add(sid)

        def _run():
            try:
                check_turn_end(session, sessions, config, deliver,
                               extra_in_flight=extra_in_flight, base=base)
            except Exception as e:
                _log(f'[plan-record] plan check failed for {sid[:12]}: {e}', flush=True)
            finally:
                with _lock:
                    _inflight.discard(sid)

        spawn(target=_run, daemon=True, name='plan-stall-check').start()
        return True
    except Exception as e:
        _log(f'[plan-record] turn-end hook failed: {e}', flush=True)
        return False
