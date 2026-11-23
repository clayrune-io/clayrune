"""A callback deferred to a busy parent is waiting, not failed (2026-11-23).

clayrune_website job:2ed26ab2... sat `pending` at 21 attempts, listed as
`delivery_failed` ("explicit recovery may be required"), and was delivered when
the parent's turn ended. DeliveryDeferred is retried indefinitely, so the list
must say so; the attempt that defers the row records why, the list does not
guess it from the error text."""
from __future__ import annotations

import sqlite3

from mc.delegation_delivery import (DeliveryDeferred, DeliveryStore, DeliveryBlocked,
                                    drain_once)

PAYLOAD = {'message': 'm', 'child_session_id': 'kid', 'summary': 's'}


def _accepted(tmp_path):
    store = DeliveryStore(tmp_path / 'd.db', clock=lambda: 100.0)
    assert store.enqueue('kid:turn:1', 'p', 'dave', PAYLOAD)
    row = store.claim_outbox()
    store.ack_outbox(row['event_id'], row['fence_token'])
    assert store.accept('kid:turn:1', 'p', 'dave', PAYLOAD)
    return store


def _drain_raising(store, exc):
    def boom(row):
        raise exc
    drain_once(store, send_outbox=lambda r: None, process_inbox=boom)


def _item(store):
    return store.list_recovery_status('p')['items'][0]


def test_deferred_row_reads_as_waiting_for_the_parent(tmp_path):
    store = _accepted(tmp_path)
    _drain_raising(store, DeliveryDeferred('some text that never mentions busy'))
    item = _item(store)
    assert item['state'] == 'pending'
    assert item['reason_code'] == 'parent_busy'
    assert 'retried automatically' in item['reason']


def test_label_comes_from_the_stored_code_not_the_error_text(tmp_path):
    store = _accepted(tmp_path)
    _drain_raising(store, DeliveryDeferred('parent is busy; completion remains pending'))
    with sqlite3.connect(tmp_path / 'd.db') as db:
        db.execute("UPDATE inbox SET wait_reason=''")        # an old row: no code
    assert _item(store)['reason_code'] == 'parent_busy'      # prefix fallback
    with sqlite3.connect(tmp_path / 'd.db') as db:
        db.execute("UPDATE inbox SET wait_reason='x', last_error='parent is busy'")
    assert _item(store)['reason_code'] == 'delivery_failed'  # a code that is not ours wins


def test_old_pending_failure_without_a_code_is_still_delivery_failed(tmp_path):
    store = _accepted(tmp_path)
    _drain_raising(store, RuntimeError('socket reset'))
    with sqlite3.connect(tmp_path / 'd.db') as db:
        db.execute("UPDATE inbox SET state='pending', last_error='socket reset', wait_reason=''")
    assert _item(store)['reason_code'] == 'delivery_failed'


def test_code_is_cleared_when_the_row_leaves_pending(tmp_path):
    store = _accepted(tmp_path)
    _drain_raising(store, DeliveryDeferred('parent is busy'))
    with sqlite3.connect(tmp_path / 'd.db') as db:
        db.execute("UPDATE inbox SET next_attempt=0")
    _drain_raising(store, DeliveryBlocked('nope'))
    item = _item(store)
    assert item['state'] == 'blocked' and item['reason_code'] == 'parent_unavailable'
    with sqlite3.connect(tmp_path / 'd.db') as db:
        assert db.execute('SELECT wait_reason FROM inbox').fetchone()[0] == ''


def test_existing_database_gains_the_column(tmp_path):
    path = tmp_path / 'old.db'
    DeliveryStore(path)
    with sqlite3.connect(path) as db:
        db.execute('ALTER TABLE inbox DROP COLUMN wait_reason')
    DeliveryStore(path)
    with sqlite3.connect(path) as db:
        assert 'wait_reason' in {r[1] for r in db.execute('PRAGMA table_info(inbox)')}
