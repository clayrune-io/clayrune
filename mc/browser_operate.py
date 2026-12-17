"""Live grant identities for unattended browser operation.

Startup restores the approved domains and switch from browser_agent_read.
Grant identities and their control leases last only for this server process.
"""
from __future__ import annotations

from dataclasses import dataclass
from threading import RLock

CONFIG_KEY = 'browser_unattended_operate_enabled'
lock = RLock()
_enabled = False
_epoch = 0
_grants: dict[str, Grant] = {}


@dataclass(frozen=True, eq=False)
class Grant:
    profile: str
    domains: tuple[str, ...]
    epoch: int

    def current(self) -> bool:
        with lock:
            return enabled() and self.epoch == _epoch and _grants.get(self.profile) is self


def enabled() -> bool:
    with lock:
        _check_verifier()
        return _enabled


def _check_verifier() -> None:
    from mc import browser_operate_auth
    if (_enabled or _grants) and not browser_operate_auth.runtime_valid():
        browser_operate_auth.revoke_approvals()


def revoke_all() -> None:
    global _enabled, _epoch
    with lock:
        _enabled = False
        _epoch += 1
        _grants.clear()


def set_enabled(value: bool) -> None:
    global _enabled, _epoch
    with lock:
        if not value:
            _check_verifier()
        if _enabled == value:
            return
        _enabled = value
        _epoch += 1
        for profile, old in tuple(_grants.items()):
            _grants[profile] = Grant(profile, old.domains, _epoch)


def set_domains(profile: str, domains: list[str]) -> None:
    with lock:
        if domains:
            _grants[profile] = Grant(profile, tuple(domains), _epoch)
        else:
            _check_verifier()
            _grants.pop(profile, None)


def grant(profile: str) -> Grant | None:
    with lock:
        _check_verifier()
        return _grants.get(profile)


def profiles() -> set[str]:
    with lock:
        _check_verifier()
        return set(_grants)
