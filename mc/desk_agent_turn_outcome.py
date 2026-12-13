"""What became of a change one reply of the Desk conversation proposed.

Saved on the agent's turn as `outcome`, so a reload still says what happened:

  {'kind': 'change', 'status': 'proposed' | 'applied' | 'failed', 'summary', 'note'}
  {'kind': 'revise', 'status': 'proposed' | 'sending' | 'sent' | 'failed', 'session_id'?}

The page applies a scene change through its own routes, so only the page knows the
result and reports it here (the successor of the old storyboard box's
`/api/desk/storyboard/chat/status`). A writer instruction is different: the
server records that it was sent, at dispatch (`desk_revise_turn`), so the page can
report only that its send failed, and never moves a reply to `sent`. A report changes
this record and nothing else. A change the server refused is `failed` from the
start. An article proposal keeps its status on `proposal` (`desk_article_chat`)."""
from __future__ import annotations

from typing import Callable

from mc import desk
from mc import desk_agent_thread_store as threads
from mc.desk_pieces import PieceError

MAX_NOTE = 300

# kind -> (what a report may say, the states a report may move from)
_MOVES = {
    'change': (('applied', 'failed'), ('proposed',)),   # applied or not once, as the old box
    'revise': (('failed',), ('proposed', 'failed')),   # the button stays after a failure
}


def proposed(kind: str, **more) -> dict:
    return {'kind': kind, 'status': 'proposed', **more}


def rejected(why: str) -> dict:
    """A scene change the server refused: carried beside the prose, never inside it."""
    return {'kind': 'change', 'status': 'failed', 'note': why[:MAX_NOTE]}


def history_suffix(turn: dict) -> str:
    """What the model is told about an earlier reply, so it does not believe a
    change happened that did not."""
    record = turn.get('outcome')
    if not isinstance(record, dict) or record.get('status') != 'failed':
        return ''
    # "the whole change" because a model read the bare note as "some scenes were
    # dropped" and told the user part of it had landed (2026-12-12).
    what = ('change not applied, the whole change was refused and nothing on the storyboard changed'
            if record.get('kind') == 'change' else 'instruction not sent')
    note = record.get('note')
    return f' [{what}: {note}]' if note else f' [{what}]'


def report(project_id: str, body, load_project: Callable[[str], dict | None]) -> dict:
    if not isinstance(body, dict) or set(body) - {'agent_ref', 'turn_id', 'status', 'note'}:
        raise PieceError('send only agent_ref, turn_id, status, and note', 400)
    ref, turn_id, status = (body.get(k) for k in ('agent_ref', 'turn_id', 'status'))
    if not all(isinstance(v, str) and v for v in (ref, turn_id, status)):
        raise PieceError('agent_ref, turn_id and status are required', 400)
    if not load_project(project_id):
        raise PieceError('project not found', 404)
    with desk._store_lock:
        store = desk._read_store(strict=True)
        thread = threads.record(store, project_id, str(ref))
        turn = next((t for t in thread['chat'] if t['id'] == turn_id), None) if thread else None
        record = turn.get('outcome') if turn else None
        if not isinstance(record, dict) or record.get('kind') not in _MOVES:
            raise PieceError('that reply has no change to report on', 404)
        says, moves_from = _MOVES[record['kind']]
        if status not in says:
            raise PieceError(f'status must be one of: {", ".join(says)}', 400)
        if record.get('status') in moves_from:
            record['status'] = status
            note = str(body.get('note') or '')[:MAX_NOTE]
            if status == 'failed' and note:
                record['note'] = note
            else:
                record.pop('note', None)
            desk._write_store(store)
        return {'outcome': dict(record)}
