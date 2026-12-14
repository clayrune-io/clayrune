"""The Desk's shared sign-in connector (backlog c7ac1e8c, Ron 2026-10-02: "for a
non expert user ... we should be able to guide him how to connect his account").

One module walks a service's browser sign-in (authorization code + PKCE, dynamic
client registration where the provider offers it), catches the loopback
callback, exchanges the code, keeps the tokens in the vault and refreshes the
access token before it expires. Two services use it today: Higgsfield (MCP,
spends the user's plan credits) and X (posting).

Rules (CLAUDE.md vault rules; Wren audits this file):

  * **One write path.** `_store_record` is the only function in this module that
    puts a token into the vault, and it is only reached from `complete()` (the
    result of a human sign-in), `commit_held()` (the same record, written at the
    human's passcode-gated Save when the Connect flow signed in first and held it
    in memory: `mc/desk_oauth_hold.py`) and `_refresh()` (rotating a token a human
    already granted). No route returns a token value, nothing here logs one,
    and every vendor string goes through `_safe` (the vault's redactor) first.
  * **Starting and ending a sign-in is human-only.** The routes that reach
    `start()` and `disconnect()` refuse an unattended caller and require the
    retyped dashboard passcode (MC-995); this module trusts that gate.
  * **The callback is NOT a Clayrune route.** The browser pane may never reach
    Clayrune's own origin (browser_routes `_is_clayrune_own_origin`, Wren
    2026-09-15 blocker B), so the provider's redirect lands on a short-lived
    listener of its own: `127.0.0.1` only, one path, open only while a flow is
    pending (at most `FLOW_TTL_S`), closed the moment the flow ends. It only
    completes a flow `start()` opened: the `state` must match, in memory.
    Higgsfield takes an ephemeral port per flow (dynamic client registration);
    X needs one callback URL typed into its developer portal, so it gets the
    fixed `X_CALLBACK_PORT`.
  * **Status is derived, never stored.** The vault entry's non-secret `hint`
    carries `state / exp / refresh`, so the Connections screen can ask "is it
    connected" without decrypting (and auditing) a token on every poll.

Vault entries: `oauth.higgsfield`, `oauth.x` (type token, global scope; the
value is one JSON record). X's app credentials are pasted by the human through
the ordinary Secrets form as `x.client-id` and, for a confidential app,
`x.client-secret`; this module only reads them.

X facts (docs.x.com, "OAuth 2.0 Authorization Code Flow with PKCE", read
2026-10-02): authorize `https://x.com/i/oauth2/authorize`; token and refresh
`https://api.x.com/2/oauth2/token`; revoke `https://api.x.com/2/oauth2/revoke`;
a refresh token is issued only when the `offline.access` scope is requested; a
confidential client authenticates the token call with an `Authorization: Basic`
header of `client_id:client_secret`, a public client sends `client_id` in the
form body. The docs page does NOT state the access-token lifetime or whether the
refresh token rotates, so the lifetime is whatever `expires_in` the token
response carries (7200 s, the commonly documented two hours, only if the field
is missing) and a rotated `refresh_token` in a refresh response always replaces
the stored one.

Higgsfield facts (docs/desk_v1/HIGGSFIELD_MCP_SPIKE.md section 8, runtime
proven 2026-10-02): the protected-resource document at
`https://mcp.higgsfield.ai/.well-known/oauth-protected-resource` names the
resource and its authorization servers; the one that offers registration and
S256 is used; the access token lives about 86399 s; tokens revoke at the
server's `revocation_endpoint`; a registered client cannot be deleted.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import re
import secrets as pysecrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from mc import desk_oauth_hold as _hold
from mc import desk_oauth_profile as _profile
from mc import desk_oauth_replace as _replace
from mc import desk_oauth_saved_guard as _saved_guard
from mc import desk_vault_lock as _vault_lock
from mc import secrets_store
from mc.core import _log

FLOW_TTL_S = 600
HOLD_TTL_S = min(FLOW_TTL_S, 15 * 60)     # a held sign-in waits for the Save no longer than a flow may wait for the vendor
MAX_FLOWS = 16
REFRESH_SKEW_S = 120
DEFAULT_X_LIFETIME_S = 7200
CALLBACK_PATH = '/callback'
LEGACY_X_TOKEN = 'x.oauth-token'     # a static token pasted by hand, honoured until a sign-in exists
X_CALLBACK_PORT = 53682          # fixed: the user types this URL into X's developer portal once

SERVICES: dict[str, dict[str, Any]] = {
    'higgsfield': {
        'label': 'Higgsfield', 'vault': 'oauth.higgsfield', 'profile': 'desk-higgsfield',
        'discovery': 'https://mcp.higgsfield.ai/.well-known/oauth-protected-resource',
        'client_name': 'Clayrune',
    },
    'x': {
        'label': 'X', 'vault': 'oauth.x', 'profile': 'desk-x',
        'authorize': 'https://x.com/i/oauth2/authorize',
        'token': 'https://api.x.com/2/oauth2/token',
        'revoke': 'https://api.x.com/2/oauth2/revoke',
        'scopes': ('tweet.read', 'tweet.write', 'users.read', 'media', 'offline.access'),
        'client_id_secret': 'x.client-id', 'client_secret_secret': 'x.client-secret',
    },
}

# Services whose sign-in belongs to ONE Desk account (several X accounts, one sign-in
# each). Higgsfield is the workspace's single engine sign-in and stays a singleton.
PER_ACCOUNT = frozenset({'x'})
# Any id the Desk can hold: `desk_accounts` takes 1-80 of [A-Za-z0-9_-] and a channel id lifted
# from a presence may carry a '.', so the one limit here is the widest of them (review 2026-10-03:
# a 40-char cap made `desk_account_refs.bind` raise inside every store read).
_ACCOUNT_ID = re.compile(r'^[A-Za-z0-9_.-]{1,80}$')
_PLAIN_ID = re.compile(r'^[a-z0-9_-]{1,40}$')

_lock = threading.RLock()
_flows: dict[str, dict[str, Any]] = {}          # state -> flow
_refresh_locks: dict[str, threading.Lock] = {}  # vault entry name -> lock (see _refresh_lock)
_refresh_locks_guard = threading.Lock()


class OAuthError(Exception):
    """A sign-in step failed. `code` is stable for the UI, `status` the HTTP
    answer the route gives, `message` plain words with no vendor secret in it."""

    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.status = status


def _safe(text: Any, limit: int = 300) -> str:
    s = secrets_store.redact(str(text or ''))
    return ' '.join(s.split())[:limit]


def _http(method: str, url: str, *, headers: dict | None = None, body: bytes | None = None,
          timeout: float = 30) -> tuple[int, dict, bytes]:
    """The one HTTP function in this module; tests replace it. Delegates to the
    engine connector's transport (no redirects followed, bounded body)."""
    from mc import desk_engines
    return desk_engines._http_request(method, url, headers=headers, body=body, timeout=timeout,
                                      max_bytes=1024 * 1024)


def _https_ok(url: Any) -> bool:
    """True for an https URL, or http on loopback (the only cleartext this module
    may use). Endpoints come from provider metadata and dynamic registration, so
    a provider-supplied `http://` address must never receive a code or a token."""
    try:
        u = urllib.parse.urlsplit(str(url or ''))
    except ValueError:
        return False
    return bool(u.hostname) and (u.scheme == 'https' or (
        u.scheme == 'http' and u.hostname in ('127.0.0.1', 'localhost', '::1')))


