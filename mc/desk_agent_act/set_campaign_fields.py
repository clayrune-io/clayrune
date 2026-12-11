"""Fill in a draft campaign: its title, brief, cadence, end date and accounts."""
from __future__ import annotations

from datetime import date, datetime

from mc import desk_schedule_rule as schedule_rule
from mc.desk_agent_act import base, campaign_scope
from mc.desk_pieces import PieceError

TITLE_MAX = 200         # the Brief's own title field
PER_WEEK = (1, 30)      # the Limits card's inputs (desk-v1-how.js)
MIN_GAP_H = (0, 72)
LABELS = {'title': 'title', 'brief': 'brief', 'per_week': 'posts a week', 'min_gap_h': 'minimum gap',
          'end_date': 'end date', 'accounts': 'accounts'}

USAGE = ('{"verb": "set_campaign_fields", "campaign_id": "<id>", "title": "<name>", "brief": "<what it is for>", '
         '"per_week": <posts a week, 1 to 30, or null>, "min_gap_h": <hours apart, 0 to 72, or null>, '
         '"end_date": "<YYYY-MM-DD or null>", "accounts": ["<connected account ids>"]}: set any of those fields on a '
         'campaign that is still a draft or a proposal (leave out the ones you are not changing). Accounts replace the '
         'whole list. A campaign that is approved, started, paused or over is the user\'s; this is refused on it.')


def _whole(value, what: str, low: int, high: int):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise PieceError(f'{what} must be a whole number from {low} to {high}, or null')
    return value


def _end_date(value):
    if value is None or value == '':
        return None
    try:
        day = date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        day = None
    if day is None:
        raise PieceError('the end date must be a day written YYYY-MM-DD, or null')
    if day < datetime.now(schedule_rule._zone()).date():
        raise PieceError('the end date is in the past')
    return value


def _checked(ctx: base.Ctx, args: dict) -> dict:
    out: dict = {}
    if 'title' in args:
        title = (base.text(args, 'title') or '').strip()
        if not title or len(title) > TITLE_MAX:
            raise PieceError(f'the title must be 1 to {TITLE_MAX} characters')
        out['title'] = title
    if 'brief' in args:
        out['brief'] = base.short_text(args['brief'] if args['brief'] is not None else '', 'the brief')
    if 'per_week' in args:
        out['per_week'] = _whole(args['per_week'], 'posts a week', *PER_WEEK)
    if 'min_gap_h' in args:
        out['min_gap_h'] = _whole(args['min_gap_h'], 'the minimum gap', *MIN_GAP_H)
    if 'end_date' in args:
        out['end_date'] = _end_date(args['end_date'])
    if 'accounts' in args:
        out['accounts'] = campaign_scope.eligible_accounts(ctx, args['accounts'] if args['accounts'] is not None else [])
    if not out:
        raise PieceError('name at least one field to set: ' + ', '.join(LABELS))
    return out


def apply(ctx: base.Ctx, args: dict) -> dict:
    v1 = campaign_scope.read_draft(ctx, args.get('campaign_id'))
    want = _checked(ctx, args)
    now = campaign_scope.fields_of(v1)
    changes = {k: v for k, v in want.items() if now[k] != v}
    name = (v1.get('plan') or {}).get('title') or 'Untitled'
    if not changes:
        raise PieceError(f'"{name[:80]}" already says that, so nothing changed')
    after = campaign_scope.fields_of(campaign_scope.write_fields(v1['id'], v1, changes, person=False))
    said = ', '.join(LABELS[k] for k in changes)
    return {'summary': f'set the {said} of the campaign "{name[:80]}"', 'target': {'campaign_id': v1['id']},
            'before': {k: now[k] for k in changes}, 'after': {k: after[k] for k in changes}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    v1 = campaign_scope.reload_draft(ctx, receipt['target']['campaign_id'])
    campaign_scope.refuse_past_draft(v1)
    now = campaign_scope.fields_of(v1)
    for key, value in receipt['after'].items():
        if now[key] != value:
            raise base.changed_since(f'the campaign\'s {LABELS[key]}')
    campaign_scope.write_fields(v1['id'], v1, dict(receipt['before']), person=True)
