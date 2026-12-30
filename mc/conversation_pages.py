"""On-demand chat history, ordered once per walk by activity and chat ID."""
from __future__ import annotations

from bisect import bisect_left
from collections import OrderedDict
from dataclasses import dataclass
from itertools import islice
from threading import Lock
from time import monotonic
from typing import Any, Callable
from uuid import uuid4

from mc import off_record

Row = dict[str, Any]
Key = tuple[float, str]
Cursor = tuple[float, str, str]
Hydrate = Callable[[list[Row]], dict[str, Row]]


def provider_of(row: Row) -> str:
    return str(row.get('provider') or 'claude').lower()


def row_key(row: Row) -> Key:
    if row.get('claude_session_id'):
        identity = 'claude:' + row['claude_session_id']
    elif row.get('mc_session_id'):
        identity = 'mc:' + row['mc_session_id']
    else:
        identity = provider_of(row) + ':' + (row.get('provider_session_id') or '')
    return -float(row.get('mtime') or 0), identity


def conversation_ids(row: Row) -> list[str]:
    return [*off_record.ids_of(row), row.get('mc_session_id') or '', *(row.get('rolled_from') or [])]


def private_ids(log: list[Row], registry: dict) -> set[str]:
    return set(registry).union(off_record.marked_row_ids(log))


def _agent_run(row: Row) -> bool:
    """A run another agent started that nobody typed in. A chat a person moved
    into its own thread also names a spawner, and it is still their chat."""
    return (bool(row.get('spawned_by_session_id')) and not row.get('human_joined')
            and row.get('trigger_type') != 'manual')


def eligible(row: Row, private: set[str]) -> bool:
    return (not row.get('off_record') and not row.get('incognito') and not row.get('redacted')
            and not _agent_run(row)
            and not private.intersection(conversation_ids(row)))


def chat_candidate(row: Row) -> bool:
    """Remove internal dispatches before they count towards an app's history."""
    first = (row.get('first_user') or '').lstrip()
    if first.startswith('Previous exchange in this conversation:'):
        return False
    if row.get('human_joined') or row.get('steward') or first.startswith('[Steward cycle]'):
        return True
    if row.get('trigger_type') in {'schedule', 'hivemind_worker', 'hivemind_orchestrator',
                                  'hivemind', 'auto', 'housekeeping'}:
        return False
    if row.get('source') in {'agent', 'api', 'cron'} and not row.get('character'):
        return False
    return bool(row.get('turns') or row.get('character') or row.get('source')
                or first or (row.get('last_user') or '').strip() or provider_of(row) == 'codex')


class ExpiredPage(ValueError):
    pass


class InvalidBoundary(ValueError):
    pass


@dataclass
class Snapshot:
    scope: tuple[str, str, str]
    keys: list[Key]
    rows: list[Row]
    touched: float
    hydrate: Hydrate


class ConversationPages:
    """Bounded in-process snapshots. The cursor is a key, never a row count."""

    def __init__(self) -> None:
        self._snapshots: OrderedDict[str, Snapshot] = OrderedDict()
        self._lock = Lock()

    def start(self, scope: tuple[str, str, str], rows: list[Row],
              hydrate: Hydrate) -> tuple[str, Snapshot]:
        # Deduplicate aliases from multiple row sources before cutting any page.
        by_id: dict[str, Row] = {}
        for row in sorted(rows, key=row_key):
            by_id.setdefault(row_key(row)[1], row)
        ordered = list(by_id.values())
        token = uuid4().hex
        snapshot = Snapshot(scope, [row_key(row) for row in ordered], ordered, monotonic(), hydrate)
        return token, snapshot

    def resume(self, scope: tuple[str, str, str], cursor: Cursor) -> Snapshot:
        with self._lock:
            snapshot = self._snapshots.get(cursor[2])
            if snapshot is None or snapshot.scope != scope or monotonic() - snapshot.touched > 1800:
                raise ExpiredPage
            return snapshot

    def page(self, token: str, snapshot: Snapshot, limit: int, private: set[str],
             cursor: Cursor | None = None) -> tuple[list[Row], Cursor | None]:
        start = 0
        if cursor is not None:
            key = -cursor[0], cursor[1]
            boundary = bisect_left(snapshot.keys, key)
            if boundary == len(snapshot.keys) or snapshot.keys[boundary] != key:
                raise InvalidBoundary('Unknown cursor boundary')
            start = boundary + 1
        matches = (row for row in islice(snapshot.rows, start, None) if eligible(row, private))
        page = []
        while len(page) <= limit:
            batch = list(islice(matches, limit + 1 - len(page)))
            if not batch:
                break
            hydrated = snapshot.hydrate([row for row in batch if row.get('_claude_candidate')])
            for candidate in batch:
                row = (hydrated.get(candidate['claude_session_id']) if candidate.get('_claude_candidate')
                       else candidate)
                if row and eligible(row, private) and chat_candidate(row):
                    page.append(row)
        if len(page) <= limit:
            return page, None
        activity, identity = row_key(page[limit - 1])
        with self._lock:
            snapshot.touched = monotonic()
            self._snapshots[token] = snapshot
            self._snapshots.move_to_end(token)
            while len(self._snapshots) > 16:
                self._snapshots.popitem(last=False)
        return page[:limit], (-activity, identity, token)
