"""Which addresses a person recorded for a listing (MC-1151 security review).

A `url` field passes the check only when its value is exactly one of these:

  * the public page of an artifact in this checklist (for a listing about one
    artifact, that artifact's page only); or
  * the page of an `owner_provided` evidence record cited for that same field.

Artifacts and evidence are written by person-only routes, so an agent can reuse
an address the owner gave but cannot introduce one. Without this an agent could
resend a passing draft that points at someone else's repository.

Exact string match. Nothing is normalised beyond what `validate_public_url`
already did when the address was saved (it returns the string unchanged).

Pure: reads the document it is given.
"""
from __future__ import annotations

from typing import Iterable


def recorded(doc: dict, entry: dict, field: str, cited_ids: Iterable[str]) -> tuple[str, ...]:
    """Every address a person recorded that this field of this listing may use."""
    own = entry['artifact_id']
    found = {a['public_url'] for a in doc['checklist']['artifacts']
             if own is None or a['id'] == own}
    for ev_id in cited_ids:
        ev = doc['evidence'].get(ev_id)
        if ev and ev['source_kind'] == 'owner_provided' and field in ev['field_bindings']:
            found.add(ev['source_url'])
    return tuple(sorted(found))


def unrecorded(doc: dict, entry: dict, rev: dict, names: Iterable[str]) -> list[str]:
    """Which of these address fields of a stored revision hold an address that
    is not recorded now. An empty field holds no address."""
    out = []
    for name in names:
        value = rev['fields'].get(name, '')
        if value.strip() and value not in recorded(doc, entry, name,
                                                   rev['field_evidence'].get(name, ())):
            out.append(name)
    return out
