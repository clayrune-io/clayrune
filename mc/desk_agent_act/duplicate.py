"""Copy a post into a new draft (text and media references; no time, no approval)."""
from __future__ import annotations

from mc import desk_piece_duplicate as dup
from mc import desk_pieces as pieces
from mc.desk_agent_act import base

USAGE = ('{"verb": "duplicate", "piece_id": "<id>", "as": "<optional short name for the copy>"}: '
         'copy a post into a new draft in the same campaign. The copy carries no time and no approval.')


def apply(ctx: base.Ctx, args: dict) -> dict:
    source = base.read_piece(ctx, args.get('piece_id'))
    copy = dup.duplicate_post(source['id'])
    ctx.remember(args.get('as'), copy['id'], piece=True)
    return {'summary': f'copied "{base.title_of(source)}"', 'target': {'piece_id': copy['id']},
            'before': {}, 'after': {'created': True, 'title': copy['title'], 'copy_of': source['id']}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    pid = receipt['target']['piece_id']
    piece = base.reload(pid)
    if piece.get('updated_at') != receipt['stamp']:
        raise base.changed_since('this copy (undo the later changes to it first)')
    if any(v.get('state') not in dup._DISCARDABLE for v in piece.get('versions') or []):
        raise pieces.PieceError('this copy has moved on since I made it: delete it from the post', 409)
    pieces.delete_piece(pid)
