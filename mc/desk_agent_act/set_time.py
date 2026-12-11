"""Move a post, or one account's version of it, to a time."""
from __future__ import annotations

from mc import desk_pieces as pieces
from mc.desk_agent_act import base

USAGE = ('{"verb": "set_time", "piece_id": "<id>", "version_id": "<optional: one account\'s send time>", '
         '"at": "<ISO 8601 time with offset, in the future; null clears it>"}: set when a post is planned '
         '(no version_id) or when one account\'s version goes out.')


def _current(piece: dict, version_id):
    if version_id:
        return base.version_of(piece, version_id).get('scheduled_at') or None
    return piece.get('planned_at') or None


def apply(ctx: base.Ctx, args: dict) -> dict:
    piece = base.read_piece(ctx, args.get('piece_id'))
    base.refuse_locked(piece)
    base.refuse_open_in_editor(ctx, piece)
    at = base.future_time(args.get('at'), 'the time')
    vid = ctx.name(args.get('version_id'))
    before = _current(piece, vid)
    if vid:
        pieces.update_version(piece['id'], vid, {'scheduled_at': at}, human=False, person=False)
    else:
        pieces.update_piece(piece['id'], {'planned_at': at}, person=False)
    return {'summary': f'set the time of "{base.title_of(piece)}"' + (f' to {at}' if at else ' to none'),
            'target': {'piece_id': piece['id'], 'version_id': vid},
            'before': {'at': before}, 'after': {'at': _current(base.reload(piece['id']), vid)}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    piece = base.reload(receipt['target']['piece_id'])
    vid = receipt['target'].get('version_id')
    if _current(piece, vid) != receipt['after']['at']:
        raise base.changed_since('the time')
    base.refuse_locked(piece)
    back = receipt['before']['at']        # restoring a time that has since passed is allowed
    if vid:
        pieces.update_version(piece['id'], vid, {'scheduled_at': back}, human=True, person=True)
    else:
        pieces.update_piece(piece['id'], {'planned_at': back}, person=True)
