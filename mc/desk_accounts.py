"""The Desk v1 workspace account store (MC-1021 R1-W S5; docs/desk_v1/R1W_WIRING_PLAN.md §2.C, §4).

An ACCOUNT is a place the Desk can put a message: `X @ron`, the Clayrune
LinkedIn Company Page, a blog. Before this module accounts lived per project
inside `presences[pid].accounts` (and the v1 surfaces filed an account under
"the first campaign's project, else the first project"); the retire-presence
decision made them workspace-level. Now `store['accounts']` in `data/desk.json`
(same `_store_lock`, outside DATA_DIR, so nothing to suffix-exclude) holds them,
keyed by id, and `mc.desk._lift_presence_accounts` lifts the old presence rows in
on every read (idempotent; the presence copy stays, because engagement still
reads an account's read settings from it).

CREDENTIALS ARE NEVER HERE. An account says which vault entry its publishing
needs by NAME (`publish.secret`); this module only asks the vault whether that
entry exists (`secrets_store.list_secrets`, metadata, and `is_readable`, which
decrypts nothing it returns). No route returns a secret and no path here
creates one: only a human creates a vault entry (CLAUDE.md, vault rule 3).

`publish` is DERIVED on every read and never stored, so an account cannot claim
a connection that is not there:

  X          ready iff the vault holds a readable `x.oauth-token`
             (`desk_publish.X_OAUTH_TOKEN_SECRET`); otherwise the reason says so.
  LinkedIn   NOT ready, whatever the vault holds, until LinkedIn approves the
             `w_organization_social` scope (Community Management API review):
             posting as the Company Page needs it. The publisher exists
             (`desk_publish`, S7); `LINKEDIN_ORG_POSTING_APPROVED` is the one
             switch, flipped by whoever learns the review passed, not by config.
             Once on, ready also needs a readable `linkedin.oauth-token` and the
             account's `organization_id` (not a secret: it is in the Company
             Page admin URL).
  manual     ready: the human publishes it (a blog); nothing to connect.
  none       NOT ready, always: a read-only account
             the Desk reads through the browser pane and never publishes to.
             Approval and the tick both go through `publish_state`, so every
             publish path refuses it with this reason.
  assisted   ready, for a platform that has an assisted route
             (`desk_assisted_post.ROUTES`; Instagram and YouTube). A version can be
             approved for it, but nothing publishes it: the tick treats it like a
             manual account (a task, never `desk_publish`), and a person starts the
             fill-in on the network's own post screen and presses Share themselves.
             Valid only for platforms with a route; it is the default for them on
             create, and a `none` account is moved to it by an explicit,
             passcode-gated PATCH of `capability`, never by a read.
  manual, LinkedIn Company Page only: while the Community Management API review
             is pending (`LINKEDIN_PENDING_REASON`) a Company Page can be moved
             `direct` -> `manual` so a campaign that places it can start; the tick raises
             a task, the person posts on LinkedIn themselves and presses "I posted
             it", and nothing is ever published by the Desk. The way back is
             `manual` -> `direct`. Only that pair, only for an organization-kind
             LinkedIn account (a personal profile has no API route to wait for), and
             only through the same human-only, passcode-gated PATCH of `capability`
             (`desk_routes.update_account`); a blog stays manual and never moves.
"""

from __future__ import annotations

import re

from mc import desk as _desk
from mc import desk_account_refs as _refs
from mc import desk_oauth as _oauth
from mc import desk_read_pages as _read_pages
from mc import desk_sign_in as _sign_in
from mc import desk_pane_activity_scope as _activity_scope
from mc import desk_vault_lock as _vault_lock
from mc import secrets_store
from mc.core import _log, now_iso
from mc.desk_connect import browser_setup_record as _setup_record
from mc.desk_connect import post_consent as _post_consent
from mc.desk_pane_pages import PANE_ONLY_PLATFORMS, PLATFORM_PAGES
from mc.desk_publish import LINKEDIN_TOKEN_SECRET, X_OAUTH_TOKEN_SECRET

