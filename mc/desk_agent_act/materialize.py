"""Turn one saved campaign suggestion into a post."""
from __future__ import annotations

from mc import desk, desk_pieces as pieces
from mc import desk_suggestion_pieces as suggestions
from mc.core import now_iso
from mc.desk_agent_act import base

USAGE = ('{"verb": "materialize", "campaign_id": "<id>", "title": "<the saved suggestion\'s title, exactly>", '
         '"channel_id": "<optional account id of that suggestion>", "as": "<optional short name for the post>"}: '
         'accept a suggestion that is waiting in "waiting_suggestions" and make it a post.')


def apply(ctx: base.Ctx, args: dict) -> dict:
    camp = base.read_campaign(ctx, args.get('campaign_id'))
    title = base.text(args, 'title') or ''
    channel = args.get('channel_id')
    if channel is not None and not isinstance(channel, str):
        raise pieces.PieceError('"channel_id" must be text')
    started = now_iso()
    made = suggestions.materialize(camp['id'], title, channel)
    ctx.remember(args.get('as'), made['id'], piece=True)
    created = (made.get('createdAt') or '') >= started
    return {'summary': f'accepted the suggestion "{base.title_of(made)}"', 'target': {'piece_id': made['id']},
            'before': {}, 'after': {'created': created, 'campaign_id': camp['id']},
            'note': None if created else 'it had already been accepted, so nothing new was made'}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    if not receipt['after'].get('created'):
        raise pieces.PieceError('this suggestion was accepted before I ran, so there is nothing of mine to undo', 409)
    pid = receipt['target']['piece_id']
    with desk._store_lock:
        store = desk._read_store()
        piece = (store.get('pieces') or {}).get(pid)
        if piece is None:
            raise pieces.PieceError('that post is gone', 404)
        if piece.get('updated_at') != receipt['stamp']:
            raise base.changed_since('this post (undo the later changes to it first)')
        base.refuse_locked(piece)
        # Put the suggestion back on Calendar Home, not into "already used".
        refs = ((store.get('campaigns') or {}).get(receipt['after']['campaign_id']) or {}).get('suggestion_pieces') or {}
        for fingerprint in [k for k, v in refs.items() if v == pid]:
            del refs[fingerprint]
        pieces._delete_piece_locked(store, pid)
        desk._write_store(store)
