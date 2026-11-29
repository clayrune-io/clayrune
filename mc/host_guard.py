"""Host / Origin allowlist for the local server.

The dashboard binds 0.0.0.0 and loopback requests are exempt from the LAN
passcode gate (mc/blueprints/local_auth.py), so which Host and Origin a
request presents has to be checked by the server itself. This guard does that:

  * Host header allowlist. A request whose Host is not one we expect is
    refused before any route runs.
  * Origin check on state-changing methods (POST/PUT/PATCH/DELETE). If the
    request carries an Origin, it must be same-origin, one of our own app
    shells, a loopback origin, or an allowlisted host. A missing Origin is
    allowed (curl, agents, server-to-server calls send none). With no Origin,
    `Sec-Fetch-Site: cross-site` is still refused.

What counts as an allowed Host:
  - localhost, *.localhost, and any IP literal (v4 or v6, any port). An IP
    literal is not a name that can be re-pointed, so it needs no listing; this
    also keeps phone-on-LAN-by-IP, VPN addresses and the Android emulator's
    10.0.2.2 working without enumerating interfaces.
  - this machine's own hostname (+ `.local` for mDNS).
  - the Cloudflare tunnel hostname the remote-access provider is enrolled
    with (read live from the provider, cached for a few seconds).
  - operator additions: env `MC_ALLOWED_HOSTS` and/or config.json
    `allowed_hosts` (comma-separated string or list).

Origins: `MC_ALLOWED_ORIGINS` / config.json `allowed_origins` add full origins
(`https://dash.example.com`) or bare hostnames. Every allowed host is also an
allowed Origin host.

Refusals are 403 JSON that name the setting to change, and are logged
(rate-limited per distinct value, and capped per minute overall, so a flood
cannot fill the log).
"""

import ipaddress
import os
import socket
import threading
import time as _time
from typing import Callable, Optional

from flask import jsonify, request

from mc import state as _state
from mc.core import _log

_STATE_CHANGING = frozenset({'POST', 'PUT', 'PATCH', 'DELETE'})

# Own-shell Origin schemes. Tauri v1/macOS+Linux send tauri://localhost, Tauri
# v2 on Windows/Android sends http(s)://tauri.localhost (covered by the
# *.localhost rule), Capacitor sends capacitor://localhost (iOS) or
# http(s)://localhost (Android), Ionic sends ionic://localhost.
_SHELL_SCHEMES = frozenset({'tauri', 'capacitor', 'ionic'})

_TUNNEL_TTL_S = 30.0          # how long a provider hostname lookup is reused
_TUNNEL_MISS_REFRESH_S = 5.0  # an unknown Host may force a re-lookup this often
_LOG_SUPPRESS_S = 60.0
_LOG_BURST = 20               # distinct refusals logged per window, all values together

_get_remote_provider: Callable[[], object] = lambda: None  # wired by server.py

_lock = threading.Lock()          # guards _log_seen
_lookup_lock = threading.Lock()   # serialises tunnel-hostname lookups
_machine_names: Optional[frozenset] = None
_tunnel_hosts: frozenset = frozenset()
_tunnel_at: float = float('-inf')
_log_seen: dict = {}
_log_window_at: float = float('-inf')
_log_window_n = 0
_log_dropped = 0


def wire(*, get_remote_provider_fn):
    """Late-bind the remote-access provider lookup (lives in remote_routes)."""
    global _get_remote_provider
    _get_remote_provider = get_remote_provider_fn


# ── parsing ──────────────────────────────────────────────────────────────────

def _norm_host(h: str) -> str:
    return h.strip().lower().rstrip('.')


def _split_host(value: str):
    """Host header (or URL netloc) -> (hostname, port|None), or None if it is
    not a plain `host[:port]`. Rejects userinfo/path tricks outright."""
    v = (value or '').strip()
    if not v or len(v) > 255 or any(c in v for c in '@/\\ ?#\t\r\n'):
        return None
    port_s = ''
    if v.startswith('['):
        end = v.find(']')
        if end < 0:
            return None
        host, rest = v[1:end], v[end + 1:]
        if rest:
            if not rest.startswith(':'):
                return None
            port_s = rest[1:]
    else:
        if v.count(':') > 1:
            return None
        host, _, port_s = v.partition(':')
    host = _norm_host(host)
    if not host:
        return None
    port = None
    if port_s:
        # isascii(): str.isdigit() is True for '²' and Arabic-Indic digits,
        # and int('²') raises - a 500 plus a traceback per request.
        if not (port_s.isascii() and port_s.isdigit()) or int(port_s) > 65535:
            return None
        port = int(port_s)
    return host, port


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _is_loopbackish(host: str) -> bool:
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _split_list(raw) -> list:
    if not raw:
        return []
    if isinstance(raw, (list, tuple, set)):
        items = [str(x) for x in raw]
    else:
        items = str(raw).split(',')
    return [i.strip() for i in items if i and i.strip()]


