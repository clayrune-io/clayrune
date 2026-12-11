"""Put a post on one more of the campaign's accounts (adds an empty draft version)."""
from __future__ import annotations

from mc import desk, desk_pieces as pieces
from mc import desk_version_discard as discard
from mc.desk_agent_act import base

USAGE = ('{"verb": "attach_account", "piece_id": "<id>", "account_id": "<an account id from "accounts">", '
         '"as": "<optional short name for the new version>"}: add that account to a post as a new draft version.')


def apply(ctx: base.Ctx, args: dict) -> dict:
    piece = base.read_piece(ctx, args.get('piece_id'))
    base.refuse_locked(piece)
    account = ctx.name(args.get('account_id')) or ''
    if account not in ctx.accounts:
        raise pieces.PieceError('that is not one of the accounts you were shown')
    with desk._store_lock:
        camp = (desk._read_store().get('campaigns') or {}).get(piece.get('campaign_id')) or {}
    chosen = (camp.get('plan') or {}).get('accounts') or []
    if chosen and account not in chosen:
        raise pieces.PieceError('this campaign does not post on that account; only its owner changes that', 409)
    before = {v['id'] for v in piece.get('versions') or []}
    updated = pieces.add_version(piece['id'], account)
    made = next(v for v in updated['versions'] if v['id'] not in before)
    ctx.remember(args.get('as'), made['id'], piece=False)
    return {'summary': f'added the {account} account to "{base.title_of(piece)}"',
            'target': {'piece_id': piece['id'], 'version_id': made['id']},
            'before': {}, 'after': {'account_id': account}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    piece = base.reload(receipt['target']['piece_id'])
    ver = base.version_of(piece, receipt['target']['version_id'])
    if (ver.get('body') or '').strip():
        raise base.changed_since('this version (it has text now)')
    discard.discard_version(piece['id'], ver['id'], expect_account=receipt['after']['account_id'])
