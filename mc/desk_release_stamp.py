"""The release stamp (gate G1): what a person's approval covers.

A version may be scheduled, sent, filled in or marked posted only while it
carries a stamp written by the passcode approve routes: by a human, for the
account it is on now, over the exact text it has now. A post with a campaign
also has to pass the campaign checks (`desk_tick._refusal`). A post with no
campaign has this stamp and the account checks, and nothing else.
"""
from __future__ import annotations

from mc import desk as _desk
from mc import desk_pieces as _pieces

NOT_APPROVED = 'there is no human approval on this version'


def stamp_refusal(piece: dict, ver: dict) -> str | None:
    """Why the stamp on this version does not cover it as it stands, or None."""
    stamp = ver.get('approved')
    if not isinstance(stamp, dict) or stamp.get('by') != 'human':
        return NOT_APPROVED
    if stamp.get('account_id') != ver.get('account_id'):
        return 'the account was changed after this version was approved'
    if stamp.get('body_sha') != _pieces._body_sha(_pieces._effective_body(piece, ver)):
        return 'the text was changed after this version was approved'
    return None


def item_refusal(item: dict) -> str | None:
    """The publisher's own check for a Desk post that names no campaign. `item`
    is what it is about to send, so the stored version, its stamp and the item's
    text and account must all agree. Fails closed on anything it cannot find."""
    with _desk._store_lock:
        store = _desk._read_store()
    for piece in (store.get('pieces') or {}).values():
        ver = next((v for v in piece.get('versions') or [] if v.get('id') == item.get('id')), None)
        if ver is None:
            continue
        if piece.get('campaign_id'):
            return 'this post belongs to a campaign, so it cannot be sent without it'
        reason = stamp_refusal(piece, ver)
        if reason:
            return reason
        if item.get('account_id') != ver.get('account_id'):
            return 'the account being posted to is not the approved one'
        if (item.get('body') or '').strip() != _pieces._effective_body(piece, ver):
            return 'the text being posted is not the approved text'
        return None
    return NOT_APPROVED