# Where the Desk can place anything in v1: X and the LinkedIn Company Page, plus
# a blog the human publishes. YouTube / Instagram / TikTok (`desk_pane_pages.PANE_ONLY_PLATFORMS`)
# can be created as READ-ONLY accounts (capability `none`: read through the pane,
# never published to). Discord / Reddit / Drive / Dropbox are placeholder tiles in
# the UI and cannot be created here.
ACCOUNT_PLATFORMS = ('x', 'linkedin', 'blog') + PANE_ONLY_PLATFORMS
API_READ_PLATFORMS = _desk.API_READ_PLATFORMS   # X only has a paid API read route; every other site reads through the pane
NO_READ_PLATFORMS = ('blog',)               # a blog is published by hand: no signed-in inbox of its own to read
CAPABILITIES = ('direct', 'manual', 'none', 'assisted')     # `none`: read-only, the Desk publishes nothing there; `assisted`: a person presses Share


def assisted_platforms() -> tuple:
    """Platforms whose accounts may have capability `assisted`. A route that only fills in for
    by-hand accounts (LinkedIn) is not one. Lazy: the route modules import the piece store."""
    from mc import desk_assisted_post
    return tuple(n for n, r in desk_assisted_post.ROUTES.items() if 'assisted' in desk_assisted_post.capabilities(r))

LINKEDIN_ORG_POSTING_APPROVED = False
LINKEDIN_PENDING_REASON = 'LinkedIn app review pending (w_organization_social)'

_TOKEN_SECRET = {'x': X_OAUTH_TOKEN_SECRET, 'linkedin': LINKEDIN_TOKEN_SECRET}

MAX_TEXT = 80
_CLIENT_ID = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
_LABEL_PREFIX = {'x': '\U0001d54f · ', 'linkedin': 'in · '}
_LABEL_PREFIX.update({p: PLATFORM_PAGES[p]['label'] + ' · ' for p in PANE_ONLY_PLATFORMS})


