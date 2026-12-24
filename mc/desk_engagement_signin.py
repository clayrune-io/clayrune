"""A Desk read found a saved account signed out: raise the "Sign in again" request.

Only the reader's `not_signed_in` verdict counts. A timeout, a blocked page, a
layout change or a refused permission is a different `ReadError` kind and raises
nothing. `desk_browser_accounts.observe` keeps one request per service and
profile, however many reads report it, and a later passing Check connection
clears it. Only the platform, its home address and the profile name are passed
on: no page text is saved.
"""
from __future__ import annotations

from mc import desk_browser_accounts
from mc.core import _log
from mc.desk_connect import registry


def report(platform: str, account: dict | None, via: str, error: Exception) -> None:
    """Never raises: a read's own result must not depend on the request being saved."""
    if getattr(error, 'kind', None) != 'not_signed_in' or via != 'pane':
        return
    try:
        profile = str((account or {}).get('browser_profile') or '').strip().lower()
        home = (registry.profile(platform) or {}).get('home_url')
        if profile and home:
            desk_browser_accounts.observe(
                {'check': True, 'url': home, 'browser_profile': profile},
                {'failure': 'signed_out'})
    except Exception as e:
        _log(f'[desk_engagement] could not raise the sign-in request: {type(e).__name__}', flush=True)
