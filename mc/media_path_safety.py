"""Classify Windows network and device paths without querying the filesystem."""

import os
import re


_SECRET_EXTS = {'.key', '.pem', '.p12', '.pfx', '.pkcs12', '.keystore', '.jks', '.ppk'}
_SECRET_NAMES = {'id_rsa', 'id_dsa', 'id_ecdsa', 'id_ed25519', '.netrc', '.htpasswd'}


def is_secret_file(real_path: str) -> bool:
    """Shared denylist for file links and imported media, applied after realpath."""
    name = os.path.basename(real_path).lower()
    return (name == '.env' or name.startswith('.env.')
            or os.path.splitext(name)[1] in _SECRET_EXTS or name in _SECRET_NAMES
            or 'credential' in name or 'secret' in name)


def has_network_or_device_prefix(path: str) -> bool:
    normalized = path.replace('\\', '/')
    if not normalized.startswith('//'):
        return False
    # Extended-length paths to an ordinary local drive are valid file paths.
    return re.match(r'^//\?/[a-zA-Z]:/', normalized) is None