class AccountError(ValueError):
    """A refusal with the HTTP status the route should answer."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# -- derived publish state --------------------------------------------------------

def _vault_meta() -> dict:
    """Vault entry name -> metadata (never a value). `{}` plus a log line when
    the vault cannot be listed, which reads as "no token", never as "ready"."""
    try:
        return {s['name']: s for s in secrets_store.list_secrets()}
    except Exception as e:
        _log(f'[desk_accounts] vault listing failed: {e}', flush=True)
        return {}


def publish_state(acc: dict, vault: dict | None = None, *, open_entry: bool = True) -> dict:
    """`{ready, reason, secret, unattended_ok}` for one account record.
    `open_entry=False` reads the vault's metadata only and decrypts no credential
    (the approval gate uses it).
    `unattended_ok` is the vault entry's own `allow_unattended` (a scheduled post
    is an unattended caller), or None when no vault entry is involved."""
    plat = acc.get('platform')
    if acc.get('preview'):
        return {'ready': False, 'reason': 'preview only: nothing publishes here yet',
                'secret': None, 'unattended_ok': None}
    if acc.get('account_kind') == 'own_website' and plat == 'blog':
        from mc import desk_website
        try:
            desk_website.config(acc)
            return {'ready': True, 'reason': None, 'secret': None, 'unattended_ok': False}
        except (ValueError, OSError) as error:
            return {'ready': False, 'reason': str(error), 'secret': None, 'unattended_ok': False}
    if acc.get('capability') == 'none':
        return {'ready': False, 'reason': 'read-only account: the Desk reads it and does not publish there',
                'secret': None, 'unattended_ok': None}
    if acc.get('capability') == 'manual':
        return {'ready': True, 'reason': None, 'secret': None, 'unattended_ok': None}
    if acc.get('capability') == 'assisted':
        if plat not in assisted_platforms():
            return {'ready': False, 'reason': f'no assisted route for {plat}', 'secret': None, 'unattended_ok': None}
        return {'ready': True, 'reason': None, 'secret': None, 'unattended_ok': None, 'assisted': True}
    if plat == 'linkedin' and not LINKEDIN_ORG_POSTING_APPROVED:
        # No vault entry can fix this, so none is named: Connections would
        # otherwise offer "Open Secrets" for a connection nothing can make yet.
        return {'ready': False, 'reason': LINKEDIN_PENDING_REASON,
                'secret': None, 'unattended_ok': None}
    if plat == 'x':
        # A sign-in made from Connections wins over a hand-pasted `x.oauth-token`.
        # An account with a sign-in of its own (`desk_account_refs`) has no such
        # fallback: the singleton's token would post as a different account.
        own = _refs.oauth_arg(acc)
        entry = _oauth.vault_name('x', own)
        st = _oauth.status('x', own, open_entry=open_entry)
        if st['state'] == 'connected':
            vault = _vault_meta() if vault is None else vault
            meta = vault.get(entry) or {}
            return {'ready': True, 'reason': None, 'secret': entry,
                    'unattended_ok': bool(meta.get('allow_unattended', True))}
        if st['state'] in ('needs_signin', 'key_unreadable'):
            return {'ready': False, 'reason': st['reason'], 'secret': None, 'unattended_ok': None}
        if st['state'] == _vault_lock.VAULT_LOCKED:     # the sign-in is saved; the card offers Unlock, not Sign in
            return {'ready': False, 'reason': st['reason'], 'secret': None, 'unattended_ok': None,
                    'vault_locked': True}
        if own is not None:
            return {'ready': False, 'reason': 'not signed in to X for this account yet',
                    'secret': None, 'unattended_ok': None}
    if plat in _TOKEN_SECRET:
        secret = _TOKEN_SECRET[plat]
        what = 'X' if plat == 'x' else 'LinkedIn'
        vault = _vault_meta() if vault is None else vault
        meta = vault.get(secret)
        if meta is None:
            return {'ready': False, 'reason': f'no {what} API token in the vault',
                    'secret': secret, 'unattended_ok': None}
        if plat == 'linkedin' and not acc.get('organization_id'):
            return {'ready': False, 'reason': 'no LinkedIn organization id on the account (Company Page admin URL)',
                    'secret': secret, 'unattended_ok': None}
        opened = _vault_lock.probe(secret, open_entry=open_entry)
        if opened == _vault_lock.LOCKED:
            return {'ready': False, 'reason': _vault_lock.TOKEN_REASON, 'secret': secret,
                    'unattended_ok': None, 'vault_locked': True}
        if opened == _vault_lock.UNREADABLE:
            return {'ready': False,
                    'reason': f'the {what} API token in the vault cannot be read (its key changed)',
                    'secret': secret, 'unattended_ok': None}
        return {'ready': True, 'reason': None, 'secret': secret,
                'unattended_ok': bool(meta.get('allow_unattended', True))}
    return {'ready': False, 'reason': f'no publisher for {plat}', 'secret': None, 'unattended_ok': None}


def account_kind_of(acc: dict) -> str | None:
    """The account's kind (LinkedIn: member or organization). An account built with its
    consent policy keeps the kind only inside that policy (`permission_policy.account_kind`),
    which `browser_setup_record.kind_of` does not read; an older account carries it on the record."""
    kind = _setup_record.kind_of(acc)
    if kind:
        return kind
    policy = acc.get('permission_policy')
    k = policy.get('account_kind') if isinstance(policy, dict) else None
    return k if isinstance(k, str) and k else None


def v1_account(acc: dict, vault: dict | None = None) -> dict:
    """A stored account as the v1 surfaces read a `channel`: the record's own
    fields, `publish`, and `connected` (= `publish.ready`, which Connections,
    Where's tray and Launch's offline check already key on). `read_via` and
    `browser_profile` appear only when set (absent = the browser pane)."""
    pub = publish_state(acc, vault)
    out = {
        'id': acc['id'], 'platform': acc.get('platform'), 'identity': acc.get('identity') or acc['id'],
        'label': acc.get('label') or acc.get('identity') or acc['id'],
        'capability': acc.get('capability') or 'manual', 'voice': acc.get('voice') or '',
        'created_at': acc.get('created_at'),
        'connected': pub['ready'], 'publish': pub,
    }
    from mc import desk_posting_route    # lazy: it reads this module
    out['posting'] = desk_posting_route.route_for(acc, pub=pub, vault=vault)
    for k in ('read_via', 'browser_profile', 'organization_id', 'read_pages', 'signin_method', 'account_kind'):
        if acc.get(k):
            out[k] = acc[k]
    kind = account_kind_of(acc)
    if kind:
        out['account_kind'] = kind
    if acc.get('credentials'):          # names of the account's own sign-in, never a value
        out['credentials'] = dict(acc['credentials'])
    setup = _setup_record.of(acc)       # a saved browser sign-in (MC-1062/03): profile and login NAMES, so Connections can show it
    if setup is not None:
        out['browser_setup'] = {k: setup[k] for k in ('service', 'route_id', 'account_kind', 'refs', 'saved_at', 'signin_method') if k in setup}
        from mc.desk_connect.browser_check import account_status
        out['browser_setup'].update(account_status(str(acc.get('platform') or ''), setup['refs'].get('browser_profile')))
    if acc.get('preview'):
        out['preview'] = True
    elif acc.get('capability') != 'assisted':
        from mc import desk_assisted_post    # lazy: it reaches the piece store
        if desk_assisted_post.fills(acc):   # Post it fills this by-hand account's post in
            out['fill_in'] = True
    pc = _post_consent.view(acc)         # MC-1114: connected, but Approve would be refused for want of Post consent
    if pc:
        out['post_permission'] = pc
    return out


def v1_accounts(store: dict) -> list[dict]:
    rows = list((store.get('accounts') or {}).values())
    vault = _vault_meta() if any(r.get('platform') in _TOKEN_SECRET and r.get('capability') != 'manual'
                                 and not r.get('preview') for r in rows) else {}
    return [v1_account(r, vault) for r in rows]


# -- reads ------------------------------------------------------------------------

def list_accounts() -> list[dict]:
    with _desk._store_lock:
        store = _desk._read_store()
    return v1_accounts(store)


def get_account(account_id: str) -> dict | None:
    with _desk._store_lock:
        rec = (_desk._read_store().get('accounts') or {}).get(account_id)
    return v1_account(rec) if rec else None


# -- writes -----------------------------------------------------------------------

def _clean_text(value, what: str, *, required: bool = False) -> str:
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise AccountError(f'{what} must be text')
    value = value.strip()
    if required and not value:
        raise AccountError(f'{what} is required')
    if len(value) > MAX_TEXT:
        raise AccountError(f'{what} is limited to {MAX_TEXT} characters')
    return value


def create_account(platform, identity, *, label=None, capability=None, voice=None,
                   account_id: str | None = None, account_kind: str | None = None) -> dict:
    if platform not in ACCOUNT_PLATFORMS:
        raise AccountError(f'platform must be one of {", ".join(ACCOUNT_PLATFORMS)}; '
                           'other channels are not available yet')
    identity = _clean_text(identity, 'identity', required=True)
    if capability is None:
        capability = ('manual' if platform == 'blog' else 'assisted' if platform in assisted_platforms()
                      else 'none' if platform in PANE_ONLY_PLATFORMS else 'direct')
    if capability not in CAPABILITIES:
        raise AccountError(f'capability must be one of {", ".join(CAPABILITIES)}')
    if capability == 'assisted' and platform not in assisted_platforms():
        raise AccountError(f'capability assisted is for platforms with an assisted route ({", ".join(assisted_platforms())})')
    if platform in PANE_ONLY_PLATFORMS and capability not in ('none', 'assisted'):
        raise AccountError(f'a {platform} account is read-only (capability none): the Desk has no way to publish there')
    if capability == 'none' and platform not in PANE_ONLY_PLATFORMS:
        raise AccountError('capability none is for read-only sites only')
    if platform == 'blog' and capability != 'manual':
        raise AccountError('a blog has no publishing API: its capability is manual')
    label = _clean_text(label, 'label') or f'{_LABEL_PREFIX.get(platform, "")}{identity}'
    voice = _clean_text(voice, 'voice')
    if account_id is not None and not (isinstance(account_id, str) and _CLIENT_ID.match(account_id)):
        raise AccountError('account id must be 1-80 letters, digits, - or _')
    with _desk._store_lock:
        store = _desk._read_store()
        accounts = store['accounts']
        if account_id and account_id in accounts:
            raise AccountError('an account with that id already exists', 409)
        for other in accounts.values():
            if other.get('platform') == platform and (other.get('identity') or '').lower() == identity.lower():
                raise AccountError(f'{identity} on {platform} is already an account', 409)
        rec = {'id': account_id or _desk._new_id('acct'), 'platform': platform, 'identity': identity,
               'label': label, 'capability': capability, 'voice': voice, 'created_at': now_iso()}
        if platform != 'blog':
            from mc import desk_browser_profiles
            rec['browser_profile'] = desk_browser_profiles.new_account(platform, accounts, rec)
        # MC-1187 DCW-C2: a new account starts with Read and Post off. `account_kind`
        # matters only for a platform with more than one (LinkedIn); see the module.
        from mc.desk_connect import new_account_consent
        new_account_consent.initialize(rec, account_kind)
        accounts[rec['id']] = rec
        _refs.bind(store, new_account_id=rec['id'])
        _desk._write_store(store)
    return v1_account(rec)


def _apply_pages(acc: dict, pages: list | None) -> None:
    """`None` leaves `read_pages` alone, `[]` clears it, a list replaces it."""
    if pages is None:
        return
    if pages:
        acc['read_pages'] = [
            {**p, 'url': _activity_scope.normalize_activity_url(p['url'])}
            if acc.get('platform') == 'linkedin' and p['role'] == 'activity' else dict(p)
            for p in pages]
    else:
        acc.pop('read_pages', None)


def apply_read_to_store(store: dict, rec: dict, read_via: str | None, profile: str | None,
                        project_id: str | None = None, pages: list | None = None) -> None:
    """Set a read setting on the workspace record `rec` and mirror it onto every
    presence copy (engagement reads the copy). `project_id` files the account under
    that project's presence when no copy exists yet. Mutates `store`; the caller
    holds `_store_lock` and writes. Validation is the caller's."""
    _desk.apply_read_settings(rec, read_via, profile)
    _apply_pages(rec, pages)
    presences = store['presences']
    account_id = rec['id']
    filed = False
    for pres in presences.values():
        for i, a in enumerate(pres.get('accounts') or []):
            if a == account_id:      # bare-id form: promote to a record
                pres['accounts'][i] = a = {'channel_id': account_id}
            if isinstance(a, dict) and a.get('channel_id') == account_id:
                if not a.get('platform'):
                    a['platform'] = rec['platform']
                _desk.apply_read_settings(a, read_via, profile)
                _apply_pages(a, pages)
                filed = filed or pres.get('project_id') == project_id
    if project_id and not filed:
        pres = presences.get(project_id) or _desk._empty_presence(project_id)
        copy = {'channel_id': account_id, 'platform': rec['platform']}
        _desk.apply_read_settings(copy, rec.get('read_via'), rec.get('browser_profile'))
        _apply_pages(copy, rec.get('read_pages'))
        pres.setdefault('accounts', []).append(copy)
        pres['project_id'] = project_id
        pres['updated_at'] = now_iso()
        presences[project_id] = pres


