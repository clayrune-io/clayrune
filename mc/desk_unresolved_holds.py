"""Spend held for an in-flight or unresolved send, kept in the receipts store.

A paid post gets a hold before its create request. A confirmed success replaces
the hold with a receipt. A definitive rejection releases it. An interruption or
ambiguous response leaves it for `desk_tick.report_posted` or an explicit release.

Each hold is one row under `unresolved` in the receipts file `desk_publish` already
keeps (atomic writes, one file, one writer lock), keyed by the item id:
`{campaign_id, amount, what, at}`. `desk_spend_guard.campaign_budget` adds `total()` to
what it counts as reserved, so a hold survives a restart because it is a file row, not a
dict entry.

LOCKING. Writers hold `desk_publish._lock`. Transferring a reservation to the
file also takes the spend lock, so a budget check counts it once throughout.
"""

from __future__ import annotations

from collections.abc import Collection
from contextlib import contextmanager
from typing import TYPE_CHECKING

from mc.core import _log, now_iso

if TYPE_CHECKING:
    from mc.desk_spend_guard import Reservation


def _rows(store: dict) -> dict:
    rows = store.get('unresolved')
    return rows if isinstance(rows, dict) else {}


def keep(item_id: str, campaign_id: str, amount: float, what: str) -> None:
    """Persist one hold. A write failure must prevent the create request."""
    from mc import desk_publish
    store = desk_publish._read_store(strict=True)
    rows = _rows(store)
    rows[str(item_id)] = {'campaign_id': campaign_id, 'amount': float(amount), 'what': what, 'at': now_iso()}
    store['unresolved'] = rows
    desk_publish._write_store(store)


def get(item_id: str, *, store: dict | None = None) -> dict | None:
    from mc import desk_publish
    row = _rows(desk_publish._read_store() if store is None else store).get(str(item_id))
    return dict(row) if isinstance(row, dict) else None


def take(item_id: str) -> dict | None:
    """Remove and return one hold (None when there is none)."""
    from mc import desk_publish
    store = desk_publish._read_store(strict=True)
    row = discard(store, item_id)
    if row is not None:
        desk_publish._write_store(store)
    return row


def discard(store: dict, item_id: str) -> dict | None:
    """Remove a hold from the snapshot to include in the caller's store write."""
    row = _rows(store).pop(str(item_id), None)
    return dict(row) if isinstance(row, dict) else None


def total(campaign_id: str, *, exclude: Collection[str] = ()) -> float:
    """What this campaign has held for unresolved sends. Raises `RuntimeError` when
    the receipts file cannot be read: an unreadable file must not read as "nothing
    held" (the caller turns it into a refusal)."""
    from mc import desk_publish
    try:
        store = desk_publish._read_store(strict=True)
    except desk_publish.PublishError as e:
        raise RuntimeError(str(e)) from e
    return sum(float(r.get('amount') or 0) for item_id, r in _rows(store).items()
               if item_id not in exclude and isinstance(r, dict) and r.get('campaign_id') == campaign_id)


@contextmanager
def before_create(item_id: str, reservation: Reservation | None):
    """Make a charged send's hold durable before allowing its create request."""
    if reservation is None:
        yield
        return
    from mc import desk_publish, desk_spend_guard

    with desk_spend_guard._lock:
        try:
            keep(item_id, reservation.campaign_id, reservation.amount, reservation.what)
        except Exception as e:
            raise desk_publish.PublishError(
                f'Could not save the campaign spend hold. The post was not sent: {e}', code='retry') from e
        desk_spend_guard.release(reservation)
    try:
        yield
    except desk_publish.PublishError as e:
        if not e.maybe_posted:
            try:
                take(item_id)
            except Exception as release_error:
                _log(f'[desk_publish] could not release the spend hold for rejected item {item_id}: '
                     f'{release_error}', level='error')
        raise