def _call(method: str, url: str, *, headers: dict | None = None, form: dict | None = None,
          json_body: Any = None) -> tuple[int, Any]:
    if not _https_ok(url):
        raise OAuthError('insecure_endpoint', 'a sign-in address was not secure (https), so nothing was sent', 502)
    h = dict(headers or {})
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
        h['Content-Type'] = 'application/x-www-form-urlencoded'
    elif json_body is not None:
        body = json.dumps(json_body).encode()
        h['Content-Type'] = 'application/json'
    h.setdefault('Accept', 'application/json')
    try:
        status, _rh, data = _http(method, url, headers=h, body=body)
    except Exception as e:  # transport failure: say so, with no vendor text beyond the class
        raise OAuthError('unreachable', f'could not reach {urllib.parse.urlsplit(url).netloc}: '
                                        f'{type(e).__name__}', 502) from e
    try:
        parsed = json.loads(data.decode('utf-8')) if data else {}
    except ValueError:
        parsed = {'_raw': _safe(data.decode('utf-8', errors='replace'))}
    return status, parsed


def _def(service: str) -> dict[str, Any]:
    d = SERVICES.get(service)
    if d is None:
        raise OAuthError('unknown_service', f'unknown service {service!r}', 404)
    return d


def _account(service: str, account_id: str | None) -> str | None:
    """The account a call is about: None = the service's legacy singleton sign-in
    (`oauth.x`, profile `desk-x`), the name every sign-in made before per-account
    names existed lives under. Only `PER_ACCOUNT` services take one."""
    if account_id is None:
        return None
    if service not in PER_ACCOUNT:
        raise OAuthError('not_per_account', f"{_def(service)['label']} has one sign-in for the whole workspace", 400)
    if not isinstance(account_id, str) or not _ACCOUNT_ID.match(account_id):
        raise OAuthError('bad_account', 'that account id is not valid', 400)
    return account_id


def _suffix(acc: str) -> str:
    """The part of a vault / profile name that stands for an account. Vault and
    profile names are lowercase but account ids are case-sensitive, so folding case
    would let `Acct-B` and `acct-b` share one sign-in. An id that is already a plain
    lowercase slug is used as it is; any other id becomes a slug of itself plus a hash
    of the EXACT id, behind a '.' no plain id can contain, so no two ids collide."""
    if _PLAIN_ID.match(acc):
        return acc
    slug = re.sub(r'[^a-z0-9_-]', '-', acc.lower())[:24].strip('.')
    return f'{slug}.{hashlib.sha256(acc.encode("utf-8")).hexdigest()[:12]}'


def vault_name(service: str, account_id: str | None = None) -> str:
    """The vault entry holding this sign-in: `oauth.x` for the legacy singleton,
    `oauth.x.<suffix>` for an account (see `_suffix`)."""
    base = _def(service)['vault']
    acc = _account(service, account_id)
    return base if acc is None else f'{base}.{_suffix(acc)}'


def profile_name(service: str, account_id: str | None = None) -> str:
    """Keep saved bindings; new accounts share the default across sites."""
    base = _def(service)['profile']
    acc = _account(service, account_id)
    old = base if acc is None else f'{base}-{_suffix(acc)}'
    if service not in PER_ACCOUNT:
        return old
    from mc import desk_browser_profiles
    return desk_browser_profiles.oauth_profile(service, acc, old, vault_name(service, acc))


def _refresh_lock(name: str) -> threading.Lock:
    with _refresh_locks_guard:
        return _refresh_locks.setdefault(name, threading.Lock())


def redirect_uri(port: int) -> str:
    return f'http://127.0.0.1:{int(port)}{CALLBACK_PATH}'


def x_redirect_uri() -> str:
    """The exact callback URL the X wizard tells the user to paste."""
    return redirect_uri(X_CALLBACK_PORT)


# -- vault: the ONE write path --------------------------------------------------

def _scope_names(raw: Any) -> list[str]:
    """Scope names from a token response's `scope` (space- or comma-separated text, or a list)."""
    parts = raw if isinstance(raw, (list, tuple)) else str(raw or '').replace(',', ' ').split()
    return [str(p) for p in parts if str(p).strip()]


def _hint(rec: dict) -> str:
    # `scopes=` is what the vendor said it granted. Metadata, never a credential: it is how a
    # caller learns a grant without opening the record (see `granted_scopes`).
    scopes = ','.join(_scope_names(rec.get('scope')))
    return (f"state={'needs_signin' if rec.get('needs_signin') else 'ok'} "
            f"exp={int(rec.get('expires_at') or 0)} refresh={'yes' if rec.get('refresh_token') else 'no'}"
            + (f' scopes={scopes}' if scopes else ''))


def granted_scopes(service: str, account_id: str | None = None) -> frozenset[str] | None:
    """The scopes the vendor granted this sign-in, from the vault entry's metadata
    hint alone: no credential is opened, so this works while the vault is locked
    and leaves no secret-read trace. None when the grant is unknown: no sign-in, a
    hand-pasted token, or a sign-in saved before the hint carried its scopes. A
    caller treats None as "not allowed", never as "allowed"."""
    meta = _meta(service, account_id)
    if meta is None:
        return None
    parts = {k: v for k, _, v in (p.partition('=') for p in (meta.get('hint') or '').split()) if v}
    names = _scope_names(parts.get('scopes', '').replace(',', ' '))
    return frozenset(names) if names else None


def _meta(service: str, account_id: str | None = None) -> dict | None:
    name = vault_name(service, account_id)
    try:
        return next((s for s in secrets_store.list_secrets() if s['name'] == name), None)
    except secrets_store.SecretsError:
        return None


def _store_record(service: str, rec: dict[str, Any], account_id: str | None = None) -> None:
    """THE ONLY place a token enters the vault. `rec` is the full record; the
    entry's policy (`allow_unattended`, `scope`) is kept from an existing entry
    and defaults to the vault's own default (unattended allowed, global) on the
    first sign-in."""
    d = _def(service)
    name = vault_name(service, account_id)
    old = _meta(service, account_id) or {}
    secrets_store.set_secret(
        name, json.dumps(rec, separators=(',', ':')),
        description=f"{d['label']} sign-in made from Connections. Clayrune keeps it fresh.",
        hint=(_hint(rec) + (' app_id_sha256=' + hashlib.sha256(str(rec['client_id']).encode()).hexdigest()
                           if service == 'x' and rec.get('client_id') else '')),
        scope=old.get('scope') or 'global',
        allow_unattended=bool(old.get('allow_unattended', True)),
        entry_type=secrets_store.ENTRY_TOKEN)
    for key in ('access_token', 'refresh_token'):
        if rec.get(key):
            secrets_store.register_dispensed(name, rec[key])


