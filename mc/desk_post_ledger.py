"""Durable accounting for campaign API posts that already went out."""

from __future__ import annotations

import json

from mc import desk
from mc.core import _log


def fields(piece: dict, version: dict, campaign: dict | None, account: dict) -> dict:
    """The ledger row's context. A post with no campaign has no campaign id and no
    term, and takes its project from the post."""
    term = (campaign or {}).get('term') or {}
    return {
        'voice': account.get('voice') or '',
        'campaign_id': campaign['id'] if campaign else None,
        'project_id': (campaign if campaign is not None else piece).get('project_id'),
        'piece_id': piece['id'],
        'format': version.get('format') or piece.get('kind'),
        'account': account['id'],
        'term': None if campaign is None else str(term.get('index') or 1) if isinstance(term, dict) else '1',
    }


def _entry(receipt: dict, context: dict) -> dict:
    from mc.desk_spend_guard import post_cost

    return {**context, 'publish_id': receipt['item_id'], 'platform': receipt['platform'],
            'body': receipt['body'], 'url': receipt['permalink'],
            'published_at': receipt['posted_at'],
            'cost': context.get('cost', post_cost(receipt['platform'], receipt['body']))}


def platform_cost(row: dict) -> float:
    """A null campaign cost on an API receipt means it was paid outside the campaign."""
    from mc.desk_spend_guard import post_cost

    cost = row.get('cost', 0)
    if cost is None and row.get('publish_id') and row.get('campaign_id'):
        return post_cost(row['platform'], row.get('body') or '')
    return float(cost or 0)


# A failed receipt-file write keeps the successful send accounted for in this
# process. The next repair also retries persisting the publisher receipt.
_unwritten: dict[str, dict] = {}


def unwritten_receipt_ids() -> frozenset[str]:
    """Receipts already counted as spent, whose durable holds may still exist."""
    return frozenset(_unwritten)


def _save_receipt(receipt: dict) -> None:
    """Replace the hold and save the receipt in one write under both locks."""
    from mc import desk_publish, desk_unresolved_holds

    item_id = receipt['item_id']
    store = desk_publish._read_store(strict=True)
    store['receipts'][item_id] = receipt
    desk_unresolved_holds.discard(store, item_id)
    desk_publish._write_store(store)


def persist_receipt(receipt: dict, context: dict | None) -> None:
    """Called with the publisher lock held, after the platform confirms a send."""
    from mc import desk_spend_guard

    if context is not None:
        receipt['ledger_pending'] = _entry(receipt, context)
    with desk_spend_guard._lock:
        try:
            _save_receipt(receipt)
            _unwritten.pop(receipt['item_id'], None)
        except Exception as e:
            if context is not None:
                _unwritten[receipt['item_id']] = receipt
            _log(f"[desk_publish] CRITICAL: post {receipt['post_id']} for item {receipt['item_id']} "
                 f'succeeded but the receipt failed to persist. Check the account before retrying. '
                 f'Receipt: {json.dumps(receipt)}. Write error: {e}', level='error')


def _pending() -> list[dict]:
    from mc import desk_publish

    # Read the fallback first so a concurrent repair moving it to disk cannot
    # make the post disappear between reads. The receipt file is atomic.
    unwritten = _unwritten.copy()
    receipts = desk_publish._read_store()['receipts']
    for item_id, receipt in unwritten.items():
        if 'ledger_pending' not in receipts.get(item_id, {}):
            receipts[item_id] = receipt
    return [r for r in receipts.values() if r.get('ledger_pending')]


def accounted_posts(ledger: list[dict] | None = None) -> list[dict]:
    """The story ledger plus pending receipts, counted once during handoff.

    A caller supplying a ledger snapshot (the cadence check) holds the send
    lock. Budget callers read pending receipts first because repair writes
    the ledger before it clears the pending marker.
    """
    pending = _pending()
    rows = desk.list_ledger(limit=10 ** 9) if ledger is None else ledger
    if not pending:
        return rows
    ids = {r.get('publish_id') for r in rows}
    urls = {r['url'] for r in rows if r.get('url')}
    entries = [r['ledger_pending'] for r in pending]
    return rows + [r for r in entries if r['publish_id'] not in ids and r['url'] not in urls]


def matching_post(ledger: list[dict], publish_id: str, url: str | None) -> dict | None:
    return next((row for row in ledger if row.get('publish_id') == publish_id
                 or (url and row.get('url') == url)), None)


def stage_legacy(receipt: dict, context: dict) -> None:
    """An interrupted send created before receipts carried the pending row."""
    from mc import desk_publish

    with desk_publish._lock:
        persist_receipt(receipt, context)


def repair(receipt: dict) -> None:
    """Settle one receipt. The ledger and marker may be on separate writes."""
    from mc import desk_publish, desk_spend_guard

    try:
        item_id = receipt['item_id']
        with desk_publish._lock, desk_spend_guard._lock:
            if item_id in _unwritten:
                # A ledger row must not outlive the in-memory receipt while
                # the same spend is still on disk as a hold.
                _save_receipt(receipt)
                _unwritten.pop(item_id)
        desk.record_published(**receipt['ledger_pending'])
        with desk_publish._lock, desk_spend_guard._lock:
            _save_receipt({**receipt, 'ledger_pending': None})
    except Exception as e:
        _log(f"[desk_tick] post {receipt['post_id']} is live and its ledger repair is pending: {e}",
             level='error')


def repair_pending() -> None:
    for receipt in _pending():
        repair(receipt)