_PATCHABLE = ('label', 'voice', 'read_via', 'browser_profile', 'read_pages', 'project_id', 'organization_id', 'capability')
_PATCH_CAPABILITIES = ('none', 'assisted')     # an Instagram/YouTube account moves between these two
_LINKEDIN_PATCH_CAPABILITIES = ('direct', 'manual')    # a LinkedIn Company Page moves between these two, nothing else does
PATCHABLE_CAPABILITY_VALUES = _PATCH_CAPABILITIES + _LINKEDIN_PATCH_CAPABILITIES   # what the route gates behind a human + passcode
_ORG_ID = re.compile(r'^\d{1,20}$')


def _checked_capability(rec: dict, new: str) -> str:
    """`new` if the stored account may move to it, else an AccountError. The pair a
    platform may use is fixed by the platform: Instagram/YouTube none <-> assisted,
    a LinkedIn Company Page direct <-> manual. Nothing else changes capability."""
    plat, cur = rec.get('platform'), rec.get('capability') or 'manual'
    if plat in assisted_platforms():
        if cur not in _PATCH_CAPABILITIES or new not in _PATCH_CAPABILITIES:
            raise AccountError(f'a {plat} account can only be moved between {" and ".join(_PATCH_CAPABILITIES)}: '
                               f'it is {cur} and {new} was asked for')
        return new
    if plat == 'linkedin':
        if account_kind_of(rec) != 'organization':
            raise AccountError('only a LinkedIn Company Page can be posted by hand; a personal LinkedIn '
                               'account has no capability to change')
        if cur not in _LINKEDIN_PATCH_CAPABILITIES or new not in _LINKEDIN_PATCH_CAPABILITIES:
            raise AccountError(f'a LinkedIn Company Page can only be moved between '
                               f'{" and ".join(_LINKEDIN_PATCH_CAPABILITIES)}: it is {cur} and {new} was asked for')
        return new
    raise AccountError('only an Instagram or YouTube account (read-only or assisted) or a LinkedIn Company Page '
                       f'(direct or manual) can change capability: {plat} is {cur}')


