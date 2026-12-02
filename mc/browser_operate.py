"""Human-approved authority for unattended browser operation in this server."""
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
            return _enabled and self.epoch == _epoch and _grants.get(self.profile) is self


def enabled() -> bool:
    with lock:
        return _enabled


def set_enabled(value: bool) -> None:
    global _enabled, _epoch
    with lock:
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
            _grants.pop(profile, None)


def grant(profile: str) -> Grant | None:
    with lock:
        return _grants.get(profile)


def profiles() -> set[str]:
    with lock:
        return set(_grants)
