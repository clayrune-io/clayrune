"""Mask secrets a web page shows before its text reaches an agent.

A logged-in pane reads authenticated pages, and a service's settings page often
prints an API key or token in plain view. /api/browser/read and the element
picker hand that text to an agent, so it would land in a transcript, a log or
MEMORY.md. This masks it first.

Two passes, both pure string work:
  1. Values the secrets vault has handed out in this process
     (`secrets_store.dispensed_values`), replaced with the same
     `[redacted:<name>]` marker `secrets_store.redact` uses.
  2. Known token shapes (sk-/pk-/rk- keys including sk-ant-, gh*_ and
     github_pat_, xox*-, AKIA, AIza, JWTs, Bearer/Basic) from
     `desk_connect.parameter_schema.TOKEN_PREFIXES`, replaced with
     `[redacted:token]`.

Callers report only the COUNT of masked items; the values never leave here.

On by default. Config `browser_read_redact_secrets` = false turns it off (read
live, no restart).
"""

from __future__ import annotations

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
        values = secrets_store.dispensed_values()
    except Exception:
        values = []
    for value, name in values:
        if value and value in text:
            count += text.count(value)
            text = text.replace(value, f'[redacted:{name}]')
    from mc.desk_connect.parameter_schema import TOKEN_PREFIXES
    text, n = TOKEN_PREFIXES.subn(TOKEN_MARKER, text)
    return text, count + n
