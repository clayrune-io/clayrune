"""Read-only preview and queue projection for Desk releases."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mc import desk, desk_autopilot as autopilot, desk_pieces as pieces
from mc import desk_autopilot_media, desk_post_ledger, desk_spend_guard
from mc.desk_connect import permission_policy, post_consent
from mc.desk_release_stamp import NOT_APPROVED

WINDOW = timedelta(days=14)
VISIBLE = autopilot.WAITING + pieces.APPROVED_STATES + ('unknown_outcome',)


def _ordered(store: dict, now: datetime, campaign_id: str | None) -> list:
    rows = []
    for piece in (store.get('pieces') or {}).values():
        if piece.get('archive') or (campaign_id is not None and piece.get('campaign_id') != campaign_id):
            continue
        for version in piece.get('versions') or []:
            if version.get('deleted') or version.get('state') not in VISIBLE:
                continue
            at = autopilot.parse_time(version.get('scheduled_at'))
            key = (at or now, (version.get('approved') or {}).get('at') or '')
            rows.append((key, at, piece, version))
    return sorted(rows, key=lambda row: row[0])


def _rows(store: dict, now: datetime, campaign_id: str | None = None, *, horizon=None) -> list[dict]:
    ledger = list(desk_post_ledger.accounted_posts(store.get('ledger') or []))
    campaigns = store.get('campaigns') or {}
    accounts = store.get('accounts') or {}
    budgets: dict[str, dict] = {}
    out = []
    for _, at, piece, version in _ordered(store, now, campaign_id):
        if horizon and at and at >= horizon:
            continue
        camp = campaigns.get(piece.get('campaign_id'))
        account = accounts.get(version.get('account_id'))
        send_time = max(at, now) if at else now
        state = version.get('state')
        reason = None
        release = None
        if state == 'unknown_outcome':
            reason = autopilot.Refusal('Check whether this post already went out.', 'unknown_outcome')
        else:
            decision = autopilot.decide(store, piece, version, camp, account, send_time,
                                        attended=False, ledger=ledger)
            reason = decision.reason
            release = 'autopilot' if decision.autopilot else 'per_post'
        if reason is None and state not in pieces.APPROVED_STATES and release != 'autopilot':
            reason = autopilot.Refusal('This version needs your approval.', 'waiting_for_approval')
        status = 'waiting_for_you'
        if reason is None and account is not None:
            status = 'manual' if account.get('capability') in ('manual', 'assisted') else 'will_send'
            if status == 'will_send':
                if denied := post_consent.reason_for(account):
                    reason = autopilot.Refusal(denied, post_consent.CODE)
                elif camp is not None:
                    reason = _account_send(ledger, budgets, camp, account, piece, version, send_time,
                                           per_post=release == 'per_post')
                if reason:
                    status = 'waiting_for_you'
        if reason is None and camp and state in pieces.APPROVED_STATES and status == 'manual':
            reason = autopilot.Refusal('This account requires a person to post it.', 'manual_account')
        if status == 'waiting_for_you' and not autopilot.grant(camp):
            off = (camp or {}).get('autopilot_off')
            if off and reason == NOT_APPROVED:
                reason = autopilot.Refusal(off['reason'], off['code'])
        # Failed/held versions stay in review with the reason from their attempt.
        failure = version.get('failure')
        if status == 'waiting_for_you' and isinstance(failure, dict) and failure.get('reason'):
            reason = autopilot.Refusal(failure['reason'], failure.get('code') or 'send_refused')
        code = getattr(reason, 'code', 'waiting_for_approval' if reason else None)
        out.append({
            'piece_id': piece['id'], 'version_id': version['id'], 'campaign_id': piece.get('campaign_id'),
            'account_id': version.get('account_id'), 'text': pieces._effective_body(piece, version),
            'state': state, 'scheduled_at': version.get('scheduled_at'),
            'media': desk_autopilot_media.describe(piece),
            'status': status, 'via': release if status != 'waiting_for_you' else None,
            'send_at': send_time.isoformat() if status == 'will_send' else None,
            'reason': reason, 'code': code,
            'in_queue': status == 'waiting_for_you' and (
                state in pieces.APPROVABLE_FROM or state in ('blocked', 'unknown_outcome')
                or code in ('campaign_budget', 'campaign_ended', 'term_ended', post_consent.CODE)
                and state in pieces.APPROVED_STATES
                or bool(camp and (autopilot.grant(camp) or camp.get('autopilot_off'))) and at is not None
            ),
        })
    return out


def _account_send(ledger: list, budgets: dict[str, dict], camp: dict, account: dict,
                  piece: dict, version: dict, send_time: datetime, *, per_post: bool) -> str | None:
    """Project the counter and finite budget that a preceding direct send consumes."""
    cid = camp['id']
    platform = account['platform']
    cost = desk_spend_guard.post_cost(platform, pieces._effective_body(piece, version))
    if cost and desk_spend_guard.charges_campaign(camp, per_post=per_post):
        try:
            if cid not in budgets:
                budgets[cid] = desk_spend_guard.campaign_budget(cid)
            budget = budgets[cid]
        except desk_spend_guard.SpendRefused as exc:
            return autopilot.Refusal(str(exc), 'campaign_budget')
        reason = desk_spend_guard.post_budget_refusal(camp, budget, cost, what=f'posting to {platform}')
        if reason:
            return autopilot.Refusal(reason, 'campaign_budget')
        budget['remaining'] -= cost
        # The tick immediately tries a paid verification when Read allows it.
        # Reserve that projected spend only when the read would fit.
        if platform == 'x' and permission_policy.decision(
                account, 'read', purpose='read_own', capability='own_posts',
                route_id='x-oauth', account_id=account['id'], account_kind='account') is not False:
            check = desk_spend_guard.read_cost(platform, 1)
            if check <= budget['remaining'] + 1e-9:
                budget['remaining'] -= check
    term = (camp.get('term') or {}).get('index') or 1
    ledger.append({'campaign_id': cid, 'published_at': send_time.isoformat(), 'term': str(term)})
    return None


def preview(campaign_id: str, data: dict, *, now: datetime | None = None) -> dict | None:
    now = now or datetime.now(timezone.utc)
    with autopilot.send_lock:
        with desk._store_lock:
            store = desk._read_store()
        camp = store['campaigns'].get(campaign_id)
        if camp is None:
            return None
        proposed, waiting = autopilot.proposed(store, camp, data, now)
        store['campaigns'][campaign_id] = proposed
        horizon = now + WINDOW
        listed = set(waiting)
        return {
            'as_of': now.isoformat(), 'through': horizon.isoformat(), 'waiting': waiting,
            # Exactly the files switching on would agree to: the new grant's own map.
            'files': desk_autopilot_media.agreed_to(store, proposed['approved']['autopilot']['files']),
            # A waiting post can be dated past the preview, so its files are listed by id.
            'waiting_media': {v['id']: desk_autopilot_media.describe(piece)
                              for piece in (store.get('pieces') or {}).values() if piece.get('assets')
                              for v in piece.get('versions') or [] if v['id'] in listed},
            'destinations': proposed['approved']['autopilot']['destinations'],
            'confirmation': autopilot.confirmation(proposed, waiting, data.get('include_waiting', False)),
            'versions': _rows(store, now, campaign_id, horizon=horizon),
        }


def review(*, campaign_id: str | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    with autopilot.send_lock:
        with desk._store_lock:
            store = desk._read_store()
        rows = _rows(store, now, campaign_id)
        ledger = desk_post_ledger.accounted_posts(store.get('ledger') or [])
    campaigns = {}
    for camp in (store.get('campaigns') or {}).values():
        cid = camp['id']
        if campaign_id is not None and cid != campaign_id:
            continue
        view = autopilot.public_state(camp)
        if view['enabled']:
            view['weekly_count'] = autopilot.weekly_count(autopilot.campaign_rows(camp, ledger), now)
            view['per_week'] = autopilot.live_bounds(camp)['cadence'].get('per_week')
        campaigns[cid] = view
    return {'as_of': now.isoformat(), 'campaigns': campaigns, 'versions': rows}
