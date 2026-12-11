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
    key, ref = base.target_ref(item['target'])
    later = items[items.index(item) + 1:]
    if any(i['status'] == 'applied' and base.target_ref(i['target']) == (key, ref) for i in later):
        raise PieceError('undo the later changes to this post first' if key == 'piece_id'
                         else 'undo the later changes to this campaign first', 409)
    mod.undo(ctx, item)
    item['status'] = 'undone'
    journal.refresh_stamps(items, ref, base.target_stamp(key, ref), key=key)
    return item