def update_account(account_id: str, patch: dict) -> dict:
    """Label, voice, capability (none <-> assisted, only where a route exists; direct <-> manual, only
    on a LinkedIn Company Page), and how the Desk reads the account. `project_id` (optional,
    with a read setting) files the account under that project's presence, which
    is what engagement polls: a workspace account no project has bound is read
    by nobody. A read setting is mirrored onto every presence copy, so the
    workspace record and the copy engagement reads never disagree."""
    if not isinstance(patch, dict):
        raise AccountError('body must be a JSON object')
    unknown = sorted(k for k in patch if k not in _PATCHABLE)
    if unknown:
        raise AccountError(f'cannot change: {", ".join(unknown)}')
    read_via = patch.get('read_via')
    profile = patch.get('browser_profile')
    pages = None
    if 'read_pages' in patch:
        try:
            pages = _read_pages.validate(patch['read_pages'])
        except ValueError as e:
            raise AccountError(str(e)) from e
    if read_via is not None and read_via not in _desk.READ_VIA:
        raise AccountError(f'read_via must be one of {_desk.READ_VIA}')
    if profile is not None and not isinstance(profile, str):
        raise AccountError('browser_profile must be text')
    project_id = patch.get('project_id')
    if project_id is not None and (not isinstance(project_id, str) or not project_id):
        raise AccountError('project_id must be a project id')
    clean = {}
    if 'capability' in patch and patch['capability'] not in PATCHABLE_CAPABILITY_VALUES:
        raise AccountError('capability can only be changed between none and assisted, '
                           'or between direct and manual on a LinkedIn Company Page')
    for k in ('label', 'voice'):
        if k in patch:
            clean[k] = _clean_text(patch[k], k, required=(k == 'label'))
    org = None
    if 'organization_id' in patch:
        org = _clean_text(patch['organization_id'], 'organization_id')
        if org and not _ORG_ID.match(org):
            raise AccountError('organization_id is digits only (the number in the Company Page admin URL)')
        clean['organization_id'] = org
    with _desk._store_lock:
        store = _desk._read_store()
        rec = store['accounts'].get(account_id)
        if rec is None:
            raise AccountError('account not found', 404)
        if org is not None and rec.get('platform') != 'linkedin':
            raise AccountError('organization_id applies to LinkedIn accounts only')
        if 'capability' in patch:
            clean['capability'] = _checked_capability(rec, patch['capability'])
        reading = read_via is not None or profile is not None or pages is not None
        if reading and (rec.get('platform') or '') in ('', *NO_READ_PLATFORMS):
            raise AccountError('a blog has nothing to read through the browser pane')
        if read_via == 'api' and rec.get('platform') not in API_READ_PLATFORMS:
            raise AccountError('only X accounts can be read through an API; '
                               'this one is read through the browser pane')
        from mc.desk_connect import linkedin_destination
        try:
            linkedin_destination.validate_pages(rec, org, pages)
        except ValueError as e:
            raise AccountError(str(e)) from e
        signed_in = _sign_in.where(rec)
        if org is not None:
            linkedin_destination.apply(rec, org)
        rec.update(clean)
        if reading:
            apply_read_to_store(store, rec, read_via, profile, project_id, pages)
        _sign_in.record_change(store, account_id, signed_in)
        _desk._write_store(store)
    return v1_account(rec)


