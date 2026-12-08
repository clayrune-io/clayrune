"""Quick-reply chips: the stored shape (backlog bd2c43d4).

Two layers, both user data. The global set is `quick_replies` in config.json.
A project adds its own `quick_replies` on its record and lists in
`quick_replies_hidden` the global ones it does not want. A chip is its text:
what is on the chip is exactly what gets sent.
"""
from __future__ import annotations

from typing import Any, Mapping

CONFIG_KEY = 'quick_replies'
PROJECT_KEY = 'quick_replies'
HIDDEN_KEY = 'quick_replies_hidden'

# Product defaults for an install that never edited the list. An empty list is
# a choice (no global chips) and stays empty.
DEFAULTS = (
    'Explain what you did - briefly',
    'Simplify it for me',
    'Continue',
    "What's blocking you?",
)

MAX_ITEMS = 30
MAX_CHARS = 500


def clean_list(value: Any) -> list[str]:
    """Lenient read of a stored list: single-line, non-empty, no duplicates."""
    out: list[str] = []
    if not isinstance(value, list):
        return out
    for item in value:
        if not isinstance(item, str):
            continue
        text = ' '.join(item.split())[:MAX_CHARS]
        if text and text not in out:
            out.append(text)
    return out[:MAX_ITEMS]


def validate_list(value: Any, name: str) -> list[str]:
    """Strict write: refuse what `clean_list` would silently drop or cut."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f'{name} must be a list of text')
    if len(value) > MAX_ITEMS:
        raise ValueError(f'{name}: at most {MAX_ITEMS} quick replies')
    if any(len(' '.join(v.split())) > MAX_CHARS for v in value):
        raise ValueError(f'{name}: a quick reply is at most {MAX_CHARS} characters')
    return clean_list(value)


def global_list(config: Mapping[str, Any]) -> list[str]:
    value = config.get(CONFIG_KEY)
    return list(DEFAULTS) if value is None else clean_list(value)


def view(config: Mapping[str, Any], record: Mapping[str, Any] | None) -> dict[str, list[str]]:
    record = record or {}
    return {
        'global': global_list(config),
        'project': clean_list(record.get(PROJECT_KEY)),
        'hidden': clean_list(record.get(HIDDEN_KEY)),
    }
