"""Pin the dashboard verifier used for Operate approvals in the server process."""
from __future__ import annotations

import hmac
from typing import Any

from flask import jsonify

_verifier: tuple[bytes, str] | None = None


def _read(record: Any) -> tuple[bytes, str] | None:
    if not isinstance(record, dict):
        return None
    try:
        salt = bytes.fromhex(record.get('pw_salt', ''))
        digest = record.get('pw_hash', '')
        return (salt, digest) if salt and isinstance(digest, str) and digest.isascii() and digest else None
    except (TypeError, ValueError):
        return None


def remember(record: Any) -> None:
    global _verifier
    _verifier = _read(record)


def configured() -> bool:
    return _verifier is not None


def verifies(passcode: str) -> bool:
    from mc.blueprints.local_auth import _local_auth_hash
    verifier = _verifier
    return verifier is not None and hmac.compare_digest(_local_auth_hash(passcode, verifier[0]), verifier[1])


def require(data: dict[str, Any]):
    from mc.blueprints.local_auth import _load_local_auth, _local_auth_try_passcode
    if not configured():
        return jsonify({'error': 'passcode_required', 'message': 'Set a dashboard passcode before approving Operate.'}), 403
    raw = data.get('passcode')
    verifier = _verifier
    ok = _local_auth_try_passcode(raw.strip() if isinstance(raw, str) else '',
                                  verify=lambda value: (verifies(value) and verifier is _verifier
                                                        and _read(_load_local_auth()) == verifier))
    if ok is None:
        return jsonify({'error': 'too_many_attempts'}), 429
    if not ok:
        return jsonify({'error': 'bad_passcode'}), 403
    return None
