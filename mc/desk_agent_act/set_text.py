"""Replace a post's shared text, or one version's own text."""
from __future__ import annotations

from mc import desk_pieces as pieces
from mc.desk_agent_act import base

USAGE = ('{"verb": "set_text", "piece_id": "<id>", "version_id": "<optional: one account\'s own text>", '
         '"value": "<the whole new text>"}: replace the text of a post (shared text, or that version\'s).')


def _current(piece: dict, version_id) -> str:
    if version_id:
        return base.version_of(piece, version_id).get('body') or ''
    return piece.get('body') or ''


def apply(ctx: base.Ctx, args: dict) -> dict:
    piece = base.read_piece(ctx, args.get('piece_id'))
    base.refuse_locked(piece)
    base.refuse_open_in_editor(ctx, piece)
    value = base.short_text(args.get('value'), 'the new text')
    vid = ctx.name(args.get('version_id'))
    before = base.short_text(_current(piece, vid), 'the current text')
    if vid:
        pieces.update_version(piece['id'], vid, {'body': value}, human=False, person=False)
    else:
        pieces.update_piece(piece['id'], {'body': value}, person=False)
    after = _current(base.reload(piece['id']), vid)
    return {'summary': f'changed the text of "{base.title_of(piece)}"',
            'target': {'piece_id': piece['id'], 'version_id': vid},
            'before': {'text': before}, 'after': {'text': after}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    piece = base.reload(receipt['target']['piece_id'])
    vid = receipt['target'].get('version_id')
    if _current(piece, vid) != receipt['after']['text']:
        raise base.changed_since('the text')
    base.refuse_locked(piece)
    if vid:
        pieces.update_version(piece['id'], vid, {'body': receipt['before']['text']}, human=True, person=True)
    else:
        pieces.update_piece(piece['id'], {'body': receipt['before']['text']}, person=True)
