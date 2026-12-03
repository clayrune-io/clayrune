"""In-memory authority for a manual chat to operate on IP literals."""
from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, ip_address
from pathlib import Path
from socket import AF_INET, AF_INET6
from time import monotonic, time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from mc import browser_operate, caller_attribution, state
from mc.core import _log

TTL_SECONDS = 4 * 60 * 60
MAX_HOSTS = 32
GUIDANCE = 'Ask the human to allow this chat in the browser pane (Allow a chat)'

IPAddress = IPv4Address | IPv6Address
_grants: dict[tuple[str, str], SessionGrant] = {}


def literal(value: Any) -> IPAddress | None:
    if not isinstance(value, str) or len(value) > 64 or '%' in value:
        return None
    if value.startswith('[') and value.endswith(']'):
        return _ipv6_literal(value[1:-1])
    try:
        return ip_address(value)
    except ValueError:
        return None


def _ipv6_literal(value: str) -> IPv6Address | None:
    try:
        return IPv6Address(value)
    except ValueError:
        return None


def url_host(address: IPAddress) -> str:
    return f'[{address}]' if isinstance(address, IPv6Address) else str(address)


def url_ip(url: Any) -> IPAddress | None:
    if not isinstance(url, str) or not 0 < len(url) <= 2048:
        return None
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f or c == '\\' for c in url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ('http', 'https') or '%' in parts.netloc:
        return None
    host = parts.netloc if port is None else parts.netloc.rsplit(':', 1)[0]
    if ':' in host and not host.startswith('['):
        return None
    return literal(host)


def _interface_ip(address: IPAddress) -> IPAddress:
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _local_addresses() -> set[IPAddress] | None:
    psutil = caller_attribution._load_psutil()
    if psutil is None:
        _log('[browser] session grant interface lookup requires psutil', flush=True)
        return None
    try:
        return {_interface_ip(address)
                for entries in psutil.net_if_addrs().values()
                for entry in entries
                if entry.family in (AF_INET, AF_INET6)
                and (address := literal(entry.address.split('%', 1)[0])) is not None}
    except (OSError, psutil.Error) as exc:
        _log(f'[browser] session grant interface lookup failed: {exc}', flush=True)
        return None


def _allowed_address(address: IPAddress, local: set[IPAddress] | None) -> bool:
    ip = _interface_ip(address)
    return (local is not None and ip not in local
            and not (ip.is_loopback or ip.is_unspecified or ip.is_link_local))


def validate_hosts(values: Any) -> tuple[IPAddress, ...]:
    from mc.blueprints.browser_routes import _is_clayrune_own_origin

    if not isinstance(values, list) or not 1 <= len(values) <= MAX_HOSTS:
        raise ValueError(f'Enter 1 to {MAX_HOSTS} IPv4 or IPv6 addresses.')
    local = _local_addresses()
    if local is None:
        raise ValueError("Could not verify this machine's addresses.")
    hosts = []
    for value in values:
        address = literal(value.strip() if isinstance(value, str) else value)
        if address is None:
            raise ValueError('Enter bare IPv4 or IPv6 addresses.')
        if not _allowed_address(address, local) or any(
            _is_clayrune_own_origin(f'{scheme}://{url_host(address)}')
            for scheme in ('http', 'https')
        ):
            raise ValueError(f'{address} is a protected address.')
        if address not in hosts:
            hosts.append(address)
    return tuple(hosts)


def _manual(session: dict[str, Any]) -> bool:
    return session.get('trigger_type') == 'manual'


def eligible(session_id: str) -> bool:
    return _manual(state.agent_sessions.get(session_id, {}))


def _chat_name(session: dict[str, Any]) -> str:
    return (session.get('agent_name') or (session.get('character') or {}).get('agent_name')
            or session.get('character_name') or 'Chat')