def _read_record(service: str, *, consumer: str, project_id: str | None = None,
                 unattended: bool = False, account_id: str | None = None) -> dict[str, Any]:
    d = _def(service)
    name = vault_name(service, account_id)
    try:
        raw = secrets_store.get_secret_value(name, consumer=consumer, project_id=project_id,
                                             unattended=unattended, internal=True)
    except secrets_store.SecretNotFound as e:
        raise OAuthError('not_connected', f"{d['label']} is not signed in yet") from e
    except secrets_store.VaultLocked as e:      # not a dead sign-in: nothing is marked, nothing is lost
        raise OAuthError(_vault_lock.VAULT_LOCKED, _vault_lock.SIGNIN_REASON, 409) from e
    except secrets_store.SecretsError as e:
        raise OAuthError('unavailable', _safe(e)) from e
    try:
        rec = json.loads(raw)
    except ValueError as e:
        raise OAuthError('needs_signin', f"the saved {d['label']} sign-in is damaged; sign in again") from e
    if not isinstance(rec, dict) or not rec.get('access_token'):
        raise OAuthError('needs_signin', f"the saved {d['label']} sign-in is incomplete; sign in again")
    for key in ('access_token', 'refresh_token'):
        if rec.get(key):
            secrets_store.register_dispensed(name, rec[key])
    return rec


# -- status ---------------------------------------------------------------------

# What `status` says of an X sign-in made before its entry recorded which app made it (no `app_id_sha256`).
# `desk_connect.signin_reuse` recognises it and checks the stored record instead.
APP_UNCONFIRMED = 'Sign in again to confirm this app\'s saved details.'


def status(service: str, account_id: str | None = None, *, open_entry: bool = True) -> dict[str, Any]:
    """`{state: connected|needs_signin|vault_locked|not_connected, reason}` from the
    vault's state. Saved app references are checked server-side, without network
    calls, including the token's bound Client ID. `vault_locked` is not a
    dead sign-in: nothing needs signing in again, the vault needs unlocking.
    `open_entry=False` answers from metadata alone (no credential is decrypted), for
    callers that must not open one, such as the approval gate."""
    d = _def(service)
    if service == 'x':
        from mc import desk_oauth_app_refs as app_refs
        # `problem()` probes the bound app entries (decrypts them): not for a caller
        # that must open no credential.
        issue = app_refs.problem() if open_entry else None
        if issue:
            return {'state': issue['state'], 'reason': issue['reason']}
    meta = _meta(service, account_id)
    if meta is None:
        return {'state': 'not_connected', 'reason': None}
    # The hint is metadata, readable while the vault is locked, so a sign-in the vendor
    # really rejected still says so; only then is a locked vault told apart from an
    # unreadable entry (`desk_vault_lock`: a locked vault loses no sign-in).
    parts = {k: v for k, _, v in (p.partition('=') for p in (meta.get('hint') or '').split()) if v}
    if parts.get('state') == 'needs_signin':
        return {'state': 'needs_signin', 'reason': f"{d['label']} no longer accepts the saved sign-in; sign in again"}
    try:
        exp = int(parts.get('exp') or 0)
    except ValueError:
        exp = 0
    if exp and exp < time.time() and parts.get('refresh') != 'yes':
        return {'state': 'needs_signin', 'reason': 'the sign-in ran out; sign in again'}
    opened = _vault_lock.probe(vault_name(service, account_id), open_entry=open_entry)
    if opened == _vault_lock.LOCKED:
        return {'state': _vault_lock.VAULT_LOCKED, 'reason': _vault_lock.SIGNIN_REASON}
    if opened == _vault_lock.UNREADABLE:
        return {'state': 'needs_signin', 'reason': 'the saved sign-in can no longer be opened; sign in again'}
    if service == 'x' and app_refs.bound('x.client-id'):
        if not parts.get('app_id_sha256'):
            return {'state': 'needs_signin', 'reason': APP_UNCONFIRMED}
        try:
            from mc import secret_field_refs
            # The fingerprint decrypts the bound Client ID: skipped when no credential may be opened.
            if open_entry and not hmac.compare_digest(parts.get('app_id_sha256', ''), secret_field_refs.fingerprint('x.client-id')):
                return {'state': 'needs_signin', 'reason': app_refs.CHANGED}
        except secrets_store.SecretsError:
            return {'state': 'needs_signin', 'reason': 'Reconnect this service because its saved entry is unavailable.'}
    return {'state': 'connected', 'reason': None}


def overview(account_id: str | None = None) -> dict[str, Any]:
    """Everything Connections needs to paint the guided cards, from the vault's
    metadata only (names and states, never a value). `account_id` (an X account's
    `oauth_arg`) makes the `x` state that account's own sign-in; None = the legacy
    singleton, as before."""
    try:
        have = {s['name'] for s in secrets_store.list_secrets()}
    except secrets_store.SecretsError:
        have = set()
    out: dict[str, Any] = {'higgsfield': status('higgsfield'),
                           'x': {**status('x', account_id), 'app': x_app_state(), 'callback_url': x_redirect_uri(),
                                 'scopes': list(SERVICES['x']['scopes'])}}
    for key, d in KEY_SERVICES.items():
        out[key] = {'saved': d['vault'] in have, 'vault_entry': d['vault']}
    return out


def x_app_state() -> dict[str, bool]:
    """Which of X's two app credentials the human has saved (names only)."""
    d = SERVICES['x']
    try:
        have = {s['name'] for s in secrets_store.list_secrets()}
    except secrets_store.SecretsError:
        have = set()
    return {'client_id': d['client_id_secret'] in have, 'client_secret': d['client_secret_secret'] in have}


# -- start ----------------------------------------------------------------------

def _pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(pysecrets.token_bytes(48)).rstrip(b'=').decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    return verifier, challenge


def _vault_plain(name: str, *, project_id: str | None = None, unattended: bool = False) -> str | None:
    """An app credential the human saved (X Client ID / secret). None if absent.
    `unattended` / `project_id` are the caller's, so the entry's own policy
    (`allow_unattended`, `scope`) applies to this read as it does to the token's."""
    try:
        return secrets_store.get_secret_value(name, consumer='desk_oauth', project_id=project_id,
                                              unattended=unattended)
    except secrets_store.SecretNotFound:
        return None
    except secrets_store.SecretsError as e:
        raise OAuthError('unavailable', _safe(e)) from e


def _discover_higgsfield() -> dict[str, Any]:
    d = SERVICES['higgsfield']
    status_, prm = _call('GET', d['discovery'])
    if status_ != 200 or not isinstance(prm, dict) or not prm.get('resource'):
        raise OAuthError('discovery_failed', 'could not read how to sign in to Higgsfield', 502)
    if not _https_ok(prm['resource']):
        raise OAuthError('insecure_endpoint', 'Higgsfield offered a sign-in address that is not secure, so nothing was sent', 502)
    for asu in prm.get('authorization_servers') or []:
        st, meta = _call('GET', str(asu).rstrip('/') + '/.well-known/oauth-authorization-server')
        if (st == 200 and isinstance(meta, dict) and meta.get('registration_endpoint')
                and meta.get('authorization_endpoint') and meta.get('token_endpoint')
                and 'S256' in (meta.get('code_challenge_methods_supported') or [])):
            for k in ('registration_endpoint', 'authorization_endpoint', 'token_endpoint'):
                if not _https_ok(meta[k]):
                    raise OAuthError('insecure_endpoint', 'Higgsfield offered a sign-in address that is not secure, so nothing was sent', 502)
            if meta.get('revocation_endpoint') and not _https_ok(meta['revocation_endpoint']):
                meta = {k: v for k, v in meta.items() if k != 'revocation_endpoint'}
            return {'resource': prm['resource'], 'scopes': list(prm.get('scopes_supported') or []),
                    'meta': meta}
    raise OAuthError('discovery_failed', 'Higgsfield did not offer a sign-in this app can use', 502)


