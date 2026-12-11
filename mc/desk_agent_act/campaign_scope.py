"""What the two campaign actions share: which campaigns the agent may touch, which
accounts it may name, and how a draft campaign's fields are read and written.

A campaign is the agent's to fill in only while it is a draft or a proposal and no
approval or start is on file. Writes go through `mc/desk_campaign_v1_write.py`, the
same create/patch the Desk's own v1 routes call, with the caller written out
(`unattended=True`, never a person's save) so an agent's write is never graded as
the person's."""
from __future__ import annotations

import copy

from mc import desk
from mc import desk_campaign_v1_write as writer
from mc.desk_agent_act import base
from mc.desk_pieces import PieceError

DRAFT_STATES = ('draft', 'proposed')
# Only `how.engine` makes the write read a project, and these actions never send `how`.
NO_PROJECT_LOOKUP = lambda _project_id: None    # noqa: E731


def refuse_past_draft(v1: dict) -> None:
    """A campaign that is approved, started, paused or over is the person's to change."""
    if v1.get('state') not in DRAFT_STATES or v1.get('approval') or v1.get('startedAt'):
        raise PieceError('this campaign is past the draft stage, so changing it is yours, not mine', 409)


def read_draft(ctx: base.Ctx, raw_id) -> dict:
    """The v1 campaign, if the agent was shown it, it is on this project and it is still a draft."""
    v1 = desk.v1_campaign(base.read_campaign(ctx, raw_id))
    refuse_past_draft(v1)
    return v1


def reload_draft(ctx: base.Ctx, campaign_id: str) -> dict:
    """An undo reads the campaign as it is now (never the receipt), draft or not."""
    with desk._store_lock:
        camp = (desk._read_store().get('campaigns') or {}).get(campaign_id)
    if camp is None or camp.get('project_id') != ctx.project_id:
        raise PieceError('that campaign is gone', 404)
    return desk.v1_campaign(camp)


def account_ids(plan: dict) -> list[str]:
    out = []
    for a in plan.get('accounts') or []:
        aid = a if isinstance(a, str) else (a or {}).get('channel_id')
        if aid:
            out.append(aid)
    return out


def fields_of(v1: dict) -> dict:
    """The fields the agent may fill, as the receipt keeps them."""
    plan = v1.get('plan') or {}
    cadence = plan.get('cadence') or {}
    end = plan.get('end') or {}
    brief = plan['brief'] if isinstance(plan.get('brief'), str) else (v1.get('thesis') or '')
    return {'title': plan.get('title') or '', 'brief': brief, 'per_week': cadence.get('per_week'),
            'min_gap_h': cadence.get('min_gap_h'), 'end_date': end.get('date'), 'accounts': account_ids(plan)}


def eligible_accounts(ctx: base.Ctx, raw) -> list[str]:
    """Accounts the Where step would offer a plan: ones the agent was shown that exist,
    are connected, can publish and are not preview-only. Never connects one."""
    if not isinstance(raw, list):
        raise PieceError('"accounts" must be a list of account ids')
    ids: list[str] = []
    for item in raw:
        aid = ctx.name(item)
        if aid is None or aid not in ctx.accounts:
            raise PieceError(f'{str(item)[:60]!r} is not one of the accounts you were shown')
        if aid not in ids:
            ids.append(aid)
    with desk._store_lock:
        store = desk._read_store()
    rows = {a['id']: a for a in desk.v1_accounts(store)}      # reads vault metadata, so outside the lock
    for aid in ids:
        row = rows.get(aid)
        if row is None:
            raise PieceError(f'account {aid} is not on this Desk')
        name = row.get('label') or aid
        if row.get('preview') or row.get('capability') == 'none':
            raise PieceError(f'{name} cannot publish, so a campaign cannot post on it')
        if not row.get('connected'):
            raise PieceError(f'{name} is not connected; only you connect an account')
    return ids


def write_fields(campaign_id: str, v1: dict, changes: dict, *, person: bool) -> dict:
    """Patch the named fields into the campaign's plan, leaving the rest of it as it is
    (the v1 patch replaces `plan` whole). Returns the v1 campaign after the write."""
    plan = copy.deepcopy(v1.get('plan') or {})
    if 'title' in changes:
        plan['title'] = changes['title']
    if 'brief' in changes:
        plan['brief'] = changes['brief']
    if 'per_week' in changes or 'min_gap_h' in changes:
        cadence = dict(plan.get('cadence') or {})
        for key in ('per_week', 'min_gap_h'):
            if key in changes:
                cadence[key] = changes[key]
        plan['cadence'] = cadence
    if 'end_date' in changes:
        plan['end'] = {**(plan.get('end') or {}), 'date': changes['end_date']}
    if 'accounts' in changes:
        plan['accounts'] = list(changes['accounts'])
    return write(lambda: writer.patch(campaign_id, {'plan': plan}, NO_PROJECT_LOOKUP, unattended=not person,
                                      persons_save=lambda *_: False))


def write(call) -> dict:
    """Run a campaign write; a refusal becomes the PieceError the runner reports."""
    try:
        return call()
    except writer.WriteRefused as e:
        raise PieceError(str(e), e.status)


def create(body: dict) -> dict:
    return write(lambda: writer.create(body, NO_PROJECT_LOOKUP))
