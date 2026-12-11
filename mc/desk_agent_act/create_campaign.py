"""Start a new campaign as a draft on this project. It never starts or approves it."""
from __future__ import annotations

from mc import desk
from mc.desk_agent_act import base, campaign_scope
from mc.desk_pieces import PieceError

TITLE_MAX = 80      # the New campaign sheet's own limit

USAGE = ('{"verb": "create_campaign", "title": "<name, up to 80 characters>", "brief": "<optional: what the campaign is for>", '
         '"accounts": ["<optional account ids from \\"accounts\\" that are connected>"], '
         '"as": "<optional short name to refer to it later in this reply>"}: make a new campaign for this project as a '
         'draft. Fill the rest with set_campaign_fields; only the user starts it.')


def _plan(title: str, brief: str, accounts: list[str]) -> dict:
    """The plan a campaign made in the New campaign sheet starts with (`desk-v1-campaign-sheet.js`)."""
    return {'title': title, 'brief': brief, 'audience': '',
            'goal': {'outcome': '', 'target': None, 'deadline': None, 'tracked': False},
            'accounts': accounts, 'angle': '', 'samples': [],
            'cadence': {'per_week': None}, 'end': {'date': None, 'post_cap': None},
            'replies': 'drafts', 'paid': False, 'generation': 'No video generation planned for this campaign'}


def apply(ctx: base.Ctx, args: dict) -> dict:
    title = (base.text(args, 'title') or '').strip()
    if not title:
        raise PieceError('a campaign needs a title')
    if len(title) > TITLE_MAX:
        raise PieceError(f'the title is {len(title)} characters; the limit is {TITLE_MAX}')
    brief = base.short_text(args.get('brief') or '', 'the brief')
    accounts = campaign_scope.eligible_accounts(ctx, args['accounts']) if args.get('accounts') else []
    made = campaign_scope.create({'state': 'draft', 'projectId': ctx.project_id, 'map': {'stop': 'how', 'done': []},
                                  'plan': _plan(title, brief, accounts)})
    ctx.remember(args.get('as'), made['id'], piece=False, campaign=True)
    return {'summary': f'started the campaign "{title}" as a draft', 'target': {'campaign_id': made['id']},
            'before': {}, 'after': {'created': True, 'title': title}}


def undo(ctx: base.Ctx, receipt: dict) -> None:
    cid = receipt['target']['campaign_id']
    v1 = campaign_scope.reload_draft(ctx, cid)
    campaign_scope.refuse_past_draft(v1)
    with desk._store_lock:
        store = desk._read_store()
    if any(p.get('campaign_id') == cid for p in (store.get('pieces') or {}).values()):
        raise base.changed_since('this campaign (it has posts in it now; remove them first)')
    if v1.get('updated_at') != receipt['stamp']:
        raise base.changed_since('this campaign')
    desk.delete_campaign(cid)
