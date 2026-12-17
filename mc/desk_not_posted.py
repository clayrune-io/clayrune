"""Human resolution of an unknown Desk send without another create request."""
from __future__ import annotations

from mc import desk, desk_autopilot, desk_pieces, desk_post_ledger, desk_publish, desk_unresolved_holds
from mc.core import _log, now_iso

MAX_REASON = 500


def _resolutions(receipts: dict) -> dict:
    rows = receipts.setdefault('not_posted', {})
    if not isinstance(rows, dict):
        raise desk_publish.PublishError('The send resolution records are unreadable.')
    return rows


def recorded(piece_id: str, version_id: str) -> bool:
    """Check for a release recorded before its version state could be saved."""
    try:
        receipts = desk_publish._read_store(strict=True)
        row = _resolutions(receipts).get(version_id)
    except desk_publish.PublishError as exc:
        _log(f'[desk_not_posted] could not check resolution for {version_id}: {exc}', level='error')
        raise desk_pieces.PieceError('Could not check the send resolution. Try again.', 503) from exc
    return isinstance(row, dict) and row.get('piece_id') == piece_id


def resolve(piece_id: str, version_id: str, reason: object) -> dict:
    """The caller has checked the account and passed the Desk approval gate."""
    # Use the tick's send lock, then the publisher's receipt lock, then the
    # Desk store lock. The publisher can read the Desk store while it runs.
    with desk_autopilot.send_lock, desk_publish._lock, desk._store_lock:
        store = desk._read_store(strict=True)
        piece = desk_pieces._find(store, piece_id)
        version = desk_pieces._find_version(piece, version_id)
        try:
            receipts = desk_publish._read_store(strict=True)
            if (version.get('receipt') or version_id in receipts['receipts']
                    or version_id in desk_post_ledger.unwritten_receipt_ids()):
                raise desk_pieces.PieceError('This version has a publication receipt.', 409)
            if version.get('state') not in ('unknown_outcome', 'not_posted'):
                raise desk_pieces.PieceError('Only an unknown send can be marked as not posted.', 409)
            resolutions = _resolutions(receipts)
            resolution = resolutions.get(version_id)
            if resolution is not None and (
                    not isinstance(resolution, dict) or resolution.get('piece_id') != piece_id):
                raise desk_pieces.PieceError('This version has a conflicting send resolution.', 409)
            if version.get('state') == 'not_posted':
                return desk_pieces.v1_piece(piece, store['accounts'])
            if resolution is None:
                reason = desk_pieces._clean_text(reason, MAX_REASON, 'a reason', required=True)
                hold = desk_unresolved_holds.discard(receipts, version_id)
                resolution = {
                    'piece_id': piece_id, 'version_id': version_id,
                    'account_id': version.get('account_id'), 'campaign_id': piece.get('campaign_id'),
                    'by': 'human', 'at': now_iso(), 'reason': reason,
                    'released_amount': (hold or {}).get('amount', 0),
                }
                resolutions[version_id] = resolution
                # A released hold and its audit entry always reach disk together.
                desk_publish._write_store(receipts)
            # If this write failed last time, the existing audit entry lets the
            # next confirmation finish without releasing or rewriting anything.
            version.update(state='not_posted', approved=None, slot_id=None, failure=None,
                           not_posted=resolution)
            piece['updated_at'] = resolution['at']
            desk._write_store(store)
        except (OSError, desk_publish.PublishError) as exc:
            _log(f'[desk_not_posted] could not record resolution for {version_id}: {exc}', level='error')
            raise desk_pieces.PieceError('Could not finish recording the send resolution. Try again.', 503) from exc
        return desk_pieces.v1_piece(piece, store['accounts'])