class _CallbackServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False      # a second Clayrune (or anything) on the X port must fail, not share it


_PAGE = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
         '<title>Clayrune</title><body style="font:16px system-ui;max-width:32em;margin:15vh auto;padding:0 1em">'
         '<h2>{head}</h2><p>{msg}</p><p>{tail}</p></body>')


class _CallbackHandler(BaseHTTPRequestHandler):
    server_version = 'Clayrune'

    def log_message(self, *a):          # the request line carries the sign-in code: never log it
        return

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        if parts.path != CALLBACK_PATH:
            self.send_error(404)
            return
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
        later: list[Callable[[], Any]] = []
        ok, msg, outcome = _complete(params, later)
        tail = ('Go back to Clayrune and press Save. Nothing is saved until you do.' if outcome == 'held'
                else 'You can close this tab and go back to Clayrune.' if ok
                else 'Go back to Clayrune and try again.')
        heading = {'error': 'Sign in did not finish', 'discard': 'Sign-in was not saved'}.get(outcome, 'You are signed in')
        body = _PAGE.format(head=heading, msg=html.escape(msg), tail=tail).encode()
        self.send_response(200 if ok else 400)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        try:
            self.end_headers()
            self.wfile.write(body)
        finally:        # after the page: a publish can take minutes, and the browser waits on this response
            for job in later:
                job()


def _open_listener(port: int) -> _CallbackServer:
    try:
        srv = _CallbackServer(('127.0.0.1', port), _CallbackHandler)
    except OSError as e:
        raise OAuthError('port_busy', f'Clayrune could not open the sign-in return address (port {port} is in '
                                      f'use by another program). Close it and try again.', 409) from e
    threading.Thread(target=srv.serve_forever, name='desk-oauth-callback', daemon=True).start()
    return srv


def _close_listener(srv: _CallbackServer | None) -> None:
    if srv is None:
        return

    def _stop():
        try:
            srv.shutdown()
            srv.server_close()
        except Exception as e:
            _log(f'[desk_oauth] closing the sign-in listener failed: {type(e).__name__}', flush=True)
    threading.Thread(target=_stop, name='desk-oauth-close', daemon=True).start()


def _expire(state: str) -> None:
    """TTL end of a flow nobody finished: close its listener, mark it."""
    with _lock:
        flow = _flows.get(state)
        if flow is None or flow['status'] != 'pending':
            return
        flow['status'], flow['message'] = 'error', 'The sign-in took too long. Start again.'
        flow.pop('verifier', None)
        srv = flow.pop('listener', None)
    _close_listener(srv)
    _forget_profile(flow)
    if flow['service'] == 'x':
        secrets_store.audit_event('x_signin_failed', name=vault_name('x', flow.get('account_id')), reason='callback_timeout')


def _forget_profile(flow: dict) -> None:
    """Remove the pane profile THIS flow created (never one that was already there), once.
    Called when a held-mode flow ends without its sign-in being saved. The pop makes it
    once-only and lets `consume_held` (the Save landed: the profile is the saved login) disarm it."""
    with _lock:
        created = flow.pop('profile_created', False)
    if created:
        _profile.forget(flow.get('profile'))


def _retire(flows: list[dict]) -> None:
    """End flows already removed from `_flows` (evicted, superseded, cancelled): close the
    listener, drop and revoke what a held-mode one holds, remove the profile it created.
    Runs with no lock held: the revoke is a network call and the profile close can wait on Chromium."""
    for f in flows:
        with _lock:
            f['cancelled'] = True
            srv = f.pop('listener', None)
        _close_listener(srv)
        if f.get('hold'):
            _hold.discard(f['flow_id'])     # revokes; its on_drop removes the profile if one was held
            _forget_profile(f)              # and when nothing was held yet (the sign-in was still in the browser)


def _flow_by_id(flow_id: str) -> dict | None:
    """Caller holds `_lock`."""
    for f in _flows.values():
        if f['flow_id'] == flow_id:
            return f
    return None


def start(service: str, account_id: str | None = None, *, hold: dict | None = None) -> dict[str, Any]:
    """Open a sign-in flow -> `{flow_id, auth_url, redirect_uri, profile}`. The
    caller opens `auth_url` in the browser pane on `profile`. Human-gated by the
    route; this function only builds the request and remembers the secrets of the
    flow (verifier, client) in memory. `account_id` names the Desk account the
    sign-in is for (its own vault entry and profile); None is the legacy one.

    `hold` (the Connect flow's Details step): the token is NOT stored when the
    callback arrives, it is held in memory (`desk_oauth_hold`) for the Save to claim.
    The human card route may stamp `auto_save_account_id` for a validated existing
    X account: `x_card_signin` verifies the handle and claims it on callback.
    `{'account_id': the Desk account the Save will create, 'client_id' /
    'client_secret': X's app as typed and not stored yet}`. The answer then also
    carries `claim`, the secret that binds the held sign-in to this caller, and
    `hold_ttl_s`."""
    d = _def(service)
    account_id = _account(service, account_id)
    app = dict(hold) if hold is not None else None
    if app is not None:
        from mc import desk_oauth_app_refs as app_refs, secret_field_refs
        try:
            for key in ('client_id', 'client_secret'):
                if isinstance(app.get(key), dict):
                    app_refs.value(app[key])
        except secret_field_refs.FieldRefError as e:
            raise OAuthError(e.code, str(e), 409) from None
    if secrets_store.is_locked():        # the token is written to the vault only after the human finishes at the
        # vendor: a locked vault is reported now, before discovery, a port or the sign-in page, never after.
        raise OAuthError('vault_locked', 'Unlock the vault first, then sign in', 409)
    if service == 'x' and not ((app or {}).get('client_id') or _vault_plain(d['client_id_secret'])):     # fail before a port is opened
        raise OAuthError('app_missing', 'Save your X Client ID first (step 2), then sign in', 409)
    if service == 'higgsfield':
        disc = _discover_higgsfield()        # network first: a failure here opens nothing
    _drop_pending(service, supersede_held=app is not None)
    # Read AFTER the drop above (which removes a profile an earlier held flow created) and BEFORE the pane
    # opens: a profile that is already there is never this flow's to delete (`desk_oauth_profile`).
    from mc import desk_browser_profiles
    created = (app is not None and profile_name(service, account_id) != desk_browser_profiles.shared_default()
               and not _profile.existed(profile_name(service, account_id)))
    srv = _open_listener(X_CALLBACK_PORT if service == 'x' else 0)
    try:
        return _start_flow(service, d, srv, disc if service == 'higgsfield' else None, account_id, app, created)
    except BaseException:
        _close_listener(srv)
        raise


def _drop_pending(service: str, *, supersede_held: bool = False) -> None:
    """Ending an earlier unfinished sign-in of this service (its port may be the
    one the next flow needs). A HELD sign-in waits on its own timer (`desk_oauth_hold`),
    not the flow's age; a new held sign-in of the same service replaces it."""
    with _lock:
        now = time.time()
        gone = []
        for k, f in _flows.items():
            if f.get('saving'):         # a Save is writing it right now
                continue
            if f['status'] == 'held':
                if not _hold.alive(f['flow_id']) or (supersede_held and f['service'] == service):
                    gone.append(k)
            elif now - f['created'] > FLOW_TTL_S or (f['service'] == service and f['status'] == 'pending'):
                gone.append(k)
        dropped = [_flows.pop(k) for k in gone]
    _retire(dropped)


