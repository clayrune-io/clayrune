"""The Desk's release decision and the human-owned campaign grant."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import NamedTuple

from mc.core import now_iso

# Same lock for an in-flight release and a change to campaign authority.
send_lock = RLock()
ACTIVE = ('draft', 'proposed', 'running')
WAITING = ('drafting', 'needs_review', 'held', 'failed', 'blocked')
GRANT_STATES = ('drafting', 'needs_review')
REVIEW_REQUIRED = 'This version was sent back or flagged for review.'
EXCLUDED = 'This version was already waiting and was left out at activation.'
TURNED_OFF = 'Autopilot was turned off.'
LIMIT_RAISED = 'A campaign limit was raised. Activate Autopilot again to use the new limits.'


class Refusal(str):
    def __new__(cls, message: str, code: str):
        result = super().__new__(cls, message)
        result.code = code
        return result

    code: str
    clears_at: datetime | None = None       # when it ends by itself (the minimum gap)


class Decision(NamedTuple):
    reason: str | None = None
    autopilot: dict | None = None


def parse_time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def grant(camp: dict | None) -> dict | None:
    approved = (camp or {}).get('approved')
    if not isinstance(approved, dict) or approved.get('by') != 'human':
        return None
    marked = approved.get('autopilot')
    return approved if isinstance(marked, dict) and marked.get('enabled') is True else None


def require_review(version: dict) -> None:
    version['autopilot_review'] = {'reason': REVIEW_REQUIRED, 'code': 'review_required'}


def new_version_needs_review(piece: dict, camp: dict | None) -> bool:
    if piece.get('autopilot_review_required'):
        return True
    versions = piece.get('versions') or []
    if any(v.get('autopilot_review') or v.get('autopilot_deferred')
           or v.get('state') in ('skipped', 'archived') for v in versions):
        return True
    # Older grants recorded exclusions only in the campaign's approval history.
    approvals = [*((camp or {}).get('approvals') or []), grant(camp)]
    ids = {v['id'] for v in versions}
    return any(ids.intersection(((approval or {}).get('autopilot') or {}).get('excluded_versions') or [])
               for approval in approvals)


def hold_drafts_for_review(piece: dict, camp: dict | None) -> None:
    """Withdraw unstamped versions when the whole post is sent back for editing."""
    if not grant(camp) or piece.get('archive'):
        return
    for version in piece.get('versions') or []:
        if version.get('state') in (*GRANT_STATES, 'planned') and not version.get('approved'):
            require_review(version)
            version.update(state='needs_review', failure=None)
            piece['updated_at'] = now_iso()


def campaign_hold(camp: dict | None, campaign_id) -> str | None:
    if not campaign_id:
        return None
    if camp is None:
        return Refusal('the campaign no longer exists', 'campaign_missing')
    state = camp.get('state')
    if state not in ACTIVE:
        from mc import desk
        label = desk._V1_STATE_OUT.get(state, state) if isinstance(state, str) else state
        return Refusal(f'the campaign is not active (it is {label})', 'campaign_held')
    return None


def campaign_rows(camp: dict, ledger: list) -> list:
    return [row for row in ledger if row.get('campaign_id') == camp.get('id')]


def weekly_count(rows: list, when: datetime) -> int:
    # A send earlier in this pass may have a receipt timestamp just after the
    # pass's reference time. It already consumed a slot.
    return sum(when - timedelta(days=7) < at for row in rows
               if (at := parse_time(row.get('published_at'))) is not None)


def _end_refusal(camp: dict, now: datetime) -> str | None:
    from mc import desk_campaign_hold as hold
    passed = hold.plan_end_passed(camp, now)
    if passed:
        return hold.Refusal(hold.ended_message(passed))
    term = camp.get('term')
    if not isinstance(term, dict):
        return None
    ends = parse_time(term.get('ends'))
    if ends is not None and now >= ends + timedelta(days=1):
        return Refusal(f"term {term.get('index') or 1} ended {str(term['ends'])[:10]}: "
                       'in Launch, choose Renew term', 'term_ended')
    return None


def cadence_refusal(camp: dict, ledger: list, now: datetime) -> str | None:
    if reason := _end_refusal(camp, now):
        return reason
    bounds = live_bounds(camp)
    cadence, end, term = bounds['cadence'], bounds['end'], bounds['term']
    if not isinstance(term, dict):
        term = {}
    rows = campaign_rows(camp, ledger)
    cap = end.get('post_cap')
    if cap is not None and len(rows) >= cap:
        return Refusal(f'the campaign has reached its post cap ({len(rows)} of {cap})', 'post_cap')
    tcap = term.get('post_cap')
    if tcap is not None:
        index = str(term.get('index') or 1)
        count = sum(str(row.get('term')) == index for row in rows)
        if count >= tcap:
            return Refusal(f'this term has reached its post cap ({count} of {tcap})', 'term_cap')
    per_week = cadence.get('per_week')
    if per_week is not None and (count := weekly_count(rows, now)) >= per_week:
        return Refusal(f'the weekly ceiling is reached ({count} of {per_week} in the last 7 days)',
                       'weekly_ceiling')
    gap = cadence.get('min_gap_h')
    if gap:
        last = max((at for row in rows if (at := parse_time(row.get('published_at'))) is not None),
                   default=None)
        if last is not None and now - last < timedelta(hours=gap):
            mins = int(((timedelta(hours=gap) - (now - last)).total_seconds() + 59) // 60)
            reason = Refusal(f'the minimum gap of {gap} h since the last post has not passed ({mins} min left)',
                             'minimum_gap')
            reason.clears_at = last + timedelta(hours=gap)
            return reason
    return None


def live_bounds(camp: dict) -> dict:
    from mc import desk
    return desk._campaign_bounds(camp)


def _account_ids(bounds: dict) -> set:
    return {account if isinstance(account, str) else account.get('channel_id')
            for account in bounds['accounts']}


def _widened(previous: dict, current: dict) -> bool:
    from mc import desk
    old_term_cap = (previous.get('term') or {}).get('post_cap')
    new_term_cap = (current.get('term') or {}).get('post_cap')
    return (desk.bounds_widen(previous, current)
            or (old_term_cap is not None and (new_term_cap is None or new_term_cap > old_term_cap)))


def _valid_grant(camp: dict, approved: dict) -> bool:
    from mc import desk
    try:
        return not desk.approval_problems(camp) and not _widened(approved['bounds'], live_bounds(camp))
    except (TypeError, ValueError, AttributeError, KeyError):
        return False


def _grant_refusal(store: dict, piece: dict, version: dict, camp: dict, approved: dict, acc: dict | None,
                   *, sending: bool) -> str | None:
    from mc import desk_already_posted, desk_autopilot_media, desk_pieces as pieces, desk_sign_in
    mark = approved['autopilot']
    state = version.get('state')
    if state not in GRANT_STATES and not (sending and state == 'sending'):
        return Refusal(REVIEW_REQUIRED, 'review_required')
    if version['id'] in mark.get('excluded_versions', []):
        return Refusal(EXCLUDED, 'excluded_at_activation')
    deferred = version.get('autopilot_deferred') or {}
    if deferred.get('activation') == approved.get('at'):
        return Refusal(deferred['reason'], deferred['code'])
    at = parse_time(version.get('scheduled_at'))
    if at is None:
        return Refusal('Choose a date and time for this version.', 'missing_time')
    activated = parse_time(approved.get('at'))
    if activated is None or at < activated:
        return Refusal('This version is dated before Autopilot was activated.', 'before_activation')
    account_id = version.get('account_id')
    if account_id not in _account_ids(live_bounds(camp)) or account_id not in _account_ids(approved['bounds']):
        return Refusal('This account is outside the Autopilot limits.', 'account_outside_grant')
    if acc is None:
        return Refusal('the account is not in the workspace any more', 'account_missing')
    if (account_id in mark.get('changed_destinations', [])
            or mark.get('destinations', {}).get(account_id) != desk_sign_in.where(acc)):
        return Refusal('Where this account posts changed after Autopilot was activated.', 'destination_changed')
    # Manual and assisted accounts need a person's Share and cannot produce an
    # unattended send.
    if acc.get('capability') in ('manual', 'assisted'):
        return Refusal('This account requires a person to post it.', 'manual_account')
    if hit := desk_already_posted.find(store, piece, version):
        return Refusal(desk_already_posted.message(hit, acc), 'already_posted')
    if reason := desk_autopilot_media.refusal(store, piece, approved, acc):
        return reason
    if not pieces._effective_body(piece, version):
        return Refusal('there is no text to publish', 'missing_text')
    if any(pieces._claim_verdict(piece, version, claim) == 'blocked' for claim in piece.get('claims') or []):
        return Refusal('This version has a claim that needs a source or decision.', 'blocked_claim')
    return None


def decide(store: dict, piece: dict, version: dict, camp: dict | None, acc: dict | None,
           now: datetime, *, attended: bool, ledger: list | None = None, sending: bool = False,
           publish_now: bool = False) -> Decision:
    """Authorization shared by actual sends, the preview and the review queue."""
    from mc import desk_accounts, desk_post_ledger, desk_release_stamp as stamp
    from mc.desk_connect import post_consent

    campaign_id = piece.get('campaign_id')
    reason = campaign_hold(camp, campaign_id)
    if reason is not None:
        return Decision(reason)
    if campaign_id and (piece.get('archive') or version.get('deleted')):
        return Decision(Refusal('This version is archived or deleted.', 'review_required'))
    scheduled = parse_time(version.get('scheduled_at'))
    send_time = max(now, scheduled) if scheduled else now
    approved = grant(camp) if campaign_id else None
    immediate = (version.get('approved') or {}).get('publish_now') is True
    if immediate and not (publish_now and attended):
        return Decision(Refusal('Publish now was interrupted. Press Publish now to try again.', 'review_required'))
    if not immediate and camp is not None and not approved and (reason := _end_refusal(camp, send_time)):
        return Decision(reason)
    unstamped = stamp.stamp_refusal(piece, version, store.get('accounts') or {})
    attribution = None
    if unstamped:
        # A changed human-approved version goes back to a person even if a
        # grant would otherwise cover its new contents.
        if not approved or camp is None or version.get('approved') or version.get('autopilot_review'):
            review = version.get('autopilot_review')
            reason = Refusal(review['reason'], review['code']) if approved and review else unstamped
            return Decision(reason)
        if not _valid_grant(camp, approved):
            return Decision(Refusal(LIMIT_RAISED, 'limits_changed'))
        reason = _grant_refusal(store, piece, version, camp, approved, acc, sending=sending)
        if reason:
            return Decision(reason)
        attribution = {'by': approved['by'], 'at': approved['at'], 'agent': approved['autopilot']['agent']}
    if approved and camp is not None and not immediate:
        if not _valid_grant(camp, approved):
            return Decision(Refusal(LIMIT_RAISED, 'limits_changed'))
        if ledger is None:
            ledger = desk_post_ledger.accounted_posts(store.get('ledger') or [])
        reason = cadence_refusal(camp, ledger, send_time)
        if reason:
            return Decision(reason)
    if acc is None:
        return Decision(Refusal('the account is not in the workspace any more', 'account_missing'))
    pub = desk_accounts.publish_state(acc)
    if not pub['ready']:
        code = 'vault_locked' if pub.get('vault_locked') else 'account_not_ready'
        return Decision(Refusal(f"{acc.get('label') or acc['id']} cannot publish: {pub['reason']}", code))
    if not attended and acc.get('capability') not in ('manual', 'assisted') and pub.get('unattended_ok') is False:
        return Decision(Refusal(
            f"the vault entry {pub['secret']} is set attended-only, so a scheduled post cannot use it: "
            'approve this version again with Approve now, or allow unattended use of the entry',
            'attended_only'))
    if approved and not immediate and (reason := post_consent.reason_for(acc)):
        return Decision(Refusal(reason, post_consent.CODE))
    return Decision(autopilot=attribution)


def _settings(data: dict, accounts: dict, now: datetime) -> tuple[list[str], dict, dict]:
    from datetime import date
    ids, per_week = data.get('accounts'), data.get('per_week')
    cap, raw_end = data.get('post_cap'), data.get('end_date')
    if (not isinstance(ids, list) or not ids or any(not isinstance(a, str) or a not in accounts for a in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('accounts must list distinct workspace account ids')
    if type(per_week) is not int or per_week < 1:
        raise ValueError('per_week must be a positive whole number')
    if cap is not None and (type(cap) is not int or cap < 1):
        raise ValueError('post_cap must be null or a positive whole number')
    try:
        end_date = date.fromisoformat(raw_end) if isinstance(raw_end, str) else None
    except ValueError:
        end_date = None
    if end_date is None or end_date.isoformat() != raw_end or end_date < now.date():
        raise ValueError('end_date must be today or later in YYYY-MM-DD format (UTC)')
    if type(data.get('include_waiting', False)) is not bool:
        raise ValueError('include_waiting must be true or false')
    return ids, {'per_week': per_week}, {'date': raw_end, 'post_cap': cap}


def due_for_grant(camp: dict | None, version: dict, now: datetime) -> bool:
    approved = grant(camp)
    if not approved or (camp or {}).get('state') not in ACTIVE or version.get('state') not in GRANT_STATES:
        return False
    if (version.get('autopilot_review')
            or version['id'] in approved['autopilot']['excluded_versions']
            or (version.get('autopilot_deferred') or {}).get('activation') == approved.get('at')):
        return False
    at = parse_time(version.get('scheduled_at'))
    return at is not None and at <= now


def return_due_to_review(piece_id: str, version_id: str, reason: str, now: datetime) -> str | None:
    from mc import desk

    with desk._store_lock:
        store = desk._read_store()
        piece = store['pieces'].get(piece_id) or {}
        camp = store['campaigns'].get(piece.get('campaign_id'))
        version = next((v for v in piece.get('versions') or [] if v['id'] == version_id), None)
        approved = grant(camp)
        if approved is None or version is None or not due_for_grant(camp, version, now):
            return None
        account = store['accounts'].get(version.get('account_id'))
        current = decide(store, piece, version, camp, account, now, attended=False).reason
        if current != reason:
            return None
        version['state'] = 'needs_review'
        version['autopilot_deferred'] = {'activation': approved['at'], 'reason': reason,
                                         'code': getattr(reason, 'code', 'waiting_for_approval')}
        piece['updated_at'] = now.isoformat()
        desk._write_store(store)
        return 'needs_review'


def proposed(store: dict, camp: dict, data: dict, now: datetime) -> tuple[dict, list]:
    """Build a prospective approval on a copy. Only Activate persists it."""
    from mc import desk, desk_sign_in

    if (why := campaign_hold(camp, camp['id'])) and camp.get('state') != 'paused':
        raise desk.ApprovalRefused(why)
    accounts = store.get('accounts') or {}
    ids, cadence, end = _settings(data, accounts, now)
    project = (store.get('presences') or {}).get(camp.get('project_id')) or {}
    agent = project.get('desk_agent')
    if not isinstance(agent, str) or not agent or data.get('agent') != agent:
        raise desk.ApprovalRefused('The Desk agent changed or is missing. Pick it again before activating.')
    trial = deepcopy(camp)
    plan = trial.get('plan') or {}
    trial['plan'] = {**plan, 'accounts': ids, 'cadence': {**(plan.get('cadence') or {}), **cadence}, 'end': end}
    bounds = live_bounds(trial)
    trial['approval'] = {'bounds': bounds, 'bounds_hash': desk.compute_bounds_hash(bounds)}
    waiting = [v['id'] for piece in (store.get('pieces') or {}).values()
               if piece.get('campaign_id') == camp['id'] and not piece.get('archive')
               for v in piece.get('versions') or [] if v.get('state') in WAITING and not v.get('deleted')]
    approval = desk._approval_snapshot(trial, by='human', at=now.isoformat())
    from mc import desk_autopilot_media
    included = waiting if data.get('include_waiting') else []
    approval['autopilot'] = {'enabled': True, 'agent': agent,
                             'destinations': {aid: desk_sign_in.where(accounts[aid]) for aid in ids},
                             'excluded_versions': [] if data.get('include_waiting') else waiting,
                             # Its presence says this grant covers pictures and video.
                             'files': desk_autopilot_media.at_activation(store, camp['id'], included)}
    trial['approved'] = approval
    trial.pop('autopilot_off', None)
    return trial, waiting


def activate(campaign_id: str, data: dict, *, now: datetime | None = None) -> dict | None:
    from mc import desk

    with send_lock, desk._store_lock:
        store = desk._read_store()
        camp = store['campaigns'].get(campaign_id)
        if camp is None:
            return None
        if grant(camp):
            raise desk.ApprovalRefused('Turn Autopilot off before activating it again.')
        trial, waiting = proposed(store, camp, data, now or datetime.now(timezone.utc))
        if data.get('confirmation') != confirmation(trial, waiting, data.get('include_waiting', False)):
            raise desk.ApprovalRefused('The Autopilot preview changed. Preview the settings again before activating.')
        trial['approvals'] = list(trial.get('approvals') or []) + [trial['approved']]
        trial['updated_at'] = trial['approved']['at']
        store['campaigns'][campaign_id] = trial
        desk._write_store(store)
        return trial


def confirmation(trial: dict, waiting: list, include_waiting: bool) -> str:
    """Bind the confirmation to the choices shown, including account identity."""
    from mc.desk_release_stamp import digest
    approved = trial['approved']
    mark = approved['autopilot']
    return digest({'bounds': approved['bounds'], 'agent': mark['agent'], 'destinations': mark['destinations'],
                   'include_waiting': include_waiting, 'waiting': sorted(waiting) if include_waiting else [],
                   'files': mark['files']})


def stop_in_store(camp: dict, reason: str, code: str) -> None:
    approved = grant(camp)
    if approved:
        camp['approved'] = {key: val for key, val in approved.items() if key != 'autopilot'}
        camp['autopilot_off'] = {'reason': reason, 'code': code, 'at': now_iso()}
        camp['updated_at'] = camp['autopilot_off']['at']


def turn_off(campaign_id: str) -> dict | None:
    from mc import desk

    with send_lock, desk._store_lock:
        store = desk._read_store()
        camp = store['campaigns'].get(campaign_id)
        if grant(camp):
            stop_in_store(camp, TURNED_OFF, 'turned_off')
            desk._write_store(store)
        return camp


def limits_saved(camp: dict, previous: dict, current: dict, previous_project) -> None:
    if not grant(camp):
        return
    if previous_project != camp.get('project_id') or _widened(previous, current):
        stop_in_store(camp, LIMIT_RAISED, 'limits_changed')


def destination_changed(store: dict, account_id: str) -> None:
    for camp in store['campaigns'].values():
        approved = grant(camp)
        if not approved:
            continue
        mark = approved['autopilot']
        changed = mark.get('changed_destinations') or []
        if account_id in mark['destinations'] and account_id not in changed:
            # The original approval in approvals[] remains an audit snapshot.
            camp['approved'] = {**approved, 'autopilot': {**mark, 'changed_destinations': [*changed, account_id]}}


def log_send(store: dict, row: dict) -> None:
    cid = row['campaign_id']
    camp = store['campaigns'].get(cid)
    if camp is None:
        camp = (store.get('campaign_trash', {}).get(cid) or {}).get('campaign')
    if camp is not None:
        mark = row['autopilot']
        camp.setdefault('autopilot_log', []).append({
            'at': row['published_at'], 'kind': 'autopilot_send', 'publish_id': row.get('publish_id'),
            'autopilot': mark, 'text': f"Autopilot sent a post. Activated by {mark['by']} at {mark['at']}.",
        })


def project_log(camp: dict) -> None:
    events = camp.pop('autopilot_log', [])
    if 'log' not in camp and not events:
        return
    entries = [entry for entry in (camp.get('log') or []) if isinstance(entry, dict)
               and entry.get('kind') != 'autopilot_send' and 'autopilot' not in entry]
    camp['log'] = sorted(entries + events, key=lambda entry: entry.get('at') or '')


def public_state(camp: dict) -> dict:
    approved = grant(camp)
    if not approved:
        return {'enabled': False, 'off': camp.get('autopilot_off')}
    mark = approved['autopilot']
    return {'enabled': True, 'by': approved['by'], 'at': approved['at'], 'agent': mark['agent'],
            'media': isinstance(mark.get('files'), dict)}
