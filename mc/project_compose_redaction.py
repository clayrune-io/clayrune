"""Remove credentials from data crossing a project compose model boundary."""
from __future__ import annotations

import re
from urllib.parse import unquote

from mc.secrets_store import redact


_MARKER = '[redacted]'
_PRIVATE_KEY = re.compile(r'-----BEGIN [\w ]*PRIVATE KEY-----[\s\S]*?(?:-----END [\w ]*PRIVATE KEY-----|\Z)')
_USERINFO = re.compile(r'(?i)([a-z][a-z0-9+.-]*://)[^/\s@]+@')
_AUTH = re.compile(r'(?i)\b(?:bearer|basic)\s+[a-z0-9_~+/=.-]{8,}')
_TOKEN = re.compile(
    r'(?i)(?<![\w-])(?:'
    r'gh[pousr]_[a-z0-9]{16,}|github_pat_[\w]{16,}|sk-(?:ant-|proj-)?[\w-]{16,}'
    r'|xox[baprs]-[\w-]{8,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}'
    r'|eyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}|glpat-[\w-]{12,}|npm_[\w]{16,}'
    r'|ya29\.[\w-]{12,}|(?:sk|rk)_(?:live|test)_[\w-]{12,}|hf_[\w]{16,}'
    r'|[0-9]{6,12}:[A-Za-z0-9_-]{30,})(?![\w-])'
)
_ASSIGNMENT = re.compile(
    r'''(?ix)\b([\w-]*(?:api[-_ ]?key|access[-_ ]?token|refresh[-_ ]?token|client[-_ ]?secret|'''
    r'''password|passwd|secret|token|credential|session[-_]?cookie)[\w-]*)'''
    r'''["']?\s*[:=]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s&;,}\]"'`]+)'''
)


def clean(value: str) -> str:
    """Redact vault values and common non-vault credentials before truncation."""
    value = redact(value)
    # Encoded secrets can appear in links and folder names. Decode before the
    # shape checks, keeping vault redaction on both spellings.
    if '%' in value:
        value = redact(unquote(value))
    value = _PRIVATE_KEY.sub(_MARKER, value)
    value = _USERINFO.sub(r'\1', value)
    value = _AUTH.sub(_MARKER, value)
    value = _TOKEN.sub(_MARKER, value)
    return _ASSIGNMENT.sub(lambda m: f'{m[1]}={_MARKER}', value)


def excerpt(value: str, limit: int) -> str:
    return ' '.join(clean(value).split())[:limit]
