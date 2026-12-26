"""Seed disposable recovery histories before counting production connections."""
from contextlib import nullcontext
from unittest.mock import patch

from mc.delegation_delivery import DeliveryStore, callback_payload


def record(store, i, *, enqueue=True, parent='parent'):
    eid = f'child{i}:turn:1'
    payload = callback_payload(
        {'session_id': f'child{i}', 'status': 'completed', 'task': 't'}, f'result {i}', eid)
    store.record_completion_source(eid, 'p', parent, payload)
    if enqueue:
        assert store.enqueue(eid, 'p', parent, payload)
    return eid


def seeded_history(path, count, *, delivered=False):
    store = DeliveryStore(path)
    with store._db() as db:
        # Seeding keeps the real transactions but avoids a checkpoint and disk
        # sync for every row. Closing this connection restores normal I/O.
        db.execute('PRAGMA synchronous=OFF')
        with patch.object(store, '_db', lambda: nullcontext(db)):
            for index in range(count):
                record(store, index)
            if delivered:
                for _ in range(count):
                    row = store.claim_outbox()
                    store.ack_outbox(row['event_id'], row['fence_token'])
    return store