def _operator_list(env_name: str, config_key: str) -> list:
    out = _split_list(os.environ.get(env_name, ''))
    try:
        out += _split_list((_state.CONFIG or {}).get(config_key))
    except Exception:
        pass
    return out


def _operator_hosts() -> set:
    hosts = set()
    for item in _operator_list('MC_ALLOWED_HOSTS', 'allowed_hosts'):
        # tolerate a pasted URL or host:port - the allowlist is by hostname
        item = item.split('://', 1)[-1].split('/', 1)[0]
        parsed = _split_host(item)
        if parsed:
            hosts.add(parsed[0])
    return hosts


# ── dynamic sources ──────────────────────────────────────────────────────────

def _compute_machine_names() -> frozenset:
    names = set()
    for fn in (socket.gethostname, socket.getfqdn):
        try:
            n = _norm_host(fn())
        except Exception:
            n = ''
        if n and not _is_ip(n):
            names.add(n)
            names.add(n.split('.')[0] + '.local')
    return frozenset(names)


def _lookup_tunnel_hosts() -> frozenset:
    try:
        p = _get_remote_provider()
        if p is None:
            return frozenset()
        st = p.status()
        h = getattr(st, 'hostname', None)
    except Exception:
        return None  # keep whatever we had
    # The provider reports a read failure as hostname=None plus this code. That
    # is "can't tell right now", not "not enrolled": keep the last good answer
    # so a keyring hiccup does not 403 the owner's own remote session.
    if not h and 'keystore_unavailable' in str(getattr(st, 'error_code', None) or ''):
        return None
    if not h:
        return frozenset()
    parsed = _split_host(str(h).split('://', 1)[-1].split('/', 1)[0])
    return frozenset({parsed[0]}) if parsed else frozenset()


def _refresh_tunnel(max_age: float) -> frozenset:
    global _tunnel_hosts, _tunnel_at
    with _lookup_lock:
        if _time.monotonic() - _tunnel_at < max_age:
            return _tunnel_hosts
        found = _lookup_tunnel_hosts()
        _tunnel_at = _time.monotonic()
        if found is not None:
            _tunnel_hosts = found
        return _tunnel_hosts


def _named_hosts_allowed(host: str) -> bool:
    global _machine_names
    if host in _operator_hosts():
        return True
    if _machine_names is None:
        _machine_names = _compute_machine_names()
    if host in _machine_names:
        return True
    if host in _refresh_tunnel(_TUNNEL_TTL_S):
        return True
    # Unknown name: the tunnel may have been enrolled since the last lookup.
    return host in _refresh_tunnel(_TUNNEL_MISS_REFRESH_S)


def host_allowed(host: str) -> bool:
    """`host` is a bare, lowercased hostname (no port, no brackets)."""
    if not host:
        return False
    if _is_loopbackish(host) or _is_ip(host):
        return True
    return _named_hosts_allowed(host)


def _origin_allowed(origin: str, req_host: Optional[tuple]) -> bool:
    o = (origin or '').strip()
    if not o or '://' not in o:  # includes the literal "null" origin
        return False
    scheme, _, rest = o.partition('://')
    scheme = scheme.lower()
    parsed = _split_host(rest.rstrip('/'))
    if not parsed:
        return False
    if scheme in _SHELL_SCHEMES:
        return parsed[0] == 'localhost'
    if scheme not in ('http', 'https'):
        return False
    host, port = parsed
    if _is_loopbackish(host):
        return True
    # Same-origin: the browser sent Origin from the very page it loaded off the
    # Host we already accepted. Compared with the port, so a different service
    # on the same IP is still cross-origin.
    if req_host and req_host[0] == host:
        default = 443 if scheme == 'https' else 80
        if (port or default) == (req_host[1] or default):
            return True
    if not _is_ip(host) and _named_hosts_allowed(host):
        return True
    norm = f"{scheme}://{host}" + (f":{port}" if port is not None else '')
    for item in _operator_list('MC_ALLOWED_ORIGINS', 'allowed_origins'):
        item = item.strip().rstrip('/').lower()
        if '://' in item:
            if item == norm:
                return True
        else:
            ip = _split_host(item)
            if ip and ip[0] == host and (ip[1] is None or ip[1] == port):
                return True
    return False


