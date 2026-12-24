"""How posts get out of one account, and what still blocks them
(docs/desk_v1/FIRE_AND_FORGET_PLAN.md unit 1).

`route_for(account)` answers ANY stored account record:

  mode      `automatic`  Clayrune sends a due post by itself.
            `post_it`    a person presses once.
            `read_only`  nothing is posted to this account.
  blockers  `[{code, text, fix}]`: what still stops a post. `fix` names the
            existing step that clears it (`desk-v1-posting-route.js` opens it),
            or None when no step in the app does.

It only asks the checks that already decide this (`desk_accounts.publish_state`,
`post_consent`, `desk_media_consent`, `desk_assisted_post.ROUTES`, the saved
browser sign-in check) and changes none of them. It opens no credential,
contacts nothing and never raises.
"""
from __future__ import annotations

from mc.core import _log

AUTOMATIC, POST_IT, READ_ONLY = 'automatic', 'post_it', 'read_only'

_NAMES = {'x': 'X', 'linkedin': 'LinkedIn', 'instagram': 'Instagram', 'youtube': 'YouTube'}


def _blocker(code: str, text: str, fix: str | None) -> dict:
    return {'code': code, 'text': text, 'fix': fix}


def _route(mode: str, *blockers: dict) -> dict:
    return {'mode': mode, 'blockers': list(blockers)}


def route_for(account: dict, *, pub: dict | None = None, vault: dict | None = None) -> dict:
    """`pub` is a `publish_state` answer the caller already has; without one it is
    asked here with `open_entry=False`."""
    try:
        return _resolve(account, pub, vault)
    except Exception as e:
        _log(f'[desk_posting_route] could not check an account: {type(e).__name__}: {e}', flush=True)
        return _route(POST_IT, _blocker('check_failed', 'Clayrune could not check this account.', None))


def _resolve(account: dict, pub: dict | None, vault: dict | None) -> dict:
    from mc import desk_accounts, desk_assisted_post, desk_website

    platform = account.get('platform')
    capability = account.get('capability')
    name = _NAMES.get(str(platform), str(platform or 'the service').replace('_', ' ').title())
    if account.get('preview') or capability == 'none':
        return _route(READ_ONLY)

    def state() -> dict:
        return pub if pub is not None else desk_accounts.publish_state(account, vault, open_entry=False)

    # A website release is refused without a person's Publish now (`desk_website_release.start`).
    if desk_website.is_website(account):
        answer = state()
        if answer['ready']:
            return _route(POST_IT)
        return _route(POST_IT, _blocker('website_setup', f'The website setup is not finished. {answer["reason"]}', None))

    if capability == 'assisted':
        if platform in desk_assisted_post.ROUTES and _signed_out(account):
            return _route(POST_IT, _blocker('signin', f"Sign in to {name} in Clayrune's browser before posting.",
                                            'browser_signin'))
        return _route(POST_IT)

    # Posted by hand, or a service Clayrune has no way to send to: a person presses once.
    if capability == 'manual' or platform not in desk_accounts._TOKEN_SECRET:
        return _route(POST_IT)

    if platform == 'linkedin' and not desk_accounts.LINKEDIN_ORG_POSTING_APPROVED:
        if desk_accounts.account_kind_of(account) == 'organization':
            return _route(POST_IT, _blocker(
                'not_available', 'LinkedIn has not approved automatic posting for this page yet. '
                'Switch it to posting by hand.', 'post_by_hand'))
        return _route(POST_IT, _blocker(
            'not_available', 'Automatic posting to a LinkedIn profile is not available yet.', None))

    return _route(AUTOMATIC, *_automatic_blockers(account, state(), name))


def _automatic_blockers(account: dict, pub: dict, name: str) -> list[dict]:
    from mc import desk_media_consent
    from mc.desk_connect import post_consent

    platform = account.get('platform')
    out: list[dict] = []
    if pub.get('vault_locked'):
        out.append(_blocker('vault_locked', 'The Vault is locked, so the saved sign-in cannot be used. Unlock it.',
                            'unlock'))
    elif not pub['ready']:
        if platform == 'linkedin' and not account.get('organization_id'):
            out.append(_blocker('company_page', 'Add the Company Page number from its admin page address.', 'setup'))
        else:
            out.append(_blocker('signin', f'Sign in to {name} so posts can go out.', 'signin'))
    elif pub.get('unattended_ok') is False:
        out.append(_blocker('attended_only', 'The saved sign-in may only be used while you are here, so scheduled '
                            'posts would wait. Allow it to be used without you.', 'secrets'))

    if post_consent.reason_for(account):
        out.append(_blocker('post_permission', 'Posting is not allowed for this account yet. Turn on Post.',
                            'permissions'))
    else:
        # A one-account store: the check then reads the record in hand and takes no Desk lock.
        aid = account.get('id')
        if desk_media_consent.refusal(aid, platform, store={'accounts': {aid: account}}):
            out.append(_blocker('media_permission', 'Pictures and video are not allowed yet, so a post that has '
                                'them would not go out. Turn them on.', 'permissions'))
    return out


def _signed_out(account: dict) -> bool:
    """True only when the saved browser check says the sign-in ran out; a sign-in never checked is not a blocker."""
    from mc.desk_connect import browser_setup_record
    from mc.desk_connect.browser_check import account_status

    setup = browser_setup_record.of(account)
    profile = (setup or {}).get('refs', {}).get('browser_profile') or account.get('browser_profile')
    if not profile:
        return False
    return account_status(str(account.get('platform') or ''), profile)['status'].get('state') == 'sign_in_required'
