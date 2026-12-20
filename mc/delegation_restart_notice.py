"""Tell a parent that a server restart cut off an agent it dispatched.

The boot reconcile (`server._reconcile_pending_agent_log_entries`) flips rows left
`in_progress` by the previous server to `interrupted`. Only a live session's end
path ever told the spawner anything, so a parent that asked for a callback waited
for good. The reconcile notes each flipped row here; `deliver` runs as its own boot
phase, after the delivery store exists and after the replay of completions the
previous server still owed: a child whose result is on disk gets that result, not
this notice.

The notice goes through the same durable outbox as an ordinary finish, under the
child's turn id, so a repeat is a no-op. A crash between the flip and `deliver`
loses the notice (the queue is in memory).
"""
from __future__ import annotations

import threading
from typing import Any

from mc.core import _log
from mc.delegation_delivery import WAKE_NOT_OWED_KEY, event_id_for_turn

_lock = threading.Lock()
_pending: list[tuple[str, dict[str, Any]]] = []


def wake_owed(row: dict[str, Any]) -> bool:
    """Whether the cut-off turn in `row` still owed its spawner a callback.

    Not owed: no spawner (or the row itself), an off-the-record chat, a workflow
    step (`mc.workflows.adopt_on_startup` owns those), a turn the human typed into
    a finished child (MC-970), and a Desk job: the Desk takes one result per
    dispatch, and a resumed child still has that one to send.
    """
    from mc.desk_dispatch_owner import is_desk_sink
    parent = (row.get('spawned_by_session_id') or '').strip()
    child = (row.get('session_id') or '').strip()
    return bool(parent and child and parent != child
                and not row.get('incognito')
                and not row.get(WAKE_NOT_OWED_KEY)
                and row.get('trigger_type') != 'workflow'
                and not is_desk_sink(parent))


def note(project_id: str, rows: list[dict[str, Any]]) -> None:
    """Remember the rows the reconcile has just flipped."""
    with _lock:
        _pending.extend((project_id, dict(row)) for row in rows if wake_owed(row))


def _still_cut_off(ar: Any, project_id: str, row: dict[str, Any]) -> bool:
    """False when the turn already reported (a live chat that sits idle between
    turns keeps an `in_progress` row), or when something has picked the child up
    since the flip: a replayed or still owed completion, a chat restored to wait
    for its usage reset, a resume."""
    from mc import agent_shim_completion
    sid = row['session_id']
    if sid in ar.agent_sessions or agent_shim_completion.is_owed(sid):
        return False
    reported = (event_id_for_turn(sid, row.get('delegation_turn', 1)), project_id,
                row['spawned_by_session_id'].strip())
    store = ar._delivery_store
    if store is not None and (store.committed_payload(*reported)
                              or store.completion_source_payload(*reported)):
        return False
    current = next((r for r in ar._load_agent_log(project_id) if r.get('session_id') == sid), None)
    return bool(current and current.get('status') == 'interrupted'
                and current.get('delivery_attempt_id') == row.get('delivery_attempt_id'))


def _summary(project_id: str, row: dict[str, Any]) -> str:
    sid, parent = row['session_id'], row['spawned_by_session_id'].strip()
    native = row.get('claude_session_id') or row.get('provider_session_id') or ''
    return (
        "The Clayrune server restarted while this agent was still working, so it was "
        "cut off mid-turn. Its work so far is saved; it is not running now. To resume "
        f"it, send it a message: POST /api/project/{project_id}/agent/send with "
        f'{{"session_id":"{sid}","message":"continue","notify_session":"{parent}"}} '
        "(naming notify_session asks for a callback when it finishes)."
        + (f" Native session id: {native}." if native else ""))


def deliver() -> int:
    """Boot phase: one notice per noted row. Never raises; one failing row does not
    stop the next."""
    from mc.blueprints import agent_routes as ar
    with _lock:
        rows, _pending[:] = list(_pending), []
    sent = 0
    for project_id, row in rows:
        try:
            if not _still_cut_off(ar, project_id, row):
                continue
            child = {
                'session_id': row['session_id'], 'project_id': project_id,
                'task': row.get('task', ''), 'status': 'interrupted',
                'provider': row.get('provider') or 'claude',
                'agent_model': row.get('agent_model', ''),
                'character': row.get('character'),
                '_delegation_turn': row.get('delegation_turn', 1),
            }
            sent += bool(ar._notify_agent_spawner(
                project_id, row['spawned_by_session_id'].strip(), child, _summary(project_id, row)))
        except Exception as e:
            _log(f"[restart-notice] {str(row.get('session_id'))[:12]}: {type(e).__name__}: {e}")
    return sent
