"""Human-approved browser domains for filtered reads and interactive controls.

The profile list and unattended Operate switch live in
`~/.clayrune/browser_agent_read.json`. `operate_domains` mirrors the active
`domains` for compatibility. Startup merges legacy approvals and restores the
switch only when the record matches the dashboard verifier. Live control leases
remain in memory. Missing or malformed policy defaults to off.
"""
from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from mc.atomic_json import read_text_with_retry, write_json_atomic
from mc import browser_operate
from mc.core import _log
from mc.secrets_store import clayrune_home

MAX_DOMAINS = 20
_LABEL_RE = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')
_PROFILE_RE = re.compile(r'^[a-z0-9][a-z0-9._-]{0,63}$')   # browser_routes._PROFILE_NAME_RE


def policy_path() -> Path:
    return clayrune_home() / 'browser_agent_read.json'


def _load(*, for_write: bool = False) -> dict[str, Any]:
    try:
        raw = json.loads(read_text_with_retry(policy_path()))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        if for_write and isinstance(e, OSError):
            raise
        _log(f"[browser-agent-read] policy file unreadable, treating every profile as off: {e}",
             flush=True)
        return {}
    return raw if isinstance(raw, dict) and isinstance(raw.get('profiles'), dict) else {}


def normalize_domain(value: Any) -> str | None:
    """A bare hostname (`linkedin.com`), lowercased, or None when it is not one.

    A leading `*.` / `.` is accepted and dropped (a listed domain already covers its
    subdomains). Anything with a scheme, path, port, userinfo or whitespace, an IP literal,
    a single label (`localhost`, `com`) or a non-ASCII name is refused rather than
    "fixed", so what is stored is exactly what `url_allowed` compares against.
    """
    if not isinstance(value, str):
        return None
    d = value.strip().lower()
    if d.startswith('*.'):
        d = d[2:]
    d = d.lstrip('.').rstrip('.')
    if not d or len(d) > 253 or not d.isascii():
        return None
    labels = d.split('.')
    if len(labels) < 2 or not all(_LABEL_RE.match(x) for x in labels):
        return None
    try:
        ipaddress.ip_address(d)
        return None
    except ValueError:
        pass
    if labels[-1].isdigit():          # 1.2.3.4-shaped, or a numeric TLD that is not a name
        return None
    return d


def _profile_policy(rec: Any, *, legacy: bool) -> dict[str, Any]:
    if not isinstance(rec, dict):
        return {'enabled': False, 'domains': []}
    reads = _stored_domains(rec.get('domains'))
    operate = _stored_domains(rec.get('operate_domains')) if legacy else []
    enabled = rec.get('enabled') is True
    # A disabled read list may contain old entries. An active operate grant
    # does not revive those entries when migrating to the shared list.
    domains = list(dict.fromkeys((reads if enabled or not operate else []) + operate))
    return {'enabled': bool(domains) and (enabled or bool(operate)),
            'domains': domains[:MAX_DOMAINS]}


def _stored_domains(raw: Any) -> list[str]:
    return [d for entry in raw if (d := normalize_domain(entry))] if isinstance(raw, list) else []


def _profiles(document: dict[str, Any]) -> dict[str, Any]:
    return document.get('profiles', {})


def _current_document(*, for_write: bool = False) -> dict[str, Any]:
    from mc import browser_operate_auth
    document = _load(for_write=for_write)
    if document.get('version') == 2:
        verifier = browser_operate_auth.policy_verifier()
        if verifier is None or document.get('verifier') != verifier or not browser_operate_auth.runtime_valid():
            return {}
    return document


def get_policy(profile: str) -> dict[str, Any]:
    """`{enabled, domains}` for a profile; the default-off record when none is stored."""
    document = _current_document()
    return _profile_policy(_profiles(document).get((profile or '').strip().lower()),
                           legacy=document.get('version') != 2)


