"""Tell the person, once, when a post needs them (MC-1301 unit 2A;
docs/desk_v1/FIRE_AND_FORGET_PLAN.md).

One notice per post version, on `mc.health_notice` (phone push and Inbox, one
per standing condition, taken down when it ends). The set is DERIVED from the
stored Desk each pass rather than hooked into every transition, so a post that
is posted, skipped, rescheduled, withdrawn, resolved or deleted simply drops out
and its notice is cleared. It only reads the Desk: nothing here sends, approves
or changes a post.

What needs a person (`_condition`):
  due      a post a person presses once: the publishing task the tick wrote
  website  a website post whose date has passed and nobody approved
  failed, held, unknown   an automatic post that did not go out
  waiting  an approved post stopped until a person acts (`desk_send_recovery`)
  review   a dated post sent back to review instead of going out

The key carries the condition and the moment it began, so a restart finds the
notice already up and a post that becomes due again is told again. What is
already outstanding the first time this ever runs gets ONE summary notice.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from mc import desk as _desk
from mc import health_notice
from mc.core import _log

PREFIX = 'desk-post:'
SUMMARY_KEY = 'desk-posts-waiting'
_DATA = 'desk_due'
TITLE_MAX = 60
# A person who just approved a by-hand post, or just edited an approved one, is
# looking at it: tell them only if it is still waiting a few minutes later.
HANDS_ON_GRACE = timedelta(minutes=5)

_PLATFORMS = {'x': 'X', 'linkedin': 'LinkedIn', 'instagram': 'Instagram', 'youtube': 'YouTube',
              'tiktok': 'TikTok', 'blog': 'your website'}


def _when(value) -> datetime | None:
    try:
        at = _desk._parse_dt(str(value))
    except (ValueError, TypeError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _condition(piece: dict, ver: dict, camp: dict | None, store: dict, now: datetime) -> tuple[str, str] | None:
    """(kind, the moment it began) when this version needs a person, else None."""
    from mc import desk_autopilot, desk_manual_task, desk_send_recovery, desk_website

    if ver.get('deleted') or piece.get('archive'):
        return None
    state = ver.get('state')
    failure = ver.get('failure') or {}
    if state in ('failed', 'held', 'unknown_outcome'):
        kind = 'unknown' if state == 'unknown_outcome' else state
        return kind, str(failure.get('at') or '')
    accounts = store.get('accounts') or {}
    scheduled = _when(ver.get('scheduled_at'))
    past = scheduled is not None and scheduled <= now
    if state in ('approved', 'scheduled'):
        record = desk_send_recovery.record(ver)
        if record and record.get('kind') in ('fix', 'stopped'):
            return 'waiting', str(record.get('for') or '')
        if state != 'approved' or not ver.get('manual'):
            return None
        if desk_autopilot.campaign_hold(camp, piece.get('campaign_id')):
            return None
        if desk_manual_task.pending(piece, ver, accounts, fresh=False) is None:
            return None
        stamp = ver.get('approved') or {}
        approved_at = _when(stamp.get('at'))
        if stamp.get('by_hand') and approved_at and now - approved_at < HANDS_ON_GRACE:
            return None
        return 'due', str(stamp.get('at') or '')
    if state == 'needs_review' and past:
        if desk_autopilot.campaign_hold(camp, piece.get('campaign_id')):
            return None
        if desk_website.is_website(accounts.get(ver.get('account_id'))):
            return 'website', str(ver.get('scheduled_at'))
        deferred = ver.get('autopilot_deferred')
        changed_at = _when(failure.get('at')) if failure.get('code') == 'changed_after_approval' else None
        if changed_at and now - changed_at < HANDS_ON_GRACE:
            return None
        if failure or deferred:
            return 'review', str(ver.get('scheduled_at'))
    return None


def _words(kind: str, piece: dict, account: dict) -> tuple[str, str]:
    title = ' '.join(str(piece.get('title') or '').split()) or 'Untitled post'
    if len(title) > TITLE_MAX:
        title = title[:TITLE_MAX - 1].rstrip() + '…'
    platform = str(account.get('platform') or '')
    where = _PLATFORMS.get(platform) or platform.replace('_', ' ').title() or 'its account'
    post = f'"{title}"'
    if kind == 'due':
        return f'Time to post on {where}', f'{post} is ready. Open it and press Post it.'
    if kind == 'website':
        return 'A website post is waiting for you', f'{post} is due, but you have not approved it. Open it and press Post it.'
    if kind == 'failed':
        return 'A post did not go out', f'{post} did not post to {where}. Open it to see why.'
    if kind == 'unknown':
        return 'Check a post', f'{post} may or may not have posted to {where}. Open it and check.'
    if kind == 'held':
        return 'A post is on hold', f'{post} was not sent to {where}. Open it to see why.'
    return 'A post is waiting for you', f'{post} has not gone out to {where}. Open it to see why.'


def _rows(store: dict, now: datetime) -> dict:
    """key -> {title, body, url, project_id} for every version that needs a person."""
    out: dict = {}
    accounts = store.get('accounts') or {}
    campaigns = store.get('campaigns') or {}
    for piece in (store.get('pieces') or {}).values():
        camp = campaigns.get(piece.get('campaign_id'))
        project_id = str((camp or piece).get('project_id') or '')
        for ver in piece.get('versions') or []:
            try:
                found = _condition(piece, ver, camp, store, now)
                if found is None:
                    continue
                kind, since = found
                title, body = _words(kind, piece, accounts.get(ver.get('account_id')) or {})
                mark = hashlib.sha256(since.encode('utf-8')).hexdigest()[:10]
                url = f'/?desk_post={ver["id"]}' + (f'&project={project_id}' if project_id else '')
                out[f'{PREFIX}{ver["id"]}:{kind}:{mark}'] = {
                    'title': title, 'body': body, 'url': url, 'project_id': project_id}
            except Exception as e:
                _log(f"[desk_due_notice] could not check version {ver.get('id')}: {type(e).__name__}: {e}",
                     flush=True)
    return out


def check(now: datetime | None = None) -> None:
    """One pass: raise what is new, clear what is over."""
    if _desk.STORE_PATH is None:
        return
    now = now or datetime.now(timezone.utc)
    with _desk._store_lock:
        # Strict: an unreadable store must not look like "everything is done" and clear the notices.
        store = _desk._read_store(strict=True)
    rows = _rows(store, now)
    data = health_notice.get_data(_DATA)
    summarised = set(data.get('summarised') or [])

    if not data.get('started'):
        if len(rows) > 1:
            told = health_notice.raise_notice(
                SUMMARY_KEY, f'{len(rows)} posts are waiting for you', 'Open the Desk to see them.',
                url='/?desk_post=all', alarm=False)
            if not told and SUMMARY_KEY not in health_notice.keys(SUMMARY_KEY):
                return                      # not delivered: the same backlog is summarised next pass
            summarised = set(rows)
        health_notice.set_data(_DATA, {'started': True, 'summarised': sorted(summarised)})

    # A summarised condition that ended is forgotten, so it is told on its own if it returns.
    summarised &= set(rows)
    for key in health_notice.keys(PREFIX):
        if key not in rows:
            health_notice.clear(key)
    if not summarised:
        health_notice.clear(SUMMARY_KEY)
    for key, row in rows.items():
        if key not in summarised:
            health_notice.raise_notice(key, row['title'], row['body'], project_id=row['project_id'],
                                       url=row['url'], alarm=False)
    health_notice.set_data(_DATA, {'started': True, 'summarised': sorted(summarised)})
