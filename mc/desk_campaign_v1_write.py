"""Create and patch a campaign in the v1 shape, apart from any HTTP route.

The bodies of `POST /api/desk/campaigns?shape=v1` and `PATCH /api/desk/campaigns/<id>?shape=v1`
lived in `desk_routes.py`. They sit here so a caller that is not a request (the
Desk agent's actions, `mc/desk_agent_act/`) goes through the same checks: the
state words, the engine pick, the draft-or-proposal rule, the budget guard.

Who is asking is NOT read here. The route works out "is this a person's save"
from the request and passes the answers in; an in-process caller writes them
explicitly, so an agent's write is never graded as the person's. Every refusal
is a `WriteRefused` carrying the status and the JSON body the route sends."""
from __future__ import annotations

import re
from typing import Callable, Optional

from mc import desk as _desk
from mc import desk_campaign_budget as _campaign_budget
from mc import desk_campaign_engine as _campaign_engine
from mc import desk_withdrawal as _withdrawal

CLIENT_CAMPAIGN_ID = re.compile(r'^[A-Za-z0-9_-]{1,80}$')


class WriteRefused(Exception):
    """A write that was not made. `status` and `body` are what the route answers."""

    def __init__(self, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.status = status
        self.body = {'error': message, **extra}


def check_engine_pick(body, campaign_id: Optional[str], load_project: Callable) -> None:
    """Validate (and normalise in place) a campaign body's `how.engine` before the
    store write. Raises WriteRefused when the pick is not one the live catalog offers."""
    try:
        _campaign_engine.check_save(body, campaign_id, load_project)
    except _campaign_engine.EngineError as e:
        raise WriteRefused(str(e), e.status, engine_pick=True)


def create(d: dict, load_project: Callable) -> dict:
    """A v1 create is a draft or a proposal, never a started campaign: Start is
    its own gated route, so a body naming any other state is refused rather
    than quietly downgraded. The id may be the client's own (the optimistic
    draft already navigated to it); a taken id is a 409, not an overwrite.
    Returns the v1 campaign."""
    body = _desk.v1_campaign_in(d)
    check_engine_pick(body, None, load_project)
    state = body.pop('state', 'proposed')
    if state not in ('draft', 'proposed'):
        raise WriteRefused('a new campaign starts as a draft or a proposal')
    cid = d.get('id')
    if cid is not None and not (isinstance(cid, str) and CLIENT_CAMPAIGN_ID.match(cid)):
        raise WriteRefused('campaign id must be 1-80 letters, digits, - or _')
    try:
        camp = _desk.create_campaign(
            body.get('title') or '', body.get('thesis') or '',
            voices=body.get('voices') or body.get('voice'),
            agenda=body.get('agenda') or '', project_id=body.get('project_id'),
            plan=body.get('plan'), goal=body.get('goal'), term=body.get('term'),
            how=body.get('how'), map_=body.get('map'), subject=body.get('subject'),
            state=state, campaign_id=cid, voiceless_ok=True, color=body.get('color'))
    except _desk.CampaignExists:
        raise WriteRefused('a campaign with that id already exists', 409)
    except ValueError as e:
        raise WriteRefused(str(e))
    return _desk.v1_campaign(camp)


def patch(campaign_id: str, d: dict, load_project: Callable, *, unattended: bool,
          persons_save: Callable[[dict, str], bool]) -> dict:
    """A v1 patch. `unattended`: the caller is not a person at the dashboard (it
    may not resume a paused campaign). `persons_save(patch, field)`: whether this
    is a person's own save naming `field` (only a person releases a paused
    campaign through `state` or widens a budget through `how`); an in-process
    caller passes `lambda *_: False`. Returns the v1 campaign."""
    try:
        body = _desk.v1_campaign_in(d)
    except ValueError as e:                     # a malformed goal et al.
        raise WriteRefused(str(e))
    check_engine_pick(body, campaign_id, load_project)
    try:
        camp = _desk.update_campaign(
            campaign_id, body, forbid_start=True, forbid_resume=unattended,
            forbid_release_resume=body.get('state') in ('draft', 'proposed', 'running')
            and not persons_save(body, 'state'),
            forbid_budget_widen='how' in body and not persons_save(body, 'how'))
    except (_withdrawal.ResumeRefused, _campaign_budget.ChangeRefused) as e:
        raise WriteRefused(str(e), 403)
    except ValueError as e:
        raise WriteRefused(str(e))
    if camp is None:
        raise WriteRefused('campaign not found', 404)
    return _desk.v1_campaign(camp)