def all_policies() -> dict[str, dict[str, Any]]:
    document = _current_document()
    return {name: _with_operate(_profile_policy(rec, legacy=document.get('version') != 2))
            for name, rec in _profiles(document).items()}


def get_operate_domains(profile: str) -> list[str]:
    return _with_operate(get_policy(profile))['operate_domains']


def _with_operate(rec: dict[str, Any]) -> dict[str, Any]:
    return {**rec, 'operate_domains': rec['domains'] if rec['enabled'] else []}


def validate_policy(profile: Any, enabled: Any, domains: Any) -> tuple[str, bool, list[str]]:
    """`(name, enabled, domains)` normalised, or ValueError. Split from `set_policy` so a
    route can reject a bad shape before it spends a passcode guess."""
    name = (profile or '').strip().lower() if isinstance(profile, str) else ''
    if not _PROFILE_RE.match(name):
        raise ValueError(f"invalid profile name '{profile}'")
    if not isinstance(enabled, bool):
        raise ValueError('enabled must be true or false')
    clean = validate_domains(domains)
    if enabled and not clean:
        raise ValueError('turn on agent reads only with at least one allowed domain')
    return name, enabled, clean


def validate_domains(domains: Any) -> list[str]:
    if not isinstance(domains, list) or len(domains) > MAX_DOMAINS:
        raise ValueError(f'domains must be a list of at most {MAX_DOMAINS} hostnames')
    clean: list[str] = []
    for raw in domains:
        d = normalize_domain(raw)
        if d is None:
            if isinstance(raw, str):
                entry = raw.strip().removeprefix('*.').strip('.')
                address = entry[1:-1] if entry.startswith('[') and entry.endswith(']') else entry
                is_local = (entry.isascii() and _LABEL_RE.fullmatch(entry.lower()) is not None
                            or re.fullmatch(r'(?:[0-9]+\.){3}[0-9]+', address) is not None)
                if ':' in address:
                    try:
                        ipaddress.ip_address(address)
                        is_local = True
                    except ValueError:
                        pass
                if is_local:
                    raise ValueError(f'{raw.strip()} is an IP address or local name. Agents can only be given '
                                     'web domains such as linkedin.com; local addresses are not allowed.')
            raise ValueError(f'not a hostname: {raw!r} (give a bare domain such as linkedin.com)')
        if d not in clean:
            clean.append(d)
    return clean


def _update(document: dict[str, Any], name: str, rec: dict[str, Any]) -> None:
    document.setdefault('profiles', {})[name] = _with_operate(rec)
    _save_current(document)
    browser_operate.set_domains(name, rec['domains'] if rec['enabled'] else [])


def set_operate_domains(profile: str, domains: list[str]) -> None:
    """Compatibility spelling for replacing or clearing the shared list."""
    set_policy(profile, bool(domains), domains)


def set_policy(profile: Any, enabled: Any, domains: Any) -> dict[str, Any]:
    """Store a profile's policy. The caller (a passcode-gated human route) has already
    checked who is asking; this validates the shape and raises ValueError on a bad one."""
    name, enabled, clean = validate_policy(profile, enabled, domains)
    rec = {'enabled': enabled, 'domains': clean}
    with browser_operate.lock:
        _update(_current_document(for_write=True), name, rec)
    return rec


def allow_domain(profile: Any, domain: Any) -> dict[str, Any]:
    """Add ONE domain to a profile's list ("Always allow" on a request card); ValueError on a
    bad name, or when the list is full. Same caller rule as `set_policy`: only the
    passcode-gated human route. A profile that is off is switched on with just this domain:
    entries left from before it was switched off are not revived by an unrelated approval."""
    name = (profile or '').strip().lower() if isinstance(profile, str) else ''
    if not _PROFILE_RE.match(name):
        raise ValueError(f"invalid profile name '{profile}'")
    d = normalize_domain(domain)
    if d is None:
        raise ValueError(f'not a hostname: {domain!r}')
    with browser_operate.lock:
        document = _current_document(for_write=True)
        cur = _profile_policy(_profiles(document).get(name), legacy=document.get('version') != 2)
        domains = list(cur['domains']) if cur['enabled'] else []
        if d not in domains:
            if len(domains) >= MAX_DOMAINS:
                raise ValueError(f'domains must be a list of at most {MAX_DOMAINS} hostnames')
            domains.append(d)
        rec = {'enabled': True, 'domains': domains}
        _update(document, name, rec)
        return rec


