"""Read ledger source metadata without replaying mail, jobs or conversations."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from mc import off_record, project_ledger as ledger
from mc.core import _log


@contextmanager
def read_database(path: Path) -> Iterator[sqlite3.Connection | None]:
    if not path.is_file():
        yield None
        return
    # query_only also works for a closed WAL database with no shared memory file.
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        yield db


def mail_facts(path: Path, project_id: str, *, intent_id: str = '',
               reply_id: str = '') -> Iterator[ledger.Fact]:
    with read_database(path) as db:
        if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                        "AND name='mail_outbound_intents'").fetchone():
            return
        if not reply_id:
            sql = 'SELECT intent_id,session_id,updated FROM mail_outbound_intents WHERE project_id=? AND message_id<>\'\''
            args = (project_id, intent_id) if intent_id else (project_id,)
            for row in db.execute(sql + (' AND intent_id=?' if intent_id else ''), args):
                yield ledger.fact('mail_intent_sent', row['intent_id'], row['updated'], row['session_id'])
        if not intent_id:
            sql = ('SELECT e.event_id,e.session_id,e.received_at,i.intent_id FROM events e '
                   'JOIN mail_outbound_intents i ON i.thread_hash=e.thread_hash '
                   'AND i.project_id=e.project_id AND i.session_id=e.session_id '
                   'WHERE e.project_id=? AND e.body_len>0 AND e.conflict_of=\'\'')
            args = (project_id, reply_id) if reply_id else (project_id,)
            for row in db.execute(sql + (' AND e.event_id=?' if reply_id else ''), args):
                yield ledger.fact('mail_reply_received', row['event_id'], row['received_at'], row['session_id'],
                                  intent_id=row['intent_id'])


def mail_intents(path: Path, project_id: str, hidden: set[str], *,
                 include_subject: bool = False) -> dict[str, dict[str, Any]]:
    """Resolve current expiry and, for eligible prompt rows, the sealed subject."""
    from mc.agent_mail_ledger_subject import read as read_subject
    from mc.secrets_store import peek_passphrase_key

    with read_database(path) as db:
        if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                        "AND name='mail_outbound_intents'").fetchone():
            return {}
        key = peek_passphrase_key() if include_subject else None
        intents = {}
        subject_table = key and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                          "AND name='mail_ledger_subjects'").fetchone()
        query = ("SELECT i.intent_id,i.session_id,i.project_id,i.expires,s.sealed_subject "
                 "FROM mail_outbound_intents i LEFT JOIN mail_ledger_subjects s ON i.intent_id=s.intent_id "
                 "AND i.state='accepted' WHERE i.project_id=? AND i.message_id<>''" if subject_table else
                 "SELECT intent_id,session_id,expires,NULL AS sealed_subject FROM mail_outbound_intents "
                 "WHERE project_id=? AND message_id<>''")
        for row in db.execute(query, (project_id,)):
            if row['session_id'] in hidden:
                continue
            data = {'expires': row['expires']}
            if key and row['sealed_subject'] is not None:
                subject = read_subject(dict(row), key)
                if subject:
                    data['subject'] = subject
            intents[row['intent_id']] = data
        return intents


def observe_mail(path: Path, *, intent_id: str = '', reply_id: str = '') -> None:
    """Mirror only successful, committed send or verified reply custody."""
    if not (intent_id or reply_id):
        return
    try:
        with read_database(path) as db:
            if db is None:
                return
            row = (db.execute('SELECT project_id FROM mail_outbound_intents WHERE intent_id=?', (intent_id,))
                   if intent_id else db.execute('SELECT project_id FROM events WHERE event_id=?', (reply_id,))).fetchone()
        if row:
            pid = row['project_id']
            facts = tuple(v for v in mail_facts(path, pid, intent_id=intent_id, reply_id=reply_id)
                          if not off_record.is_off_record({'session_id': v['source']['session_id']}))
            if facts:
                ledger.record(pid, *facts)
    except (OSError, sqlite3.Error, ValueError) as exc:
        _log(f'[project-ledger] mail observation failed: {type(exc).__name__}', flush=True)


def _object(value: str) -> dict[str, Any]:
    if not value:
        return {}
    parsed = json.loads(value)
    return parsed if isinstance(parsed, dict) else {}


def delivery_receipts(path: Path, project_id: str) -> dict[str, tuple[str, float, str]]:
    receipts = {}
    with read_database(path) as db:
        if db is None:
            return receipts
        for row in db.execute('SELECT event_id,parent_session_id,state,next_attempt,handoff_boundary,'
                              'submit_evidence FROM inbox WHERE project_id=?', (project_id,)):
            state, event = row['state'], row['event_id']
            if state not in ('submitted', 'processed', 'confirmed_in_transcript', 'handled'):
                continue
            boundary = _object(row['handoff_boundary'])
            if state == 'submitted' and boundary and not event.startswith('job:'):
                continue  # tracked child submission still needs transcript confirmation
            raw = row['submit_evidence']
            # Older installs wrote a prose receipt. It proves submission, but
            # never supplies a timestamp for a later-turn comparison.
            evidence = _object(raw) if raw.lstrip().startswith('{') else {}
            at = (ledger.epoch(boundary.get('at')) or
                  ledger.epoch(evidence.get('handoff_at')) or
                  (row['next_attempt'] if state == 'processed' else 0))
            receipts[event] = state, at, row['parent_session_id']
        for row in db.execute("SELECT event_id,parent_session_id FROM outbox WHERE project_id=? AND state='handled'",
                              (project_id,)):
            receipts.setdefault(row['event_id'], ('handled', 0., row['parent_session_id']))
    return receipts


def past_code_deltas(path: Path, sessions: list[str]) -> dict[str, dict[str, Any]]:
    # Reuse the stored attribution and its batch reader. A missing usage
    # database is normal for installs without the usage assistant enabled.
    if not path.is_file():
        return {}
    from mc.usage_breakdown_store import UsageBreakdownStore
    return UsageBreakdownStore(path).get_code_deltas(sessions)
