"""Apply one turn's list of actions, in order, and return the record to keep.

Each action is its own write (the library functions take the Desk store lock
themselves), so a failure leaves the earlier ones done and the later ones still
tried (contract 2.3). Nothing here raises: a turn that already has an answer for
the person must still save it."""
from __future__ import annotations

from mc.core import _log
from mc.desk_agent_act import base, journal, registry
from mc.desk_pieces import PieceError


def run(actions, ctx: base.Ctx) -> dict | None:
    if not isinstance(actions, list):
        actions = [actions] if isinstance(actions, dict) else []
    items: list[dict] = []
    unknown: list[str] = []
    skipped = 0
    for raw in actions:
        verb = str(raw.get('verb') or '') if isinstance(raw, dict) else ''
        mod = registry.get(verb)
        if mod is None:
            unknown.append(verb[:40])
            continue
        if len(items) >= journal.MAX_ACTS:
            skipped += 1
            continue
        act_id = f'a{len(items) + 1}'
        try:
            did = mod.apply(ctx, raw)
            key, ref = base.target_ref(did['target'])
            stamp = base.target_stamp(key, ref)
            journal.refresh_stamps(items, ref, stamp, key=key)
            items.append(journal.applied(act_id, verb, did['summary'], did['target'], did['before'], did['after'],
                                         stamp, did.get('note')))
        except PieceError as e:
            items.append(journal.failed(act_id, verb, verb.replace('_', ' '), str(e)))
        except Exception as e:   # a library or store fault: say so, never lose the reply
            _log(f'[desk] agent action {verb} failed: {e}', flush=True)
            items.append(journal.failed(act_id, verb, verb.replace('_', ' '), 'it could not be applied'))
    return journal.record(items, unknown, skipped)
