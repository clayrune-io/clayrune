"""Encrypted outbound subject metadata for the owning project's ledger."""
from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any, Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mc.core import _log


def initialize(db: sqlite3.Connection) -> None:
    db.execute('CREATE TABLE IF NOT EXISTS mail_ledger_subjects ('
               'intent_id TEXT PRIMARY KEY, sealed_subject BLOB NOT NULL)')
    db.execute('CREATE TRIGGER IF NOT EXISTS mail_ledger_subject_closed '
               "AFTER UPDATE OF state ON mail_outbound_intents WHEN NEW.state<>'accepted' "
               'BEGIN DELETE FROM mail_ledger_subjects WHERE intent_id=OLD.intent_id; END')
    db.execute('CREATE TRIGGER IF NOT EXISTS mail_ledger_subject_deleted AFTER DELETE ON mail_outbound_intents '
               'BEGIN DELETE FROM mail_ledger_subjects WHERE intent_id=OLD.intent_id; END')


def _aad(row: dict[str, Any]) -> bytes:
    return json.dumps(['clayrune-mail-ledger-subject', row['intent_id'], row['project_id'],
                       row['session_id']], separators=(',', ':')).encode()


def remember(db: sqlite3.Connection, row: dict[str, Any], subject: str,
             load_key: Callable[[], bytes | None]) -> None:
    """Keep only the subject after acceptance. Mail delivery owns the transaction."""
    try:
        key = load_key()
        if not isinstance(key, bytes) or len(key) != 32:
            return
        nonce = secrets.token_bytes(12)
        packed = nonce + AESGCM(key).encrypt(nonce, subject.encode(), _aad(row))
        db.execute('INSERT OR IGNORE INTO mail_ledger_subjects '
                   'SELECT intent_id,? FROM mail_outbound_intents WHERE intent_id=? AND state=\'accepted\'',
                   (packed, row['intent_id']))
    except (sqlite3.Error, OSError, ValueError) as exc:
        _log(f'[agent-mail] ledger subject write unavailable ({type(exc).__name__})', flush=True)


def read(row: dict[str, Any], key: bytes) -> str:
    try:
        packed = bytes(row['sealed_subject'])
        return AESGCM(key).decrypt(packed[:12], packed[12:], _aad(row)).decode()
    except (InvalidTag, ValueError, TypeError) as exc:
        _log(f'[agent-mail] ledger subject read unavailable ({type(exc).__name__})', flush=True)
        return ''
