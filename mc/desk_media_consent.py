"""Consent for pictures and video on an automatic post.

An account's Permissions (`mc/desk_connect/permission_policy.py`) say Post means
post only: "Reply/media/article ... require their own later consent". A picture or
video upload is therefore NOT covered by a Post tick, and the publisher must not
borrow one. This module asks the same consent seam the text post uses
(`permission_check.require_permission`) for the `media` capability, on the same
route and account kind, and answers in plain words.

What that means today: an account with no saved policy yet (the legacy path)
passes, exactly as it does for a text post (at Approve; Autopilot asks
`saved_allow`, which such an account does not pass). An account with an explicit policy
passes only if a human saved a `media` scope for it, and the Permissions editor
saves one with the "Pictures and video" switch beside Post (`permission_policy._clean`
accepts the `media` scope for the X and LinkedIn-organization routes, and only together with Post).
An explicit policy without it is refused here. Nothing here grants it.

Both callers are read-only: Approve (`desk_media_approval`) so the person learns
it then, and the publisher (`desk_publish`) before any upload and again just
before the post is created, because a Permissions change can be saved while a
large upload is running.
"""
from __future__ import annotations

_ROUTE = {'x': ('x-oauth', 'account'), 'linkedin': ('linkedin-oauth', 'organization')}


def can_save(platform: str | None) -> bool:
    """False where the Permissions editor cannot save a publish scope at all (a
    LinkedIn page today: no Desk executor is registered for that route)."""
    from mc.desk_connect import route_readiness as _ready
    route = _ROUTE.get(platform or '')
    return route is not None and _ready.executor(platform or '', route[0], 'publish') is not None


def saved_allow(account_id: str | None, platform: str | None, *, store: dict) -> bool:
    """True only when a person saved "Pictures and video" for this account.

    Stricter than `refusal`: an account with no Permissions record passes there,
    because a person is approving that very post, and fails here. Autopilot asks
    this one. Reads the store in hand; never raises, never writes."""
    from mc.desk_connect import permission_policy as _policy
    route = _ROUTE.get(platform or '')
    rec = (store.get('accounts') or {}).get(account_id) if account_id else None
    if route is None or not isinstance(rec, dict) or rec.get('id') != account_id or rec.get('platform') != platform:
        return False
    try:
        return _policy.decision(rec, 'post', purpose='publish', capability='media', route_id=route[0],
                                account_id=account_id, account_kind=route[1]) is True
    except Exception:                                          # fail closed on any unreadable policy
        return False


def refusal(account_id: str | None, platform: str | None, label: str = 'this account', *,
            store: dict | None = None) -> str | None:
    """A plain sentence when the account's Permissions do not allow pictures and
    video, else None. Never raises, never writes.

    `store` is the Desk store the caller already holds under `_desk._store_lock`
    (Approve): `permission_check.require_permission` takes that lock itself and
    would deadlock there, so the same decision is read from the store in hand.
    The publisher passes none and goes through `require_permission`."""
    route = _ROUTE.get(platform or '')
    if route is None:
        return f'{label} has no route that can send pictures or video'
    text = (f"{label}'s Permissions allow text posts only. Turn on Pictures and video in {label}'s Permissions, "
            'or post this one by hand, or remove the media')
    if store is not None:
        from mc.desk_connect import permission_policy as _policy
        rec = (store.get('accounts') or {}).get(account_id) if account_id else None
        if not isinstance(rec, dict) or rec.get('id') != account_id or rec.get('platform') != platform:
            return text
        try:
            allowed = _policy.decision(rec, 'post', purpose='publish', capability='media', route_id=route[0],
                                       account_id=account_id, account_kind=route[1])
        except Exception:                                      # fail closed on any unreadable policy
            return text
        return text if allowed is False else None
    # Imported here: permission_check -> desk_accounts -> desk_publish, and desk_publish imports
    # this module, so a top-level import is a cycle (same reason desk_publish imports it lazily).
    from mc.desk_connect import permission_check as _permissions
    try:
        _permissions.require_permission(account_id, str(platform), 'post', purpose='publish', capability='media',
                                        route_id=route[0], account_kind=route[1])
    except _permissions.PermissionDenied:
        return text
    return None