def chat_metadata() -> list[dict[str, str | bool]]:
    chats = [(sid, session) for sid, session in state.agent_sessions.copy().items()
             if _manual(session)]
    chats.sort(key=lambda item: (item[1].get('last_output_time') or 0,
                                 item[1].get('started_at') or ''), reverse=True)
    return [
        {'agent_session_id': sid, 'project_id': session.get('project_id') or '',
         'name': _chat_name(session), 'incognito': bool(session.get('incognito'))}
        for sid, session in chats
    ]


def _profile_generation(profile: str, *, create: bool = False) -> tuple[int, int, bytes] | None:
    from mc.blueprints.browser_routes import _profile_dir

    path = _profile_dir(profile)
    if not path:
        return None
    directory = Path(path)
    marker = directory / '.clayrune-chat-grant-generation'
    try:
        before = directory.stat()
        if create:
            try:
                with marker.open('xb') as handle:
                    handle.write(uuid4().bytes)
            except FileExistsError:
                pass  # Reuse the generation shared by grants to this profile.
        with marker.open('rb') as handle:
            generation = handle.read(17)
        after = directory.stat()
        if len(generation) == 16 and (before.st_dev, before.st_ino) == (after.st_dev, after.st_ino):
            return after.st_dev, after.st_ino, generation
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        _log(f'[browser] session grant could not verify profile {profile}: {exc}', flush=True)
    return None


@dataclass(frozen=True, eq=False)
class SessionGrant:
    agent_session_id: str
    profile: str
    hosts: tuple[IPAddress, ...]
    expires_at: float
    _deadline: float = field(repr=False)
    _session: dict[str, Any] = field(repr=False)
    _generation: tuple[int, int, bytes] = field(repr=False)

    def _live(self) -> bool:
        session = state.agent_sessions.get(self.agent_session_id)
        return (monotonic() < self._deadline and session is self._session
                and _manual(self._session) and _profile_generation(self.profile) == self._generation)

    def current(self) -> bool:
        with browser_operate.lock:
            return (self._live()
                    and _grants.get((self.agent_session_id, self.profile)) is self)

    def allows(self, url: str) -> bool:
        from mc.blueprints.browser_routes import _is_clayrune_own_origin

        address = url_ip(url)
        return (address is not None and address in self.hosts and self.current()
                and not _is_clayrune_own_origin(url)
                and _allowed_address(address, _local_addresses()))

    def metadata(self) -> dict[str, Any]:
        return {'agent_session_id': self.agent_session_id, 'profile': self.profile,
                'hosts': [str(host) for host in self.hosts], 'expires_at': self.expires_at}


def _prune() -> None:
    for key, value in tuple(_grants.items()):
        if not value._live():
            del _grants[key]


def issue(session_id: str, profile: str, values: Any) -> SessionGrant:
    with browser_operate.lock:
        _prune()
        session = state.agent_sessions.get(session_id, {})
        if not _manual(session):
            raise ValueError('Choose a manual chat.')
        hosts = validate_hosts(values)
        generation = _profile_generation(profile, create=True)
        if generation is None:
            raise ValueError('Could not verify the saved browser profile.')
        grant = SessionGrant(session_id, profile, hosts, time() + TTL_SECONDS,
                             monotonic() + TTL_SECONDS, session, generation)
        _grants[(session_id, profile)] = grant
        return grant


def find(session_id: str, profile: str) -> SessionGrant | None:
    with browser_operate.lock:
        _prune()
        grant = _grants.get((session_id, profile))
        return grant if grant and grant.current() else None


def list_live(profile: str) -> list[dict[str, Any]]:
    with browser_operate.lock:
        _prune()
        return [grant.metadata() for grant in _grants.values() if grant.profile == profile]


def revoke(session_id: str, profile: str | None = None) -> bool:
    with browser_operate.lock:
        keys = [key for key in _grants if key[0] == session_id and (profile is None or key[1] == profile)]
        for key in keys:
            del _grants[key]
        return bool(keys)


def revoke_profile(profile: str) -> None:
    profile = profile.strip().lower()
    with browser_operate.lock:
        for key in tuple(_grants):
            if key[1] == profile:
                del _grants[key]
