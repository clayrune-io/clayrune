"""Persistent project-and-agent conversations inside the atomic Desk store."""
from __future__ import annotations

from mc import desk
from mc.desk_store_guard import StoreUnreadable

MAX_TURNS = 100
STORE_KEY = 'agent_threads'


def _unreadable(label: str) -> StoreUnreadable:
    path = desk.STORE_PATH
    return StoreUnreadable(f'{label} in the Desk store is unreadable', path.name if path else 'desk.json')


def _object(value, label: str) -> dict:
    if not isinstance(value, dict):
        raise _unreadable(label)
    return value


def record(store: dict, project_id: str, agent_ref: str, *, create: bool = False) -> dict | None:
    """Read one record within the caller's Desk lock/transaction."""
    threads = _object(store.get(STORE_KEY, {}), 'agent_threads')
    project = _object(threads.get(project_id, {}), 'project threads')
    if agent_ref in project:
        thread = _object(project[agent_ref], 'agent thread')
        turns = thread.get('chat')
        if (thread.get('project_id') != project_id or not isinstance(turns, list)
                or any(not isinstance(turn, dict) or not isinstance(turn.get('id'), str)
                       or not isinstance(turn.get('place'), dict)
                       for turn in turns)):
            raise _unreadable('agent thread')
        if not isinstance(thread.get('dispatch_sessions', {}), dict):
            raise _unreadable('dispatch sessions')
        if not isinstance(thread.get('dispatch_receipts', []), list):
            raise _unreadable('dispatch receipts')
        return thread
    if not create:
        return None
    store[STORE_KEY] = threads
    threads[project_id] = project
    thread = {'project_id': project_id, 'chat': []}
    project[agent_ref] = thread
    return thread


def append_turns(rec: dict, turns: list[dict]) -> None:
    rec['chat'] = (rec['chat'] + turns)[-MAX_TURNS:]