def _start_flow(service: str, d: dict, srv: _CallbackServer, disc: dict | None,
                account_id: str | None = None, hold: dict | None = None,
                profile_created: bool = False) -> dict[str, Any]:
    redirect = redirect_uri(srv.server_address[1])
    verifier, challenge = _pkce()
    state = pysecrets.token_urlsafe(24)
    flow: dict[str, Any] = {'service': service, 'verifier': verifier, 'redirect': redirect,
                            'flow_id': pysecrets.token_urlsafe(12), 'created': time.time(),
                            'status': 'pending', 'message': '', 'listener': srv, 'account_id': account_id}
    if hold is not None:
        flow['hold'] = {'claim': pysecrets.token_urlsafe(24), 'account_id': hold.get('account_id'),
                        'auto_save_account_id': hold.get('auto_save_account_id'),
                        'release': hold.get('release'),
                        'media_reconnect': hold.get('media_reconnect') is True,
                        'app': {k: hold[k] for k in ('client_id', 'client_secret') if hold.get(k)}}
        flow['profile'] = profile_name(service, account_id)
        flow['profile_created'] = bool(profile_created)
    if service == 'higgsfield':
        assert disc is not None
        meta, scopes = disc['meta'], disc['scopes']
        st, dcr = _call('POST', meta['registration_endpoint'], json_body={
            'client_name': d['client_name'], 'redirect_uris': [redirect],
            'token_endpoint_auth_method': 'none',
            'grant_types': ['authorization_code', 'refresh_token'],
            'response_types': ['code'], 'scope': ' '.join(scopes)})
        if st >= 300 or not isinstance(dcr, dict) or not dcr.get('client_id'):
            # A refused registration body carries no secret; log it so the refusal is visible.
            _log(f'[desk_oauth] higgsfield client registration refused: HTTP {st} '
                 f'{_safe(json.dumps(dcr) if isinstance(dcr, dict) else dcr, 200)}', flush=True)
            raise OAuthError('register_failed', f'Higgsfield did not accept this app\'s sign-in request '
                                                f'(HTTP {st})', 502)
        flow.update(client_id=dcr['client_id'], token_endpoint=meta['token_endpoint'],
                    revocation_endpoint=meta.get('revocation_endpoint'), resource=disc['resource'],
                    issuer=meta.get('issuer'), scope=' '.join(scopes))
        params = {'response_type': 'code', 'client_id': dcr['client_id'], 'redirect_uri': redirect,
                  'scope': ' '.join(scopes), 'state': state, 'code_challenge': challenge,
                  'code_challenge_method': 'S256', 'resource': disc['resource']}
        base = meta['authorization_endpoint']
    else:
        from mc import desk_oauth_app_refs as app_refs, secret_field_refs
        try:
            client_id = app_refs.value(((flow.get('hold') or {}).get('app') or {}).get('client_id')) or _vault_plain(d['client_id_secret'])
        except secret_field_refs.FieldRefError as e:
            raise OAuthError(e.code, str(e), 409) from None
        if not client_id:
            raise OAuthError('app_missing', 'Save your X Client ID first (step 2), then sign in', 409)
        scope = ' '.join(d['scopes'])
        flow.update(client_id=client_id, token_endpoint=d['token'], revocation_endpoint=d['revoke'],
                    resource=None, issuer=None, scope=scope)
        params = {'response_type': 'code', 'client_id': client_id, 'redirect_uri': redirect,
                  'scope': scope, 'state': state, 'code_challenge': challenge,
                  'code_challenge_method': 'S256'}
        base = d['authorize']
    evicted = []
    with _lock:
        while len(_flows) >= MAX_FLOWS:
            oldest = [k for k in _flows if not _flows[k].get('saving')] or list(_flows)
            old = _flows.pop(min(oldest, key=lambda k: _flows[k]['created']), None)
            if old is not None:
                evicted.append(old)
        _flows[state] = flow
    _retire(evicted)        # the evicted one's held token and created profile go with it, now
    timer = threading.Timer(FLOW_TTL_S, _expire, args=(state,))
    timer.daemon = True
    timer.start()
    _log(f"[desk_oauth] sign-in started for {service}", flush=True)
    out = {'flow_id': flow['flow_id'], 'auth_url': base + '?' + urllib.parse.urlencode(params),
           'redirect_uri': redirect, 'profile': profile_name(service, account_id)}
    if flow.get('hold'):
        out.update(claim=flow['hold']['claim'], hold_ttl_s=HOLD_TTL_S)
    if service == 'x':
        from mc import desk_oauth_app_refs as app_refs
        if any(isinstance(v, dict) for v in ((flow.get('hold') or {}).get('app') or {}).values()) or app_refs.bound('x.client-id'):
            from mc import desk_oauth_private_pane
            try:
                out['pane_session_id'] = desk_oauth_private_pane.open_signin(out['auth_url'], out['profile'])
                out['auth_url'] = ''
            except OAuthError:
                with _lock:
                    _flows.pop(state, None)
                _retire([flow])
                raise
    if service == 'x':
        secrets_store.audit_event('x_signin_started', name=vault_name(service, account_id), requested=d['scopes'])
    return out


def flow_status(flow_id: str) -> dict[str, Any]:
    """`{status: pending|done|held|error|unknown, message}` for the page's poll. Never
    carries the state, the verifier, the claim or a token. `held` = signed in and
    waiting in memory for the Save (`held_ttl_s` seconds left)."""
    with _lock:
        for f in _flows.values():
            if f['flow_id'] == flow_id:
                if f['status'] == 'pending' and time.time() - f['created'] > FLOW_TTL_S:
                    return {'status': 'error', 'message': 'The sign-in took too long. Start again.'}
                if f['status'] == 'held':
                    left = _hold.alive(flow_id)
                    if not left:
                        return {'status': 'unknown', 'message': _hold.GONE, 'service': f['service']}
                    from mc.desk_connect import x_card_signin
                    return {'status': 'held', 'message': f['message'], 'service': f['service'], 'held_ttl_s': left,
                            **x_card_signin.public(f)}
                return {'status': f['status'], 'message': f['message'], 'service': f['service']}
    return {'status': 'unknown', 'message': 'No sign-in is waiting. If the server restarted, a sign-in that was not saved is gone: sign in again.'}


def cancel_flow(flow_id: str, claim: str) -> dict[str, Any]:
    """The person backed out of a held sign-in (or left the flow): close its listener if the
    vendor page is still open, drop and revoke what was held, and remove the pane profile this
    flow created. Needs the `claim` the start answered with, so a flow id read off the poll
    cannot end someone else's sign-in. A wrong claim changes nothing and answers the same as a
    flow that is not there. Works mid-exchange too: the callback sees `cancelled` and holds
    nothing (`_complete`). A Save that is writing it right now is not interrupted."""
    with _lock:
        f = None
        for cand in _flows.values():
            h = cand.get('hold')
            if cand['flow_id'] == flow_id and h and isinstance(claim, str) and hmac.compare_digest(
                    h['claim'].encode(), claim.encode()):
                f = cand
                break
        if f is None:
            return {'ok': False}
        if f.get('saving') or f['status'] == 'resuming':
            return {'ok': False, 'busy': True}
        _flows.pop(next(k for k, v in _flows.items() if v is f))
    _retire([f])
    if f['service'] == 'x':
        secrets_store.audit_event('x_signin_cancelled', name=vault_name('x', f.get('account_id')))
    _log(f"[desk_oauth] held sign-in for {f['service']} cancelled", flush=True)
    return {'ok': True}


