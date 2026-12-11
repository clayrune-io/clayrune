"""Take back one action of a turn (contract 2.4).

Runs the action's own inverse through the same library, as a person's write, and only
if what it changed still says what the agent left there. Whoever calls this
(`desk_agent_act_undo_routes`) has already shown the caller is a person."""
from __future__ import annotations

from mc.desk_agent_act import base, journal, registry
from mc.desk_pieces import PieceError


def run(ctx: base.Ctx, items: list[dict], act_id: str) -> dict:
    """Undo `act_id` among the turn's receipts, change that receipt in place and return it.
    Raises PieceError: 404 no such action, 409 it cannot be undone now."""
    item = journal.find({'items': items}, act_id)
    if item is None:
        raise PieceError('that action is not in this reply', 404)
    if item['status'] == 'undone':
        raise PieceError('that action was already undone', 409)
    if item['status'] != 'applied':
        raise PieceError('only an action that was done can be undone', 409)
    mod = registry.get(item['verb'])
    if mod is None:
        raise PieceError('that kind of action is not available any more', 409)
    piece_id = item['target'].get('piece_id')
    later = items[items.index(item) + 1:]
    if any(i['status'] == 'applied' and i['target'].get('piece_id') == piece_id for i in later):
        raise PieceError('undo the later changes to this post first', 409)
    mod.undo(ctx, item)
    item['status'] = 'undone'
    stamp = base.stamp(piece_id) if piece_id else None
    journal.refresh_stamps(items, piece_id, stamp)
    return item
