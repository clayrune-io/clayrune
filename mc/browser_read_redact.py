"""Mask secrets a web page shows before its text reaches an agent.

A logged-in pane reads authenticated pages, and a service's settings page often
prints an API key or token in plain view. /api/browser/read and the element
picker hand that text to an agent, so it would land in a transcript, a log or
MEMORY.md. This masks it first.

Two passes, both pure string work:
  1. Values the secrets vault has handed out on this machine
     (`secrets_store.dispensed_values`), replaced with the same
     `[redacted:<name>]` marker `secrets_store.redact` uses.
  2. Known token shapes (sk-/pk-/rk- keys including sk-ant-, gh*_ and
     github_pat_, xox*-, AKIA, AIza, JWTs, Bearer/Basic credentials) from
     `desk_connect.parameter_schema.TOKEN_PREFIXES`, replaced with
     `[redacted:token]`.

Callers report only the COUNT of masked items; the values never leave here.

On by default. Config `browser_read_redact_secrets` = false turns it off (read
live, no restart).
"""

from __future__ import annotations

import re

from mc import state

CONFIG_KEY = 'browser_read_redact_secrets'
TOKEN_MARKER = '[redacted:token]'


def enabled() -> bool:
    return bool(state.CONFIG.get(CONFIG_KEY, True))


def mask(text):
    """(masked_text, count). Non-string or empty input comes back unchanged
    with a count of 0."""
    if not isinstance(text, str) or not text:
        return text, 0
    count = 0
    try:
        from mc import secrets_store
        # with-secret runs as its own process; pick up what it handed out.
        secrets_store.sync_dispensed_from_audit()
        values = secrets_store.dispensed_values()
    except Exception:
        values = []
    for value, name in values:
        if value and value in text:
            count += text.count(value)
            text = text.replace(value, f'[redacted:{name}]')
    n, text = _mask_token_shapes(text)
    return text, count + n


# The shared pattern's Bearer/Basic branch takes the word, ANY whitespace and
# 16+ token characters, which suits a parameter value but eats prose in a page:
# 'Basic responsibilities include ...', a 'Basic' heading followed on the next
# line by a long word, 'Bearer authentication-is-required'. For page text a
# Bearer/Basic match is kept only when it looks like a credential: right after
# an Authorization header, or on the same line with a token that carries a
# digit or base64 padding. desk_connect keeps the wider pattern; it is
# checking a value an agent typed, not reading prose.
_SCHEME = re.compile(r'(Bearer|Basic)(\s+)', re.I)
_SAME_LINE = re.compile(r'[ \t]+')
_CREDENTIAL_CHAR = re.compile(r'[0-9=]')
_AUTH_HEADER = re.compile(r'''Authorization\s*[:=]\s*["']?$''', re.I)


def _mask_token_shapes(text):
    from mc.desk_connect.parameter_schema import TOKEN_PREFIXES
    count = 0

    def repl(m):
        nonlocal count
        found = m.group(0)
        scheme = _SCHEME.match(found)
        if scheme:
            token = found[scheme.end():]
            after_header = bool(_AUTH_HEADER.search(m.string[max(0, m.start() - 40):m.start()]))
            credential = after_header or (_SAME_LINE.fullmatch(scheme.group(2))
                                          and _CREDENTIAL_CHAR.search(token))
            if not credential:
                # Not a credential: keep the words, but still mask any other
                # key shape inside the span (a 'Basic' line followed by sk-...).
                inner_n, inner = _mask_token_shapes(token)
                count += inner_n
                return found[:scheme.end()] + inner
        count += 1
        return TOKEN_MARKER

    text = TOKEN_PREFIXES.sub(repl, text)
    return count, text
