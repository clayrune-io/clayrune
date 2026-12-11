"""Rename a post."""
from __future__ import annotations

from mc import desk_pieces as pieces
from mc.desk_agent_act import base

USAGE = '{"verb": "set_title", "piece_id": "<id>", "value": "<the new title>"}: rename a post.'


def apply(ctx: base.Ctx, args: dict) -> dict:
    piece = base.read_piece(ctx, args.get('piece_id'))
    base.refuse_locked(piece)
    value = base.text(args, 'value')
    before = piece.get('title') or ''
    updated = pieces.update_piece(piece['id'], {'title': value}, person=False)
    return {'summary': f'renamed "{base.title_of(piece)}"', 'target': {'piece_id': piece['id']},
            'before': {'title': before}, 'after': {'title': updated['title']}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    piece = base.reload(receipt['target']['piece_id'])
    if (piece.get('title') or '') != receipt['after']['title']:
        raise base.changed_since('the title')
    base.refuse_locked(piece)
    if receipt['before']['title']:
        pieces.update_piece(piece['id'], {'title': receipt['before']['title']}, person=True)
    else:
        raise base.changed_since('the title (it was unnamed before, and a name cannot be removed)')
