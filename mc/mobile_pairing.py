"""Pairing links passed from the host dashboard to the Android setup screen."""

from urllib.parse import urlencode, urlsplit


def _pair_uri(version: str, tunnel_url: str, **fields: str) -> str:
    return 'clayrune://pair?' + urlencode({'v': version, 'u': tunnel_url, **fields})


def legacy_pair_uri(tunnel_url: str, client_id: str, client_secret: str) -> str:
    return _pair_uri('1', tunnel_url, i=client_id, s=client_secret)


def auto_pair_link(body: dict) -> tuple[str, str, str] | None:
    """Return the tunnel URL, legacy client ID (if any), and one-time link."""
    hostname = body.get('hostname')
    if not isinstance(hostname, str) or not hostname:
        return None
    tunnel_url = hostname if hostname.startswith(('http://', 'https://')) else 'https://' + hostname
    if 'pair_token' in body or 'refresh_url' in body:
        token, refresh_url = body.get('pair_token'), body.get('refresh_url')
        if not isinstance(token, str) or not token or not isinstance(refresh_url, str):
            return None
        try:
            refresh = urlsplit(refresh_url)
            tunnel = urlsplit(tunnel_url)
            user, sep, zone = (tunnel.hostname or '').partition('.')
            if (not sep or user == 'api' or not zone
                    or tunnel.path not in ('', '/')
                    or refresh.hostname != f'api.{zone}'
                    or refresh.path != '/v1/session/refresh'
                    or any(url.scheme != 'https' or url.username is not None
                           or url.port not in (None, 443) or url.query or url.fragment
                           for url in (tunnel, refresh))):
                return None
        except ValueError:
            return None
        return tunnel_url, '', _pair_uri('2', tunnel_url, t=token, r=refresh_url)

    client_id, client_secret = body.get('client_id'), body.get('client_secret')
    if isinstance(client_id, str) and client_id and isinstance(client_secret, str) and client_secret:
        return tunnel_url, client_id, legacy_pair_uri(tunnel_url, client_id, client_secret)
    return None