def save_client_id(service: str, fields: dict) -> str | None:
    """The app Client ID a Save of this service would store or use: the one typed in the form,
    else the one already in the vault. None for a service whose app is registered per sign-in
    (Higgsfield), where there is nothing to compare."""
    if service != 'x':
        return None
    from mc import desk_oauth_app_refs as app_refs, secret_field_refs
    try:
        return app_refs.value((fields or {}).get('client_id')) or _vault_plain(SERVICES['x']['client_id_secret'])
    except secret_field_refs.FieldRefError as e:
        raise OAuthError(e.code, str(e), 409) from None


def _same_app(held_client_id: Any, save_client_id_: str | None) -> bool:
    if save_client_id_ is None:
        return True
    return isinstance(held_client_id, str) and hmac.compare_digest(held_client_id.encode(), save_client_id_.encode())


def commit_held(service: str, flow_id: str, claim: str, account_id: str | None, undo,
                *, client_id: str | None = None) -> dict[str, Any]:
    """The Save claims a held sign-in: write it to the vault under the account's own entry and
    push an undo that restores the previous entry (or removes a new one). A dead saved X
    sign-in may be replaced. A working token can be replaced by the matching
    account's release-bound reconnect. `account_id` is the ARGUMENT of this module
    (None = the legacy singleton). `client_id` is the app the Save stores or uses
    (`save_client_id`): the held sign-in was minted for one app and is refused for another.
    The hold is TAKEN in one step (`desk_oauth_hold.take`), so an expiry cannot revoke it
    mid-write, and is given back when the write fails so the person can press Save again.
    Raises OAuthError; never returns a token."""
    from mc.desk_connect import x_card_signin
    with _lock:
        x_card_signin.require_save_allowed(_flow_by_id(flow_id))
    try:
        e = _hold.take(flow_id, claim, service)
    except _hold.HoldError as ex:
        raise OAuthError(ex.code, str(ex), ex.status) from ex
    with _lock:
        f = _flow_by_id(flow_id)
        if f is not None:
            f['saving'] = True
    name = vault_name(service, account_id)
    try:
        if not _same_app(e['rec'].get('client_id'), client_id):
            raise OAuthError('app_mismatch', _hold.APP_MISMATCH, 409)
        try:
            with _refresh_lock(name):
                if (f and (f.get('hold', {}).get('release') or f.get('hold', {}).get('media_reconnect'))
                        and f.get('card_signin', {}).get('matched')
                        and account_id == f.get('account_id')):
                    _replace.store_with_undo(service, e['rec'], account_id, undo, reconnect=True)
                else:
                    _replace.store_with_undo(service, e['rec'], account_id, undo)
        except secrets_store.SecretsError as ex:
            raise OAuthError('vault_refused', f'the sign-in could not be saved: {_safe(ex)}', 400) from ex
    except BaseException:
        with _lock:
            f = _flow_by_id(flow_id)
            if f is not None:
                f['saving'] = False
        _hold.give_back(flow_id, e)
        raise
    e['rec'] = None
    e['app'] = {}
    e['on_drop'] = None
    return {'vault': name}


def consume_held(flow_id: str, *, keep_result: bool = False) -> None:
    """The Save is durable: the held sign-in is now the saved one. Forget it, no revoke, and
    keep the pane profile (it is now the saved login's browser). `keep_result`
    retains a value-free done result so the card's poll can observe auto-save."""
    _hold.consume(flow_id)
    with _lock:
        for k, f in list(_flows.items()):
            if f['flow_id'] == flow_id:
                f.pop('profile_created', None)
                if keep_result:
                    f['status'] = 'resuming' if (f.get('hold') or {}).get('release') else 'done'
                else:
                    _flows.pop(k, None)


def held_account(service: str, flow_id: str, claim: str, client_id: str | None = None) -> str | None:
    """The Desk account id the held sign-in was started for (None for a service with no account).
    Refuses early, before the Save writes anything, a sign-in minted for a different app."""
    try:
        return _hold.account_of(flow_id, claim, service, client_id=client_id)
    except _hold.HoldError as ex:
        raise OAuthError(ex.code, str(ex), ex.status) from ex


def revoke_record(service: str, rec: dict | None, *, app: dict | None = None) -> bool | None:
    """Revoke both tokens of a sign-in record at the vendor (best effort). True only when
    every token sent was answered 2xx; None when the vendor offers no revocation."""
    if not rec or not rec.get('revocation_endpoint'):
        return None
    results = []
    for key in ('refresh_token', 'access_token'):
        if not rec.get(key):
            continue
        form = {'token': rec[key], 'token_type_hint': key, 'client_id': rec.get('client_id') or ''}
        headers: dict[str, str] = {}
        try:
            _client_auth(service, form, headers, app=app)
            st, _b = _call('POST', rec['revocation_endpoint'], headers=headers, form=form)
            results.append(200 <= st < 300)
        except OAuthError:
            results.append(False)
    return bool(results) and all(results)


# -- exchange / callback --------------------------------------------------------

def _client_auth(service: str, form: dict, headers: dict, *, project_id: str | None = None,
                 unattended: bool = False, app: dict | None = None) -> None:
    """Add the client's own authentication to a token-endpoint call. X: a
    confidential app sends Basic client_id:secret and no body client_id; a
    public one (no saved secret) sends client_id in the body. Higgsfield is a
    public client. `app` = the app's credentials as typed in the Connect flow and
    not stored yet (a held sign-in): they win over the vault's."""
    if service != 'x':
        return
    d = SERVICES['x']
    app = app or {}
    from mc import desk_oauth_app_refs as app_refs, secret_field_refs
    check_current = isinstance(app.get('client_id'), dict) or app_refs.bound(d['client_id_secret'])
    try:
        secret = app_refs.value(app.get('client_secret'), project_id=project_id, unattended=unattended) or _vault_plain(
            d['client_secret_secret'], project_id=project_id, unattended=unattended)
        current = app_refs.value(app.get('client_id'), project_id=project_id, unattended=unattended)
        if not current and (check_current or not form.get('client_id')):
            current = _vault_plain(d['client_id_secret'], project_id=project_id, unattended=unattended)
    except secret_field_refs.FieldRefError as e:
        raise OAuthError(e.code, str(e), 409) from None
    cid = form.get('client_id') or current or ''
    if check_current and not app_refs.check_id(cid, current):
        raise OAuthError('needs_signin', app_refs.CHANGED, 409)
    if secret:
        headers['Authorization'] = 'Basic ' + base64.b64encode(f'{cid}:{secret}'.encode()).decode()
        form.pop('client_id', None)
    else:
        form['client_id'] = cid


