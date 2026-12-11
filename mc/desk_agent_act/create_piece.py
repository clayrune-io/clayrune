"""Start a new post (or article, video, image) in a campaign, or loose."""
from __future__ import annotations

from mc import desk_pieces as pieces
from mc.desk_agent_act import base

USAGE = ('{"verb": "create_piece", "kind": "post" | "article" | "video" | "image", "title": "<name>", '
         '"campaign_id": "<optional campaign id; leave out for a post in no campaign>", "body": "<optional text>", '
         '"planned_at": "<optional ISO 8601 time, in the future>", "as": "<optional short name to refer to it later in this reply>"}: '
         'make a new piece. It starts as a draft with no account; add one with attach_account.')


def apply(ctx: base.Ctx, args: dict) -> dict:
    campaign_id = None
    if args.get('campaign_id') is not None:
        camp = base.read_campaign(ctx, args.get('campaign_id'))
        if camp.get('state') == 'dropped':
            raise pieces.PieceError('that campaign was dropped; restore it before adding a post', 409)
        campaign_id = camp['id']
    body = base.short_text(args.get('body') or '', 'the text')
    planned = base.future_time(args.get('planned_at'), 'the planned time')
    made = pieces.create_piece(campaign_id, args.get('kind') or '', base.text(args, 'title', required=False) or '',
                               project_id=ctx.project_id, body=body, planned_at=planned)
    ctx.remember(args.get('as'), made['id'], piece=True)
    return {'summary': f'started {made["kind"]} "{base.title_of(made)}"',
            'target': {'piece_id': made['id']}, 'before': {}, 'after': {'created': True, 'title': made['title']}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    pid = receipt['target']['piece_id']
    piece = base.reload(pid)
    if piece.get('updated_at') != receipt['stamp']:
        raise base.changed_since('this post (undo the later changes to it first)')
    base.refuse_locked(piece)
    pieces.delete_piece(pid)
