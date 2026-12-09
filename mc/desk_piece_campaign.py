"""Project ownership and campaign assignment for posts."""
from __future__ import annotations

from typing import Callable

from mc import desk_autopilot, desk_withdrawal


NO_CAMPAIGN_HANDOFF = 'This post has no campaign yet; add it to one before handing work to another agent.'


def project_for_create(
    store: dict, campaign_id: str | None, project_id: str | None,
    load_project: Callable[[str], dict | None] | None = None,
) -> str | None:
    from mc.desk_pieces import PieceError, _campaign_of
    if campaign_id is not None:
        return _campaign_of(store, campaign_id).get('project_id')
    if not isinstance(project_id, str) or not project_id.strip():
        raise PieceError('project_id is required for a post without a campaign')
    if load_project is not None and load_project(project_id) is None:
        raise PieceError('project not found', 404)
    return project_id


def move(store: dict, piece: dict, campaign_id: str | None) -> None:
    """Change the label under the store lock and withdraw its release state."""
    from mc.desk_pieces import SENT_STATES, PieceError, _campaign_of
    if campaign_id is not None and not isinstance(campaign_id, str):
        raise PieceError('campaign_id must be a campaign id or null')
    if piece.get('campaign_id') == campaign_id:
        return
    if campaign_id is not None:
        campaign = _campaign_of(store, campaign_id)
        if campaign.get('project_id') != piece.get('project_id'):
            raise PieceError('campaign not found on this project', 404)
        if campaign.get('state') == 'dropped':
            raise PieceError('restore this campaign before adding a post', 409)
    versions = piece.get('versions') or []
    if any(version.get('state') in SENT_STATES for version in versions):
        raise PieceError('a version has entered the send pipeline; its campaign cannot be changed', 409)
    from mc.desk_release_stamp import CAMPAIGN_CHANGED
    for version in versions:
        desk_withdrawal.withdraw_because(version, CAMPAIGN_CHANGED)
        if campaign_id is not None:
            desk_autopilot.require_review(version)
    if campaign_id is not None:
        piece['autopilot_review_required'] = True
    desk_withdrawal.withdraw_piece(piece)       # and the copies held in an archive
    for version in versions:
        for key in ('approved', 'manual', 'slot_id'):
            if key in version:
                version[key] = None
    previous = store['campaigns'].get(piece.get('campaign_id')) or {}
    version_ids = {v['id'] for v in versions}
    for slot in (previous.get('when') or {}).get('slots') or []:
        if (slot.get('filled') or {}).get('versionId') in version_ids:
            slot.pop('filled')
    piece['campaign_id'] = campaign_id


def require_handoff_campaign(piece: dict) -> None:
    """Agent hand-offs are bounded by a campaign. Publishing is not: see
    `desk_release_stamp`."""
    if not piece.get('campaign_id'):
        from mc.desk_pieces import PieceError
        raise PieceError(NO_CAMPAIGN_HANDOFF, 409, [NO_CAMPAIGN_HANDOFF])


def check_ledger_piece(store: dict, piece_id: str | None) -> None:
    """A ledger row for a stored post with no campaign needs a human approval on
    one of its versions: the row says the post went out."""
    # Free-form legacy ledger rows may name an external piece or omit the id.
    if not isinstance(piece_id, str):
        return
    piece = store['pieces'].get(piece_id)
    if piece is None or piece.get('campaign_id'):
        return
    if not any((v.get('approved') or {}).get('by') == 'human' for v in piece.get('versions') or []):
        from mc.desk_pieces import PieceError
        from mc.desk_release_stamp import NOT_APPROVED
        raise PieceError(NOT_APPROVED, 409, [NOT_APPROVED])
