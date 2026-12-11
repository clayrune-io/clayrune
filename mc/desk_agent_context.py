"""What the Desk agent can see of a project on every Desk surface.

The model reads only the JSON payload of its turn (it has no Desk-store access),
so "the agent cannot see my posts" is a payload bug, not a model one. Before this
module a campaign-less turn (Home, Calendar, Connections, Library, a loose post)
carried only a campaign list and the one focused piece, with no accounts, no
current time and no dates. This builds ONE bounded picture for both kinds of turn:

  now, now_local, timezone     the current moment, and how the person reads it
  accounts   (<= 20)           id, label, platform, connected
  campaigns  (<= 20)           id, title, state, cadence, end, account ids, version counts
  pieces     (<= 60)           loose posts included; needs-attention and upcoming first,
                               the open campaign's and the focused piece before those
  library    (<= 20)           newest media files an action may attach: path, title, kind
  totals                       how many exist, how many are shown, `truncated`

Never in here: engagement/inbox text, research results, harvested signals, or
anything fetched from outside Clayrune. A turn that can act (`mc/desk_agent_act/`)
must not be fed third-party text, so this module reads only the Desk store."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Optional

from mc import desk as _desk
from mc import desk_accounts as _accounts
from mc import desk_agent_library as _library
from mc import desk_pieces as _pieces
from mc import desk_schedule_rule as _schedule_rule
from mc import state as _state
from mc.core import now_iso

MAX_ACCOUNTS = 20
MAX_CAMPAIGNS = 20
MAX_PIECES = 60
MAX_LIBRARY = 20
BUDGET_BYTES = 24_000          # about 6k tokens, over the conversation which rides on top
BODY_EXCERPT = 160
BODY_FOCUS = 3000
FAILURE_CHARS = 200
TITLE_CHARS = 120

# A version in one of these needs a person's eye before it can go further.
_ATTENTION = ('failed', 'held', 'blocked', 'needs_review', 'unknown_outcome')


def _clip(value, n: int) -> str:
    return str(value or '')[:n]


def _failure_text(failure) -> str:
    if not failure:
        return ''
    text = failure if isinstance(failure, str) else json.dumps(failure, ensure_ascii=False)
    return text[:FAILURE_CHARS]


def _when(value) -> Optional[datetime]:
    try:
        return _desk._parse_dt(value) if value else None
    except (ValueError, TypeError):
        return None


def _next_time(piece: dict) -> Optional[datetime]:
    times = [t for t in [_when(piece.get('planned_at'))]
             + [_when(v.get('scheduled_at')) for v in piece.get('versions') or []] if t is not None]
    return min(times) if times else None


def _row(piece: dict, focus_id: Optional[str]) -> dict:
    cap = BODY_FOCUS if piece['id'] == focus_id else BODY_EXCERPT
    row: dict = {'id': piece['id'], 'title': _clip(piece.get('title'), TITLE_CHARS), 'kind': piece.get('kind'),
                 'campaign_id': piece.get('campaign_id'), 'planned_at': piece.get('planned_at') or None,
                 'draft': piece.get('draft_status') or None, 'assets': len(piece.get('assets') or []),
                 'versions': []}
    for v in piece.get('versions') or []:
        ver = {'id': v.get('id'), 'channel_id': v.get('account_id'), 'state': v.get('state'),
               'scheduled_at': v.get('scheduled_at') or None,
               'body': _clip(_pieces._effective_body(piece, v), cap)}
        if v.get('failure'):
            ver['failure'] = _failure_text(v['failure'])
        row['versions'].append(ver)
    if not row['versions'] and piece.get('body'):
        row['body'] = _clip(piece['body'], cap)
    if piece['id'] == focus_id:
        row['selected'] = True
    return row


def _priority(piece: dict, camp_id: Optional[str], focus_id: Optional[str], now: datetime) -> tuple:
    states = [v.get('state') for v in piece.get('versions') or []]
    nxt = _next_time(piece)
    upcoming = nxt is not None and nxt >= now
    return (0 if piece['id'] == focus_id else 1,
            0 if camp_id and piece.get('campaign_id') == camp_id else 1,
            0 if any(s in _ATTENTION for s in states) else 1,
            0 if upcoming else 1,
            nxt.timestamp() if upcoming and nxt else 0,
            -(_when(piece.get('updated_at')) or datetime.min.replace(tzinfo=timezone.utc)).timestamp())


def _own(store: dict, project_id: str) -> list[dict]:
    campaigns = store.get('campaigns') or {}
    return [p for p in (store.get('pieces') or {}).values()
            if not p.get('archive') and (p.get('project_id') == project_id
                                         or (campaigns.get(p.get('campaign_id')) or {}).get('project_id') == project_id)]


def _campaign_row(c: dict, pieces: list[dict]) -> dict:
    plan = c['plan'] if isinstance(c.get('plan'), dict) else {}
    state = c.get('state')
    counts: dict = {}
    for p in pieces:
        if p.get('campaign_id') == c['id']:
            for v in p.get('versions') or []:
                counts[v.get('state')] = counts.get(v.get('state'), 0) + 1
    return {'id': c['id'], 'title': _clip(c.get('title') or plan.get('title'), TITLE_CHARS),
            'state': _desk._V1_STATE_OUT.get(state, state) if isinstance(state, str) else state,
            'cadence': plan.get('cadence') or None, 'end': plan.get('end') or None,
            'accounts': list(plan.get('accounts') or []), 'versions_by_state': counts}


def _local(now: datetime) -> tuple[str, Optional[str]]:
    zone = _schedule_rule._zone()
    return now.astimezone(zone).strftime('%A %Y-%m-%d %H:%M %z'), (_state.CONFIG or {}).get('user_timezone') or None


def build(store: dict, project_id: str, *, camp_id: Optional[str] = None, focus_id: Optional[str] = None,
          chosen_accounts: Optional[list] = None, budget: int = BUDGET_BYTES) -> dict:
    """The shared sections of one turn's payload, from a Desk store already read
    (`desk._read_store`). `camp_id`: the open campaign, whose pieces rank first.
    `chosen_accounts`: when the open campaign names accounts, list only those."""
    now = datetime.now(timezone.utc)
    local, tz_name = _local(now)
    mine = _own(store, project_id)
    focus = (store.get('pieces') or {}).get(focus_id) if focus_id else None
    if focus is not None and all(p is not focus for p in mine):      # an archived post the person has open
        mine.append(focus)
    ranked = sorted(mine, key=lambda p: _priority(p, camp_id, focus_id, now))
    all_accounts = _accounts.v1_accounts(store)
    accounts = [{'id': a['id'], 'label': a.get('label'), 'platform': a.get('platform'), 'connected': a.get('connected')}
                for a in all_accounts if not chosen_accounts or a['id'] in chosen_accounts]
    accounts_total = len(accounts)
    camps = sorted((c for c in (store.get('campaigns') or {}).values()
                    if c.get('project_id') == project_id and c.get('state') != 'dropped'),
                   key=lambda c: c.get('created_at') or '', reverse=True)
    out = {'now': now_iso(), 'now_local': local, 'timezone': tz_name,
           'accounts': accounts[:MAX_ACCOUNTS],
           'campaigns': [_campaign_row(c, mine) for c in camps[:MAX_CAMPAIGNS]],
           'pieces': [_row(p, focus_id) for p in ranked[:MAX_PIECES]], 'library': _library.newest(MAX_LIBRARY, TITLE_CHARS)}
    shown = len(out['pieces'])
    # Over budget: drop from the bottom of the ranking (never the focused piece, which ranks first).
    while shown > 1 and len(json.dumps(out, ensure_ascii=False).encode('utf-8')) > budget:
        shown -= 1
        out['pieces'] = out['pieces'][:shown]
    out['totals'] = {'pieces': len(mine), 'pieces_shown': shown, 'campaigns': len(camps),
                     'campaigns_shown': len(out['campaigns']), 'accounts': accounts_total,
                     'accounts_shown': len(out['accounts']),
                     'truncated': shown < len(mine) or len(camps) > MAX_CAMPAIGNS or accounts_total > MAX_ACCOUNTS}
    return out