def clear_policy(profile: str) -> None:
    """Forget a profile's policy. Called when the profile itself is forgotten, so a new
    login saved under the same name does not inherit the old one's permission."""
    name = (profile or '').strip().lower()
    with browser_operate.lock:
        browser_operate.set_domains(name, [])
        document = _load(for_write=True)
        if _profiles(document).pop(name, None) is not None:
            _save(document)


def _save(document: dict[str, Any]) -> None:
    path = policy_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, document, indent=1)


def _save_current(document: dict[str, Any]) -> None:
    from mc import browser_operate_auth
    document['version'] = 2
    document['verifier'] = browser_operate_auth.policy_verifier()
    document.setdefault('profiles', {})
    _save(document)


def restore_approvals() -> None:
    """Load the disk policy once the dashboard verifier has been pinned at startup."""
    from mc import browser_operate_auth
    with browser_operate.lock:
        browser_operate.revoke_all()
        saved = _load()
        if not saved:
            return
        document = _current_document() if browser_operate_auth.configured() else {}
        legacy = document.get('version') != 2
        profiles = {name: _with_operate(_profile_policy(rec, legacy=legacy))
                    for name, rec in _profiles(document).items() if _PROFILE_RE.fullmatch(name)}
        try:
            if not document:
                clear_approvals()
                return
            if legacy:
                document = {'profiles': profiles}
                _save_current(document)
        except OSError as e:
            _log(f'[browser] could not save startup agent access policy: {e}', flush=True)
            return
        for name, rec in profiles.items():
            if rec['operate_domains']:
                browser_operate.set_domains(name, rec['operate_domains'])
        browser_operate.set_enabled(document.get(browser_operate.CONFIG_KEY) is True)


def clear_approvals() -> None:
    """Erase both domain views and the switch after invalidating live grants."""
    if policy_path().is_file():
        _save_current({'profiles': {}, browser_operate.CONFIG_KEY: False})


def set_unattended_enabled(enabled: bool) -> None:
    with browser_operate.lock:
        if not enabled:
            browser_operate.set_enabled(False)
        document = _current_document(for_write=True)
        document[browser_operate.CONFIG_KEY] = enabled
        _save_current(document)
        if enabled:
            browser_operate.set_enabled(True)


def url_host(url: Any) -> str | None:
    """The host Chromium would connect to for `url`, or None when `url` is anything
    other than a plain https address.

    Refused outright rather than parsed around: userinfo (`https://linkedin.com@evil.com`),
    backslashes (`https://evil.com\\@linkedin.com`, where Python and Chromium disagree
    about the host), whitespace and control characters, non-ASCII hosts, IP literals.
    """
    if not isinstance(url, str) or not url or len(url) > 2048:
        return None
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f or c == '\\' for c in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port          # a malformed port raises here
    except ValueError:
        return None
    if parts.scheme != 'https' or parts.username is not None or parts.password is not None:
        return None
    if '@' in parts.netloc or not host:
        return None
    host = host.lower().rstrip('.')
    if not host.isascii() or normalize_domain(host) is None:
        return None
    return host


def url_allowed(url: Any, domains: list[str]) -> bool:
    """True when `url`'s host is exactly a listed domain or a subdomain of one."""
    host = url_host(url)
    if host is None:
        return False
    return any(host == d or host.endswith('.' + d) for d in domains)