def _token_response(service: str, st: int, body: Any, what: str) -> dict[str, Any]:
    if st >= 300 or not isinstance(body, dict) or not body.get('access_token'):
        err = body.get('error') if isinstance(body, dict) else None
        # A refresh the provider answers 400/401 will never work by retrying, whatever
        # the error code says (X also sends invalid_request / invalid_client): the
        # human has to sign in again. Left as 'connected' it would retry on every publish.
        if st in (400, 401) and (what == 'refresh' or err in ('invalid_grant', 'invalid_token', 'unauthorized_client')):
            raise OAuthError('needs_signin', f"{SERVICES[service]['label']} no longer accepts the saved sign-in; sign in again")
        raise OAuthError(f'{what}_failed', f"{SERVICES[service]['label']} did not accept the {what} "
                                           f"(HTTP {st}{': ' + _safe(err) if err else ''})", 502)
    return body


def complete(params: dict[str, str]) -> tuple[bool, str]:
    """The callback. `params` is the redirect's query. Returns `(ok, message)`
    for the page the user sees; the flow's own status is updated for the poll."""
    ok, msg, _ = _complete(params)
    return ok, msg


def _complete(params: dict[str, str], later: list | None = None) -> tuple[bool, str, str]:
    """Return the callback page outcome, including a held sign-in that can only be discarded.
    With `later`, a release-bound publish is appended to it instead of run here, so the caller
    can answer the browser first; the flow stays `resuming` until that job has run."""
    state = params.get('state') or ''
    with _lock:
        flow = None
        for k, f in _flows.items():
            if hmac.compare_digest(k.encode(), state.encode()):
                flow = f
                break
        if flow is None or time.time() - flow['created'] > FLOW_TTL_S or flow['status'] != 'pending':
            return False, 'This sign-in link is not valid any more. Go back to Clayrune and start again.', 'error'
        flow['status'] = 'working'
    service = flow['service']
    account_id = flow.get('account_id')
    label = SERVICES[service]['label']
    vault = vault_name(service, account_id)

    def fail(msg: str, reason: str) -> tuple[bool, str, str]:
        with _lock:
            flow['status'], flow['message'] = 'error', msg
            flow.pop('verifier', None)
            (flow.get('hold') or {}).pop('app', None)
            srv = flow.pop('listener', None)
        _close_listener(srv)
        _forget_profile(flow)
        if service == 'x':
            secrets_store.audit_event('x_signin_failed', name=vault, reason=reason)
        _log(f'[desk_oauth] sign-in for {service} failed ({reason})', flush=True)
        return False, msg, 'error'

    if params.get('error'):
        reason = params['error'] if params['error'] in ('access_denied', 'invalid_scope', 'invalid_request') else 'authorize_refused'
        return fail(f'{label} did not finish signing you in ({reason}).', reason)
    if flow.get('issuer') and params.get('iss') and params['iss'] != flow['issuer']:
        return fail(f'{label} answered from an address this app does not expect, so nothing was saved.', 'unexpected_issuer')
    code = params.get('code')
    if not code:
        return fail(f'{label} sent no sign-in code. Start again.', 'missing_code')
    form = {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': flow['redirect'],
            'client_id': flow['client_id'], 'code_verifier': flow['verifier']}
    if flow.get('resource'):
        form['resource'] = flow['resource']
    headers: dict[str, str] = {}
    hold = flow.get('hold')
    try:
        _client_auth(service, form, headers, app=(hold or {}).get('app'))
        st, body = _call('POST', flow['token_endpoint'], headers=headers, form=form)
        tok = _token_response(service, st, body, 'sign-in')
        life = tok.get('expires_in')
        life = int(life) if isinstance(life, (int, float)) and life > 0 else (
            DEFAULT_X_LIFETIME_S if service == 'x' else 3600)
        rec = {'v': 1, 'access_token': tok['access_token'], 'refresh_token': tok.get('refresh_token') or '',
               'expires_at': int(time.time()) + life, 'client_id': flow['client_id'],
               'token_endpoint': flow['token_endpoint'], 'revocation_endpoint': flow.get('revocation_endpoint'),
               'resource': flow.get('resource'), 'scope': tok.get('scope') if service == 'x' else tok.get('scope') or flow.get('scope'),
               'needs_signin': False}
        secrets_store.register_dispensed(vault, rec['access_token'])
        if rec['refresh_token']:
            secrets_store.register_dispensed(vault, rec['refresh_token'])
        from mc.desk_connect import x_card_signin
        x_card_signin.confirm(flow, rec)
        if hold:        # the Connect flow's Details step: the Save writes it (commit_held), a back-out never does
            with _lock:     # cancelled while the code was being exchanged: hold nothing, undo what the vendor minted
                cancelled = bool(flow.get('cancelled'))
                if not cancelled:
                    _hold.put(flow['flow_id'], hold['claim'], service, hold.get('account_id'), rec,
                              hold.get('app'), HOLD_TTL_S, on_drop=lambda: _forget_profile(flow),
                              account_arg=account_id)
            if cancelled:
                _saved_guard.revoke_unless_saved(service, account_id, rec, app=hold.get('app'))
                rec = None
                _forget_profile(flow)
                return False, 'This sign-in was cancelled. Nothing was kept.', 'error'
        else:
            with _refresh_lock(vault):      # a refresh in flight must not land after (or over) this sign-in
                _store_record(service, rec, account_id)
    except OAuthError as e:
        return fail(str(e), e.code)
    except secrets_store.SecretsError as e:
        return fail(f'Signed in, but the sign-in could not be saved: {_safe(e)}', 'vault_refused')
    except Exception as e:      # e.g. a vault OSError: end the flow and free the port, never leave it 'working'
        _log(f'[desk_oauth] saving the {service} sign-in failed: {type(e).__name__}', flush=True)
        return fail(f'Signed in, but the sign-in could not be saved ({type(e).__name__}). Try again.', 'save_error')
    saved = x_card_signin.save(flow) if hold else False
    held = bool(hold) and not saved
    if service == 'x':
        card = flow.get('card_signin') or {}
        reported = set(_scope_names(rec.get('scope')))
        secrets_store.audit_event('x_signin_result', name=vault, result='held' if held else 'saved',
                                  reason=card.get('reason'), returned_scopes=sorted(reported.intersection(
                                      (*SERVICES['x']['scopes'], 'media.write'))))
    release = hold.get('release') if saved and hold else None

    def settle() -> str:
        if release:
            from mc import desk_reconnect_release
            desk_reconnect_release.resume_after_signin(flow, hold['auto_save_account_id'], release)
        msg = (x_card_signin.public(flow).get('message') or
               (f'{label} is signed in. Go back to Clayrune and press Save.' if held else f'{label} is connected.'))
        with _lock:
            flow['status'], flow['message'] = ('held' if held else 'done'), msg
            flow.pop('verifier', None)
            (flow.get('hold') or {}).pop('app', None)       # the held record keeps its own copy for the Save
            srv = flow.pop('listener', None)
        _close_listener(srv)
        _log(f'[desk_oauth] {service} {"signed in, held for the Save" if held else "connected"}', flush=True)
        if not held:
            from mc import desk_engine_schemas
            desk_engine_schemas.connection_saved(service, 'oauth', token=rec['access_token'])
        return msg

    if release and later is not None:
        with _lock:     # free the fixed X port now: the next post's reconnect must not wait for this publish
            srv = flow.pop('listener', None)
        _close_listener(srv)
        later.append(settle)
        return True, f'{label} is signed in. Your approved post is publishing now.', 'saved'
    msg = settle()
    if not held:
        return True, msg, 'saved'
    return True, msg, 'held' if x_card_signin.public(flow).get('save_allowed', True) else 'discard'


