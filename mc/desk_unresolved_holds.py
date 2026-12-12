"""Spend held for a send whose outcome is unknown, kept in the receipts store.

A paid post whose create call got no definitive answer (a 5xx, a timeout, a dropped
connection) may be live. Its price stays held against the campaign's budget until a
person settles it (`desk_tick.report_posted` records what it cost, or
`desk_publish.release_unresolved` gives it back). The hold used to live in process
memory only, so a restart forgot it and the same budget could be spent again.

Each hold is one row under `unresolved` in the receipts file `desk_publish` already
keeps (atomic writes, one file, one writer lock), keyed by the item id:
`{campaign_id, amount, what, at}`. `desk_spend_guard.campaign_budget` adds `total()` to
what it counts as reserved, so a hold survives a restart because it is a file row, not a
dict entry.

LOCKING. The functions that change the store (`keep`, `take`) do not lock: the caller
holds `desk_publish._lock`, the lock every other writer of that file already takes
(`publish` holds it when it keeps a hold; `desk_publish.settle_unresolved` takes it
for `take`). `total` and `get` only read, and the file is replaced atomically.
"""

from __future__ import annotations

from mc.core import now_iso


def _rows(store: dict) -> dict:
    rows = store.get('unresolved')
    return rows if isinstance(rows, dict) else {}


def keep(item_id: str, campaign_id: str, amount: float, what: str) -> None:
    """Persist one hold. Raises when the store cannot be written; the caller then
    keeps the in-memory reservation, so the spend is never forgotten."""
    from mc import desk_publish
    store = desk_publish._read_store(strict=True)
    rows = _rows(store)
    rows[str(item_id)] = {'campaign_id': campaign_id, 'amount': float(amount), 'what': what, 'at': now_iso()}
    store['unresolved'] = rows
    desk_publish._write_store(store)


def get(item_id: str) -> dict | None:
    from mc import desk_publish
    row = _rows(desk_publish._read_store()).get(str(item_id))
    return dict(row) if isinstance(row, dict) else None


def take(item_id: str) -> dict | None:
    """Remove and return one hold (None when there is none)."""
    from mc import desk_publish
    store = desk_publish._read_store(strict=True)
    rows = _rows(store)
    row = rows.pop(str(item_id), None)
    if row is None:
        return None
    store['unresolved'] = rows
    desk_publish._write_store(store)
    return dict(row) if isinstance(row, dict) else None


def total(campaign_id: str) -> float:
    """What this campaign has held for unresolved sends. Raises `RuntimeError` when
    the receipts file cannot be read: an unreadable file must not read as "nothing
    held" (the caller turns it into a refusal)."""
    from mc import desk_publish
    try:
        store = desk_publish._read_store(strict=True)
    except desk_publish.PublishError as e:
        raise RuntimeError(str(e)) from e
    return sum(float(r.get('amount') or 0) for r in _rows(store).values()
               if isinstance(r, dict) and r.get('campaign_id') == campaign_id)
