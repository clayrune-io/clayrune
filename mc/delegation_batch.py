"""Hand over everything that queued up for a chat in one turn.

Reports of dispatched agents and of finished background jobs wait while the
chat they belong to works. They used to come one per turn: nine old job
results took nine turns in a row (2026-12-20). When the first waiting report
of a live chat is about to be handed over, `claim_companions` claims the
others too, each row under its own token, and `join` makes one message of
them. `drain_once` writes the outcome to every row.

Two rules keep the rest of the delivery contract as it was:
- Every report keeps its first line as a line of its own. The receipt check
  (mc/delegation_settlement.py) looks for that line, event id included.
- A batch holds either only reports from the chat's own spawner, or none of
  them. The turn a spawner's report starts must not report back to it, while
  a turn that other agents' reports start must (mc/delegation_wake_rearm.py).
  Mixing them would break one of the two; the other kind takes the next turn.

A chat that has to be revived first gets one report with the revival; the rest
follow together when that turn ends.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Mapping, Sequence

from mc.core import _log
from mc.delegation_settlement import REFUSED_BEFORE_HANDOFF
from mc.delegation_wake import PARENT_STATUS_BLOCK_PREFIX, delivery_message

MAX_CHARS = 20_000
# Which rows a turn boundary may pull (mc/delegation_pull.py). Legacy
# parent-status refusals predate the explicit check status. A boundary or an
# uncertain state always disqualifies the row.
PULLABLE_SQL = ("lease_until<=? AND handoff_boundary='' AND (state='pending' OR "
                "(state='blocked' AND (check_status=? OR last_error LIKE ?)))")
_PENDING_SQL = "lease_until<=? AND handoff_boundary='' AND state='pending'"


def pullable_args(now: float) -> tuple[Any, ...]:
    return now, REFUSED_BEFORE_HANDOFF, PARENT_STATUS_BLOCK_PREFIX + '%'


def _marker(number: int, total: int) -> str:
    # static/js/triggered-collapse.js reads this line to name every report.
    return f'=== Queued report {number} of {total} ==='


def join(messages: Sequence[str]) -> str:
    """One message. The first report still opens it, as every reader expects."""
    total = len(messages)
    return '\n\n'.join(text if n == 1 else f'{_marker(n, total)}\n{text}'
                       for n, text in enumerate(messages, 1))


def message_of(row: Mapping[str, Any]) -> str:
    return delivery_message(json.loads(row['payload'])['payload']['message'], row.get('accepted_at'))


def rows_of(row: dict[str, Any]) -> list[dict[str, Any]]:
    """The claimed row and what goes with it, oldest first."""
    return sorted([row, *row.get('_companions', ())], key=lambda r: (r['created_at'], r['event_id']))


def claim_companions(store, row: dict[str, Any], fits: Callable[[dict, dict], bool]) -> None:
    """Claim the chat's other waiting reports into `row['_companions']`.

    `fits(candidate, payload)` says whether a report may share this turn. The
    oldest go first and the first one that would pass MAX_CHARS ends the batch,
    so reports stay in order. Each claim is recorded before the next is tried:
    whatever happens afterwards, `drain_once` knows every row it has to settle.
    """
    taken = row.setdefault('_companions', [])
    pulled = '_ended_parent_turn' in row
    with store._db() as db:
        now = store.clock()
        where, args = (PULLABLE_SQL, pullable_args(now)) if pulled else (_PENDING_SQL, (now,))
        waiting = [dict(r) for r in db.execute(
            f'SELECT * FROM inbox WHERE parent_session_id=? AND event_id!=? AND {where} '
            'ORDER BY created_at, event_id',
            (row['parent_session_id'], row['event_id'], *args)).fetchall()]
    texts = [message_of(row)]
    for candidate in waiting:
        try:
            payload = json.loads(candidate['payload'])['payload']
            text = message_of(candidate)
        except (KeyError, TypeError, ValueError) as exc:
            # Left alone: it fails on its own claim, where its row says why.
            _log(f"[delegation-delivery] {candidate['event_id']} left out of a batch: {exc!r}")
            continue
        if not fits(candidate, payload):
            continue
        if len(join([*texts, text])) > MAX_CHARS:
            break

        def same_row(db, now, wanted=candidate):
            return db.execute(
                "SELECT * FROM inbox WHERE event_id=? AND state=? AND fence_token=? "
                "AND handoff_boundary='' AND lease_until<=?",
                (wanted['event_id'], wanted['state'], wanted['fence_token'], now)).fetchone()

        claimed = store.claim_inbox(
            **{'select_for_live_parent' if pulled else 'select': same_row})
        if claimed is not None:
            taken.append(claimed)
            texts.append(text)
