"""Where a post for an account goes, in names only.

Part of what a person approves (`desk_release_stamp`): the platform, the handle,
and the thing that signs in there. For an account the person finishes in the
browser pane that is the browser profile; for an API account it is the name of
the vault entry, never its value. A manual account has neither: the person posts
it themselves.

An approval stamped before this was recorded has nothing to compare, so it is
kept unless the change is seen as it is written (`record_change`).
"""
from __future__ import annotations

from mc import desk_account_refs as _refs
from mc import desk_oauth as _oauth
from mc.core import _log

DEFAULT_PROFILE = 'main'


def where(acc: dict | None) -> dict | None:
    if not isinstance(acc, dict):
        return None
    platform = acc.get('platform')
    out = {'platform': platform, 'identity': acc.get('identity') or acc.get('id')}
    capability = acc.get('capability') or 'manual'
    if capability == 'assisted':
        out['browser_profile'] = acc.get('browser_profile') or DEFAULT_PROFILE
    elif capability == 'direct':
        if platform == 'blog' and acc.get('account_kind') == 'own_website':
            from mc.desk_website import fingerprint
            out['website'] = fingerprint(acc)
        elif platform == 'x':
            out['credential'] = _oauth.vault_name('x', _refs.oauth_arg(acc))
        elif platform == 'linkedin':
            from mc.desk_publish import LINKEDIN_TOKEN_SECRET     # lazy: it imports desk
            out['credential'] = LINKEDIN_TOKEN_SECRET
            out['organization'] = acc.get('organization_id') or None
    return out


def record_change(store: dict, account_id: str, before: dict | None) -> None:
    """Call after changing an account, inside the same store write. When where it
    posts moved, no version approved for it stays approved."""
    if before == where((store.get('accounts') or {}).get(account_id)):
        return
    from mc.desk_autopilot import destination_changed
    from mc.desk_withdrawal import withdraw_account    # lazy: it reaches desk_pieces
    destination_changed(store, account_id)
    moved = withdraw_account(store, account_id)
    if moved:
        _log(f'[desk] account {account_id} signs in elsewhere now: {moved} version(s) back in review')
