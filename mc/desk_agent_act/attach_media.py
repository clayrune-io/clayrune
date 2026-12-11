"""Attach a file from the media library to a post."""
from __future__ import annotations

from mc import desk, desk_pieces as pieces
from mc.desk_agent_act import base

USAGE = ('{"verb": "attach_media", "piece_id": "<id>", "path": "<a path from "library">"}: '
         'attach that library picture or video to a post. The file itself is never deleted or changed.')


def apply(ctx: base.Ctx, args: dict) -> dict:
    piece = base.read_piece(ctx, args.get('piece_id'))
    base.refuse_locked(piece)
    path = base.text(args, 'path') or ''
    if path not in ctx.library:
        raise pieces.PieceError('that file is not in the library list you were shown')
    asset_id = desk._new_id('asset')
    updated = pieces.add_asset(piece['id'], path=path, asset_id=asset_id)
    asset = next(a for a in updated['assets'] if a['id'] == asset_id)
    return {'summary': f'attached "{asset["title"]}" to "{base.title_of(piece)}"',
            'target': {'piece_id': piece['id']}, 'before': {}, 'after': {'asset_id': asset_id, 'path': path}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    piece = base.reload(receipt['target']['piece_id'])
    if not any(a.get('id') == receipt['after']['asset_id'] for a in piece.get('assets') or []):
        raise base.changed_since('the attachments')
    base.refuse_locked(piece)       # removing media withdraws an approval, which is never the agent's doing
    pieces.remove_asset(piece['id'], receipt['after']['asset_id'])
