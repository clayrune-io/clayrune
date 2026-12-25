"""A listing whose item the owner removed (MC-1151 security review).

The owner may take something off the list of what they ship. Its listings stay,
with their drafts and reports, because those are history. They do not apply any
more: no new draft, no new check, no copy.

Nothing is stored for this. A listing is about a removed item when it names an
item the checklist no longer has. A documentation card names none.

Pure: reads what it is given.
"""
from __future__ import annotations

REASON = 'You removed this item from what you ship.'


def is_removed(checklist: dict, artifact_id: str | None) -> bool:
    return artifact_id is not None and all(
        a['id'] != artifact_id for a in checklist['artifacts'])
