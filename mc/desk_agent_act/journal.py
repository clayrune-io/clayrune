"""The record one action leaves on the agent's turn (contract 2.4).

  {id, verb, summary, target:{piece_id, version_id?}, status: applied|failed|undone,
   before:{...}, after:{...}, stamp, note?}

`before`/`after` hold only the fields the action changed, so an Undo can check the
field still says `after` and write `before` back. `stamp` is the piece's
`updated_at` straight after the write."""
from __future__ import annotations

MAX_ACTS = 8        # per turn (Q6)
MAX_NOTE = 300


def applied(act_id: str, verb: str, summary: str, target: dict, before: dict, after: dict, stamp: str | None,
            note: str | None = None) -> dict:
    item = {'id': act_id, 'verb': verb, 'summary': summary[:200], 'status': 'applied',
            'target': {k: v for k, v in target.items() if v}, 'before': before, 'after': after, 'stamp': stamp}
    if note:
        item['note'] = note[:MAX_NOTE]
    return item


def failed(act_id: str, verb: str, summary: str, why: str) -> dict:
    return {'id': act_id, 'verb': verb, 'summary': summary[:200], 'status': 'failed', 'target': {},
            'before': {}, 'after': {}, 'stamp': None, 'note': why[:MAX_NOTE]}


def record(items: list[dict], unknown: list[str], skipped: int) -> dict | None:
    if not items and not unknown and not skipped:
        return None
    out: dict = {'items': items}
    if unknown:
        out['unknown'] = unknown
    if skipped:
        out['not_run'] = skipped
    return out


def summary(rec: dict) -> str:
    """One sentence for a reply that came back with actions and no words."""
    done = [i for i in rec['items'] if i['status'] == 'applied']
    bad = [i for i in rec['items'] if i['status'] == 'failed']
    parts = []
    if done:
        parts.append(f'Done: {"; ".join(i["summary"] for i in done)}.')
    if bad:
        parts.append(f'Not done: {"; ".join(i["summary"] + " (" + (i.get("note") or "failed") + ")" for i in bad)}.')
    return ' '.join(parts) or 'Nothing was changed.'


def find(rec, act_id: str) -> dict | None:
    return next((i for i in (rec or {}).get('items') or [] if i.get('id') == act_id), None)


def refresh_stamps(items: list[dict], ref: str | None, stamp: str | None, *, key: str = 'piece_id',
                   only_applied: bool = True) -> None:
    """The agent's own later write on a piece (or a campaign: `key='campaign_id'`) is not a
    change by someone else, so an earlier receipt on it follows the record's new
    `updated_at`. A write by anyone else leaves it behind, and the create/duplicate
    Undo then refuses."""
    for item in items:
        if item.get('target', {}).get(key) == ref and (item['status'] == 'applied' or not only_applied):
            item['stamp'] = stamp


def history_suffix(turn: dict) -> str:
    """What the model is told about an earlier reply's actions, so it neither repeats
    them nor believes one happened that did not."""
    rec = turn.get('acts')
    if not isinstance(rec, dict):
        return ''
    parts = []
    for status, label in (('applied', 'done'), ('undone', 'undone by the user'), ('failed', 'not done')):
        said = [i['summary'] + (f' ({i["note"]})' if status == 'failed' and i.get('note') else '')
                for i in rec.get('items') or [] if i.get('status') == status]
        if said:
            parts.append(f'{label}: {"; ".join(said)}')
    if rec.get('unknown'):
        parts.append(f'not done, no such action: {", ".join(rec["unknown"])}')
    if rec.get('not_run'):
        parts.append(f'{rec["not_run"]} more were not run (the limit is {MAX_ACTS} a turn)')
    return f' [actions {"; ".join(parts)}]' if parts else ''