# -- use + refresh --------------------------------------------------------------

def _refresh(service: str, rec: dict[str, Any], *, project_id: str | None = None,
             unattended: bool = False, account_id: str | None = None) -> dict[str, Any]:
    label = SERVICES[service]['label']
    if not rec.get('refresh_token'):
        _store_record(service, {**rec, 'needs_signin': True}, account_id)
        raise OAuthError('needs_signin', f'The {label} sign-in ran out; sign in again')
    form = {'grant_type': 'refresh_token', 'refresh_token': rec['refresh_token'],
            'client_id': rec.get('client_id') or ''}
    if rec.get('resource'):
        form['resource'] = rec['resource']
    headers: dict[str, str] = {}
    _client_auth(service, form, headers, project_id=project_id, unattended=unattended)
    st, body = _call('POST', rec['token_endpoint'], headers=headers, form=form)
    try:
        tok = _token_response(service, st, body, 'refresh')
    except OAuthError as e:
        if e.code == 'needs_signin':
            _store_record(service, {**rec, 'needs_signin': True}, account_id)
        raise
    life = tok.get('expires_in')
    life = int(life) if isinstance(life, (int, float)) and life > 0 else (
        DEFAULT_X_LIFETIME_S if service == 'x' else 3600)
    new = {**rec, 'access_token': tok['access_token'],
           'refresh_token': tok.get('refresh_token') or rec['refresh_token'],
           'expires_at': int(time.time()) + life, 'needs_signin': False}
    if 'scope' in tok:
        # The vendor's answer replaces what we recorded: a grant that narrowed must
        # stop reading as the old one (the hint feeds the media-scope check). Only a
        # response with no scope field keeps the old scopes.
        new['scope'] = tok['scope']
    _store_record(service, new, account_id)
    return new


def access_token(service: str, *, consumer: str, project_id: str | None = None,
                 unattended: bool = False, account_id: str | None = None) -> str:
    """A bearer token good for the next `REFRESH_SKEW_S` seconds, refreshing it
    first when it is about to lapse. Raises OAuthError: `not_connected`,
    `needs_signin` (the human must sign in again) or `refresh_failed` /
    `unreachable` (try again later)."""
    rec = _read_record(service, consumer=consumer, project_id=project_id, unattended=unattended,
                       account_id=account_id)
    if service == 'x':
        from mc import desk_oauth_app_refs as app_refs
        if app_refs.bound('x.client-id') or app_refs.bound('x.client-secret'):
            _client_auth(service, {'client_id': rec.get('client_id') or ''}, {},
                         project_id=project_id, unattended=unattended)
    if rec.get('needs_signin'):
        raise OAuthError('needs_signin', f"{SERVICES[service]['label']} needs you to sign in again")
    if rec.get('expires_at', 0) - time.time() > REFRESH_SKEW_S:
        return rec['access_token']
    with _refresh_lock(vault_name(service, account_id)):
        rec = _read_record(service, consumer=consumer, project_id=project_id, unattended=unattended,
                           account_id=account_id)
        if rec.get('expires_at', 0) - time.time() > REFRESH_SKEW_S:
            return rec['access_token']
        return _refresh(service, rec, project_id=project_id, unattended=unattended,
                        account_id=account_id)['access_token']


def x_token(*, consumer: str, project_id: str | None = None, unattended: bool = False,
            account_id: str | None = None) -> str:
    """The X bearer token the Desk posts and reads with. A sign-in made from
    Connections wins (kept fresh here); a vault entry `x.oauth-token` pasted by a
    human before sign-in existed still works until one is made. `account_id`
    selects that Desk account's own sign-in; None is the legacy singleton. An
    account with its own name never falls back to the singleton's token or to the
    pasted one: that would post as another account. Raises OAuthError (sign-in
    route) or secrets_store.SecretsError (pasted token)."""
    if account_id is not None:
        return access_token('x', consumer=consumer, project_id=project_id, unattended=unattended,
                            account_id=account_id)
    if status('x')['state'] != 'not_connected':
        return access_token('x', consumer=consumer, project_id=project_id, unattended=unattended)
    return secrets_store.get_secret_value(LEGACY_X_TOKEN, consumer=consumer, project_id=project_id,
                                          unattended=unattended)


# -- disconnect -----------------------------------------------------------------

def disconnect(service: str, account_id: str | None = None) -> dict[str, Any]:
    """Revoke both tokens at the provider (best effort) and delete the vault
    entry. `revoked` is True only when the provider answered 2xx for every token
    sent; the local sign-in is removed either way."""
    name = vault_name(service, account_id)
    with _refresh_lock(name):       # an in-flight refresh must finish first, or it re-creates the entry we delete
        revoked: bool | None = None
        try:
            rec = _read_record(service, consumer='desk_oauth:disconnect', account_id=account_id)
        except OAuthError:
            rec = None
        revoked = revoke_record(service, rec)
        try:
            deleted = secrets_store.delete_secret(name)
        except secrets_store.SecretsError as e:
            raise OAuthError('unavailable', _safe(e)) from e
    _log(f'[desk_oauth] {service} disconnected (revoked={revoked})', flush=True)
    return {'service': service, 'deleted': bool(deleted), 'revoked': revoked}


# -- guided key paste: one free read call per service ------------------------------

KEY_SERVICES = {
    'gemini': {'label': 'Gemini', 'vault': 'gemini-api', 'url': 'https://generativelanguage.googleapis.com/v1beta/models?pageSize=1',
               'header': 'x-goog-api-key'},
    'openai': {'label': 'OpenAI', 'vault': 'openai-api', 'url': 'https://api.openai.com/v1/models',
               'header': 'Authorization'},
}


def test_key(service: str, *, project_id: str | None = None) -> dict[str, Any]:
    """The "Test connection" button: ONE free read call (list models) with the
    saved key. Returns `{ok, message}`; never the key."""
    d = KEY_SERVICES.get(service)
    if d is None:
        raise OAuthError('unknown_service', f'unknown service {service!r}', 404)
    try:
        key = secrets_store.get_secret_value(d['vault'], consumer='desk_oauth:test', project_id=project_id)
    except secrets_store.SecretNotFound:
        return {'ok': False, 'message': f"No {d['label']} key is saved yet."}
    except secrets_store.SecretsError as e:
        return {'ok': False, 'message': _safe(e)}
    headers = {d['header']: (f'Bearer {key}' if d['header'] == 'Authorization' else key)}
    try:
        st, body = _call('GET', d['url'], headers=headers)
    except OAuthError as e:
        return {'ok': False, 'message': str(e)}
    if 200 <= st < 300:
        return {'ok': True, 'message': f"{d['label']} accepted the key."}
    if st in (400, 401, 403):
        return {'ok': False, 'message': f"{d['label']} did not accept the key (HTTP {st}). Check it was copied whole, then save it again."}
    return {'ok': False, 'message': f"{d['label']} answered with HTTP {st}. Try again in a minute."}