def _places(plan_accounts, account_id: str) -> bool:
    for a in plan_accounts or []:
        if (a if isinstance(a, str) else (a or {}).get('channel_id')) == account_id:
            return True
    return False


def delete_account(account_id: str) -> bool:
    """Remove the account and its presence copies (a copy left behind would be
    lifted straight back in). Refused with 409 while a campaign that is not
    archived places it, or any piece still has a live version on it: deleting an
    account under a version that is waiting to go out, or already went out, would
    leave history pointing at nothing."""
    with _desk._store_lock:
        store = _desk._read_store()
        if account_id not in store['accounts']:
            return False
        using = [c for c in store['campaigns'].values()
                 if c.get('state') != 'dropped' and _places((c.get('plan') or {}).get('accounts'), account_id)]
        if using:
            names = ', '.join((c.get('title') or c.get('id')) for c in using[:3])
            raise AccountError(f'{len(using)} campaign(s) still use this account ({names}): '
                               'remove it from them or archive them first', 409)
        live = [v for p in (store.get('pieces') or {}).values() for v in p.get('versions') or []
                if v.get('account_id') == account_id and v.get('state') not in ('archived', 'skipped')]
        if live:
            raise AccountError(f'{len(live)} version(s) of pieces are still on this account: '
                               'archive or move them first', 409)
        signed_in = _sign_in.where(store['accounts'].pop(account_id))
        _sign_in.record_change(store, account_id, signed_in)
        for pres in store['presences'].values():
            pres['accounts'] = [a for a in (pres.get('accounts') or [])
                                if (a if isinstance(a, str) else (a or {}).get('channel_id')) != account_id]
        _desk._write_store(store)
    return True
