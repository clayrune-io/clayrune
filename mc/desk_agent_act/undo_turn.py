"""Undo one action on a saved Desk turn (contract 2.4, 2.5).

The receipts are `acts.items` on the agent's turn. The library functions an undo
calls take the Desk store lock themselves (a plain Lock), so the store is read, the
lock released for the undo, and the turn written back under it again. One undo runs
at a time, so a double click cannot undo twice."""
from __future__ import annotations

import copy
import threading
from typing import Callable

from mc import desk
from mc import desk_agent_thread_store as threads
from mc.desk_agent_act import base, undo
from mc.desk_pieces import PieceError

_serial = threading.Lock()


def _turn(store: dict, project_id: str, ref: str, turn_id: str) -> dict:
    thread = threads.record(store, project_id, ref)
    turn = next((t for t in thread['chat'] if t['id'] == turn_id), None) if thread else None
    if not turn or not isinstance(turn.get('acts'), dict):
        raise PieceError('that reply has no actions to undo', 404)
    return turn


def run(project_id: str, turn_id: str, act_id: str, body, load_project: Callable[[str], dict | None]) -> dict:
    if not isinstance(body, dict) or set(body) - {'agent_ref'}:
        raise PieceError('send only agent_ref', 400)
    ref = body.get('agent_ref')
    if not isinstance(ref, str) or not ref:
        raise PieceError('agent_ref is required', 400)
    if not load_project(project_id):
        raise PieceError('project not found', 404)
    with _serial:
        with desk._store_lock:
            turn = _turn(desk._read_store(strict=True), project_id, ref, turn_id)
            items = copy.deepcopy(turn['acts'].get('items') or [])
            place = dict(turn.get('place') or {})
        item = undo.run(base.Ctx(project_id=project_id, place=place), items, act_id)
        with desk._store_lock:
            store = desk._read_store(strict=True)
            turn = _turn(store, project_id, ref, turn_id)
            turn['acts'] = {**turn['acts'], 'items': items}
            desk._write_store(store)
            return {'acts': copy.deepcopy(turn['acts']), 'undone': item}