# ── the guard ────────────────────────────────────────────────────────────────

def _refuse(kind: str, value: str, message: str):
    short = (value or '')[:120]
    key = (kind, short)
    global _log_window_at, _log_window_n, _log_dropped
    now = _time.monotonic()
    dropped_note = 0
    with _lock:
        last = _log_seen.get(key)
        quiet = last is not None and now - last < _LOG_SUPPRESS_S
        if not quiet:
            # Per-value suppression alone does not bound the log: a caller that
            # varies the Host on every request (r1.x.test, r2.x.test, ...) never
            # repeats a key. Cap the total lines per window as well.
            if now - _log_window_at >= _LOG_SUPPRESS_S:
                dropped_note, _log_dropped = _log_dropped, 0
                _log_window_at, _log_window_n = now, 0
            if _log_window_n >= _LOG_BURST:
                _log_dropped += 1
                quiet = True
            else:
                _log_window_n += 1
                if len(_log_seen) > 256:
                    _log_seen.clear()
                _log_seen[key] = now
    if dropped_note:
        _log(f"[host-guard] {dropped_note} further refusals not logged last window", flush=True)
    if not quiet:
        # !r on the path: request.path is percent-decoded, so %0a in the URL
        # would otherwise forge extra log lines.
        _log(f"[host-guard] refused {request.method} {request.path!r} - {kind} {short!r} "
             f"from {request.remote_addr}", flush=True)
    return jsonify({'error': kind, 'message': message}), 403


def check_request():
    """before_request body. Returns None to let the request through, or a
    403 response. Registered on `app` by server.py ahead of the passcode gate."""
    raw_host = request.headers.get('Host', '')
    req_host = None
    if raw_host:  # a missing Host (HTTP/1.0 client) is not a browser; let it be
        req_host = _split_host(raw_host)
        if req_host is None or not host_allowed(req_host[0]):
            return _refuse(
                'host_not_allowed', raw_host,
                f"Refused: this server does not answer to the Host '{raw_host[:100]}'. "
                "If this is a legitimate address for your Clayrune (a reverse proxy or "
                "custom DNS name), add its hostname to the MC_ALLOWED_HOSTS environment "
                "variable (comma-separated) or to \"allowed_hosts\" in config.json, "
                "then restart.")

    if request.method not in _STATE_CHANGING:
        return None

    # An empty Origin value is no origin: a browser sends a real one or the literal
    # 'null', never an empty string, so it can only come from a non-browser client
    # (which this guard does not try to stop). It falls through to Sec-Fetch-Site.
    origin = (request.headers.get('Origin') or '').strip()
    if origin:
        if not _origin_allowed(origin, req_host):
            return _refuse(
                'origin_not_allowed', origin,
                f"Refused: cross-origin {request.method} from Origin '{origin[:100]}'. "
                "If this origin is legitimate, add it to the MC_ALLOWED_ORIGINS "
                "environment variable (comma-separated) or to \"allowed_origins\" in "
                "config.json, then restart.")
        return None

    if (request.headers.get('Sec-Fetch-Site') or '').lower() == 'cross-site':
        return _refuse(
            'cross_site_request', 'Sec-Fetch-Site: cross-site',
            "Refused: cross-site browser request without an Origin. Requests from "
            "other websites cannot change state here. If a trusted page needs this, "
            "add its origin to MC_ALLOWED_ORIGINS and make it send an Origin header.")
    return None


def _reset_for_tests():
    global _machine_names, _tunnel_hosts, _tunnel_at
    global _log_window_at, _log_window_n, _log_dropped
    with _lookup_lock:
        _machine_names = None
        _tunnel_hosts = frozenset()
        _tunnel_at = float('-inf')
    with _lock:
        _log_seen.clear()
        _log_window_at = float('-inf')
        _log_window_n = 0
        _log_dropped = 0
