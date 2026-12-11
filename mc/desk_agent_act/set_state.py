"""Move one version between "draft" and "planned". Nothing past that is the agent's."""
from __future__ import annotations

from mc import desk_pieces as pieces
from mc.desk_agent_act import base

# The only states this action writes, and the only ones it moves a version out of. A
# version further along (in review, approved, sent, skipped, archived) belongs to the person.
STATES = ('drafting', 'planned')

USAGE = ('{"verb": "set_state", "piece_id": "<id>", "version_id": "<id>", "state": "drafting" | "planned"}: '
         'mark a draft version as still being drafted, or as planned.')


def apply(ctx: base.Ctx, args: dict) -> dict:
    piece = base.read_piece(ctx, args.get('piece_id'))
    base.refuse_locked(piece)
    state = args.get('state')
    if state not in STATES:
        raise pieces.PieceError(f'state must be one of {", ".join(STATES)}')
    ver = base.version_of(piece, ctx.name(args.get('version_id')))
    if ver.get('state') not in STATES:
        raise pieces.PieceError(f'this version is {ver.get("state")}; only you move it from there', 409)
    pieces.update_version(piece['id'], ver['id'], {'state': state}, human=False, person=False)
    return {'summary': f'marked a version of "{base.title_of(piece)}" as {state}',
            'target': {'piece_id': piece['id'], 'version_id': ver['id']},
            'before': {'state': ver['state']}, 'after': {'state': state}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    piece = base.reload(receipt['target']['piece_id'])
    ver = base.version_of(piece, receipt['target']['version_id'])
    if ver.get('state') != receipt['after']['state']:
        raise base.changed_since('the state')
    base.refuse_locked(piece)
    pieces.update_version(piece['id'], ver['id'], {'state': receipt['before']['state']}, human=True, person=True)
