"""A post the person withdrew stays withdrawn (MC-1187 DK1).

Deleting, archiving or pausing is the person saying "stop". Undo of those must
never put a version back with the human approval stamp it had before: the stamp
says a human approved this text for this account AT THAT TIME, and the next
publish tick sends whatever carries it. `desk_piece_lifecycle.restore_deleted_locked`
(piece trash restore) already returns approved versions as `needs_review`; this
module is that rule for the other three ways back:

  * unarchive                          (desk_piece_lifecycle.archive, restoring)
  * campaign restore                   (desk_campaign_trash.restore)
  * PATCH state=running on a campaign the person paused, finished or dropped

Imports of `desk_pieces` are lazy: `desk_campaign_trash` is imported by `desk`,
which `desk_pieces` imports.
"""
from __future__ import annotations

from mc.core import _log, now_iso

# Campaign states the person left a campaign in on purpose. Resuming one of these
# is a human decision; `draft`/`proposed` are not withdrawals and are unchanged.
WITHDRAWN_CAMPAIGN_STATES = ('paused', 'done', 'dropped')


class ResumeRefused(ValueError):
    """An unattended caller asked to resume a withdrawn campaign (HTTP 403)."""


def withdraw_version(version: dict) -> bool:
    """Return an approved/scheduled version to review: approval stamp and slot are
    cleared by `desk_pieces._set_version_state`. True when it changed."""
    from mc import desk_pieces as pieces
    if version.get('state') in pieces.APPROVED_STATES:
        pieces._set_version_state(version, 'needs_review')
        return True
    return False


def withdraw_because(version: dict, reason: str) -> bool:
    """`withdraw_version`, saying why on the version so the To review card can,
    and dropping any hand-posting task (it was for what was approved)."""
    if not withdraw_version(version):
        return False
    version['manual'] = None
    version['failure'] = {'reason': reason, 'at': now_iso(), 'code': 'changed_after_approval'}
    return True


def withdraw_account(store: dict, account_id: str) -> int:
    """Where this account posts has changed: no version for it is approved now."""
    from mc.desk_release_stamp import SIGN_IN_CHANGED
    n = 0
    for piece in (store.get('pieces') or {}).values():
        for version in piece.get('versions') or []:
            if version.get('account_id') == account_id and withdraw_because(version, SIGN_IN_CHANGED):
                piece['updated_at'] = now_iso()
                n += 1
    return n


def withdraw_changed(piece: dict, version: dict, accounts: dict) -> bool:
    """After a save: an approved or scheduled version its stamp no longer covers
    goes back to review. A save that changes nothing covered keeps the approval."""
    from mc import desk_pieces as pieces
    from mc.desk_release_stamp import stamp_refusal
    if version.get('state') not in pieces.APPROVED_STATES:
        return False
    reason = stamp_refusal(piece, version, accounts, fresh=False)
    return reason is not None and withdraw_because(version, reason)


def withdraw_media(piece: dict) -> None:
    """An attachment was added or removed: no version of this post is approved now."""
    from mc.desk_release_stamp import MEDIA_CHANGED
    for version in piece.get('versions') or []:
        withdraw_because(version, MEDIA_CHANGED)


def time_moved(version: dict, previous, *, person: bool) -> None:
    """After `desk_schedule_rule` let an approved version's time change: a
    person's move keeps their approval, anyone else's sends it back to review."""
    from mc import desk_release_stamp as stamps
    if stamps.instant(previous) == stamps.instant(version.get('scheduled_at')):
        return
    if person:
        stamps.carry_time(version, previous, version.get('scheduled_at'))
        # The tick sends an `approved` version at once, whatever its time says,
        # and leaves one with a hand-posting task waiting for good. A moved one
        # is `scheduled` for its new time; the task is handed out again then.
        if version.get('state') in ('approved', 'scheduled') and version.get('scheduled_at'):
            version['state'] = 'scheduled'
            version['manual'] = None
    else:           # an old stamp records no time, so the move itself withdraws it
        withdraw_because(version, stamps.TIME_CHANGED)


def withdraw_stale(piece_id: str, version_id: str, *, fresh: bool = True) -> str | None:
    """Send an approved or scheduled version whose approval no longer covers it
    back to review. Returns the reason when this call did it. A version with no
    human stamp at all is not this case: the publish tick holds it."""
    from mc import desk, desk_pieces as pieces
    from mc.desk_release_stamp import NOT_APPROVED, stamp_refusal
    with desk._store_lock:
        store = desk._read_store()
        piece = (store.get('pieces') or {}).get(piece_id) or {}
        version = next((v for v in piece.get('versions') or [] if v.get('id') == version_id), None)
        if version is None or version.get('state') not in pieces.APPROVED_STATES:
            return None
        reason = stamp_refusal(piece, version, store.get('accounts') or {}, fresh=fresh)
        if reason is None or reason == NOT_APPROVED:
            return None
        withdraw_because(version, reason)
        piece['updated_at'] = now_iso()
        desk._write_store(store)
    _log(f'[desk] version {version_id} is back in review: {reason}')
    return reason


def sweep(store: dict) -> list[str]:
    """The minute pass over every approved or scheduled version, due or not, so one
    its approval no longer covers shows in To review before its time comes. Reads
    the cached file hashes; the send hashes again. Returns the version ids moved."""
    from mc import desk_pieces as pieces
    from mc.desk_release_stamp import NOT_APPROVED, stamp_refusal
    moved = []
    for piece in (store.get('pieces') or {}).values():
        for version in piece.get('versions') or []:
            if version.get('state') not in pieces.APPROVED_STATES:
                continue
            if stamp_refusal(piece, version, store.get('accounts') or {}, fresh=False) in (None, NOT_APPROVED):
                continue
            if withdraw_stale(piece['id'], version['id'], fresh=False):
                moved.append(version['id'])
    return moved


def withdraw_piece(piece: dict) -> int:
    """`withdraw_version` for every live version and every version held in the
    piece's archive snapshot (so a later unarchive cannot re-arm it either)."""
    n = sum(withdraw_version(v) for v in piece.get('versions') or [] if isinstance(v, dict))
    saved = (piece.get('archive') or {}).get('versions') or {}
    n += sum(withdraw_version(v) for v in saved.values() if isinstance(v, dict))
    return n


def check_resume(prev_state, patch: dict) -> None:
    """Raise ResumeRefused for a request that moves a paused, done or dropped
    campaign to `running`. The caller passes this only for an unattended caller."""
    if (patch or {}).get('state') == 'running' and prev_state in WITHDRAWN_CAMPAIGN_STATES:
        _log(f'[desk] unattended resume of a {prev_state} campaign refused')
        raise ResumeRefused(f'this campaign is {prev_state}; an unattended agent session '
                            'cannot resume it, only a person can')
