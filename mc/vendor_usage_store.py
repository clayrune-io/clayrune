"""Tables of the vendor's own daily token totals (dac7c0e5), schema v9 of
`data/usage_breakdown.sqlite`, and the two reads the comparison needs.

  vendor_usage_day   one row per vendor and UTC day; the newest value wins.
  vendor_usage_read  one row per vendor: the last attempt, the last success
                     and why the last attempt failed. It also holds the hourly
                     limit, so a restart does not read again early.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Optional

TABLES = {'vendor_usage_day', 'vendor_usage_read'}


def create_tables(db: sqlite3.Connection) -> None:
    db.execute('CREATE TABLE vendor_usage_day ('
               ' provider TEXT NOT NULL,'
               ' day TEXT NOT NULL,'              # YYYY-MM-DD, UTC
               ' tokens INTEGER NOT NULL,'
               ' fetched_at TEXT NOT NULL,'
               ' PRIMARY KEY(provider, day))')
    db.execute('CREATE TABLE vendor_usage_read ('
               ' provider TEXT PRIMARY KEY,'
               ' attempted_at TEXT NOT NULL,'
               ' succeeded_at TEXT,'
               ' error TEXT)')


def claim(db: sqlite3.Connection, provider: str, now: datetime, every_s: float) -> bool:
    """Take this hour's read, or False when it was already taken."""
    row = db.execute('SELECT attempted_at FROM vendor_usage_read WHERE provider=?', (provider,)).fetchone()
    if row and timedelta(0) <= now - datetime.fromisoformat(row[0]) < timedelta(seconds=every_s):
        return False
    db.execute('INSERT INTO vendor_usage_read (provider, attempted_at) VALUES (?,?) '
               'ON CONFLICT(provider) DO UPDATE SET attempted_at=excluded.attempted_at',
               (provider, now.isoformat()))
    return True


def save(db: sqlite3.Connection, provider: str, days: dict[str, int], at: str) -> None:
    db.executemany('INSERT INTO vendor_usage_day (provider, day, tokens, fetched_at) VALUES (?,?,?,?) '
                   'ON CONFLICT(provider, day) DO UPDATE SET tokens=excluded.tokens, '
                   'fetched_at=excluded.fetched_at',
                   [(provider, day, tokens, at) for day, tokens in days.items()])
    db.execute('UPDATE vendor_usage_read SET succeeded_at=?, error=NULL WHERE provider=?', (at, provider))


def fail(db: sqlite3.Connection, provider: str, error: str) -> None:
    db.execute('UPDATE vendor_usage_read SET error=? WHERE provider=?', (error, provider))


def read_state(db: sqlite3.Connection, provider: str) -> Optional[dict]:
    row = db.execute('SELECT * FROM vendor_usage_read WHERE provider=?', (provider,)).fetchone()
    return dict(row) if row else None


def day_totals(db: sqlite3.Connection, provider: str, since_day: str) -> dict[str, int]:
    return {r[0]: r[1] for r in db.execute(
        'SELECT day, tokens FROM vendor_usage_day WHERE provider=? AND day>=?', (provider, since_day))}


def chat_history(db: sqlite3.Connection, provider: str) -> tuple[list[dict], list[dict]]:
    """(session facts, checkpoints oldest first) of one vendor's chats."""
    facts = db.execute(
        'SELECT session_id, input_processed_total, output_tokens, started_at, ended_at, updated_at '
        'FROM session_fact WHERE provider=?', (provider,))
    facts = [dict(r) for r in facts]
    checkpoints = db.execute(
        'SELECT session_id, checkpoint_type, observed_at, input_processed_total, output_tokens '
        'FROM session_checkpoint WHERE provider=?', (provider,))
    return facts, sorted((dict(r) for r in checkpoints), key=lambda r: r['observed_at'])
