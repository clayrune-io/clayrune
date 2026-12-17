"""Pin the dashboard verifier used for Operate approvals in the server process."""
from __future__ import annotations

import hmac
from hashlib import sha256
from typing import Any

from flask import jsonify

from mc import browser_operate

_verifier: tuple[bytes, str] | None = None
_cookie_secret: str = ''


def _read(record: Any) -> tuple[bytes, str] | None:
    if not isinstance(record, dict):
        return None
    try:
        salt = bytes.fromhex(record.get('pw_salt', ''))
        digest = record.get('pw_hash', '')
        return (salt, digest) if salt and isinstance(digest, str) and digest.isascii() and digest else None
    except (TypeError, ValueError):
        return None


def remember(record: Any, *, startup: bool = False) -> None:
    from mc import browser_agent_read

    global _verifier, _cookie_secret
    with browser_operate.lock:
        pin = _read(record)
        secret = record.get('cookie_secret') if pin and isinstance(record, dict) else None
        changed = _verifier != pin
        _verifier = pin
        _cookie_secret = secret if isinstance(secret, str) else ''
        if startup:
            browser_agent_read.restore_approvals()
        elif changed:
            revoke_approvals()


def policy_verifier() -> str | None:
    """Bind persistent browser approval to the verifier that authorized it."""
    pin = _verifier
    return sha256(f'{pin[0].hex()}:{pin[1]}'.encode()).hexdigest() if pin else None


def revoke_approvals() -> None:
    from mc import browser_agent_read
    with browser_operate.lock:
        browser_operate.revoke_all()
        browser_agent_read.clear_approvals()


def configured() -> bool:
    return _verifier is not None


def runtime_valid() -> bool:
    from mc.blueprints.local_auth import _load_local_auth
    # A server without a pin cannot create authority through the approval routes.
    return _verifier is None or _read(_load_local_auth()) == _verifier


def snapshot() -> tuple[bytes, str] | None:
    return _verifier


def proof_current(proof: tuple[bytes, str] | None) -> bool:
    with browser_operate.lock:
        if not runtime_valid():
            revoke_approvals()
            return False
        return proof is not None and proof is _verifier


def reduction_only(data: Any) -> bool:
    return (isinstance(data, dict) and data.get(browser_operate.CONFIG_KEY) is False
            and set(data) <= {browser_operate.CONFIG_KEY, 'passcode'})


def admits_lan_reduction(endpoint: str | None, data: Any, cookie: str) -> bool:
    from mc.blueprints.local_auth import _local_auth_verify_cookie
    reducing = ((endpoint == 'settings_routes.update_config' and reduction_only(data))
                or (endpoint == 'browser_agent_read_routes.agent_operate_set'
                    and isinstance(data, dict) and data.get('domains') == []
                    and set(data) <= {'domains', 'passcode'}))
    if not reducing:
        return False
    with browser_operate.lock:
        if runtime_valid():
            return False
        revoke_approvals()
        # Reuse an already authenticated LAN session only for revocation.
        return bool(_cookie_secret and _local_auth_verify_cookie(cookie, secret=_cookie_secret))


def verifies(passcode: str) -> bool:
    from mc.blueprints.local_auth import _local_auth_hash
    verifier = _verifier
    return verifier is not None and hmac.compare_digest(_local_auth_hash(passcode, verifier[0]), verifier[1])


def require(data: dict[str, Any]):
    from mc.blueprints.local_auth import _local_auth_try_passcode
    if not configured():
        return jsonify({'error': 'passcode_required', 'message': 'Set a dashboard passcode before approving Operate.'}), 403
    raw = data.get('passcode')
    verifier = _verifier
    ok = _local_auth_try_passcode(raw.strip() if isinstance(raw, str) else '',
                                  verify=lambda value: (proof_current(verifier) and verifies(value)
                                                        and verifier is _verifier))
    if ok is None:
        return jsonify({'error': 'too_many_attempts'}), 429
    if not ok:
        return jsonify({'error': 'bad_passcode'}), 403
    return None
