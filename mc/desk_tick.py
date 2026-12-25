"""The Desk publish tick (MC-1021 R1-W S7; docs/desk_v1/R1W_WIRING_PLAN.md §4).

The tick sends a due version only when the Desk release predicate allows it.
Without Autopilot, the human's per-post stamp must still cover the text,
account, destination, time, campaign and media. A marked campaign can also
release a version covered by its grant. Campaign holds, account readiness,
unattended vault access and cadence are checked by `desk_autopilot.decide`.

`approve_and_send` handles an attended Approve now. `run_once` runs the
unattended pass for scheduled stamps and dated Autopilot versions. An invalid
human stamp is withdrawn by `desk_withdrawal`. The tick records other
refusals so the version stays visible for review.

EXACTLY ONCE. The publisher keys its receipt on `version.id`, and the
`approved|scheduled -> sending` write is a compare-and-set, so two passes (or a
pass and a click) racing for one version cannot both send. A `sending` version
found at the start of a pass is one a crashed process left behind: if the
publisher has its receipt the version is completed from it, otherwise it becomes
`unknown_outcome` ("may have posted") and is NEVER sent again by the tick.

AFTER A SEND: receipt -> `submitted`, one row in the story ledger
(`desk.record_published`, with the piece/format/account/term/cost the retro
groups by), then `verify_post`; `verified_published` only when the platform
confirms the post. A platform that cannot be asked (LinkedIn) stays `submitted`.

MANUAL ACCOUNTS (a blog, or any account marked manual, or `assisted`) are never called: the
version gets a publishing task (copy text, plus an X share-intent link where
the platform has one; standing position 2026-09-23) and waits for the human to
say they posted it (`report_posted`).

SAFETY: `start()` refuses to run unless the Desk store and the receipts file are
wired, and nothing in `mc/` calls it except `server.py`'s boot. Tests call
`run_once` / `approve_and_send` directly against a temp store with the
transport patched; importing this module starts nothing.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import cast

from mc import desk as _desk
from mc import desk_manual_task
from mc import desk_release_stamp as _stamp
from mc import desk_send_recovery as _recovery
from mc import desk_autopilot as _autopilot
from mc import desk_autopilot_media as _autopilot_media
from mc.desk_autopilot import cadence_refusal as _cadence_refusal  # existing test and caller import
from mc import desk_pieces as _pieces
from mc import desk_post_ledger as _post_ledger
from mc import desk_publish as _publish
from mc import desk_spend_guard as _spend
from mc import desk_withdrawal as _withdrawal
from mc import desk_website as _website
from mc import desk_website_release as _website_release
from mc.core import _log, now_iso

TICK_SECONDS = 60

# What a post costs to send, recorded on its ledger row (`cost`) so the retro and
# the budget see it. X: $0.015 a post, $0.20 when the post carries a link
# (docs/SOCIAL_WORKSPACE_FIELD_SCAN.md, Feb 2026 pricing). LinkedIn's API is free.
X_POST_COST = _spend.X_POST_COST
X_LINK_POST_COST = _spend.X_LINK_POST_COST

# How many ticks may try to verify one submitted post before giving up (each X
# attempt is a paid read), and how long after posting a verification is still tried.
VERIFY_MAX_ATTEMPTS = 5
VERIFY_WINDOW = timedelta(hours=6)

# Serialises "check, send, record" for every version in this process. Held across
# the network call on purpose: the cadence checks read the ledger the previous
# send just wrote, so two sends overlapping could both pass a ceiling of one.
_send_lock = _autopilot.send_lock

_stop = threading.Event()
_thread: threading.Thread | None = None


# -- small helpers -------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse(s) -> datetime | None:
    try:
        return _aware(_desk._parse_dt(str(s)))
    except (ValueError, TypeError):
        return None


def _failure(reason: str, now: datetime | None = None, code: str | None = None) -> dict:
    out = {'reason': reason, 'at': (now or _now()).isoformat()}
    if code:
        out['code'] = code      # MC-1114: lets the review card link to the fix (e.g. 'post_permission')
    return out


def _snapshot(piece_id: str, version_id: str):
    """(store, piece, version, campaign, account) read once, or None for any
    that is missing. A copy of the store: nothing here mutates it."""
    with _desk._store_lock:
        store = _desk._read_store()
    piece = (store.get('pieces') or {}).get(piece_id)
    if not piece:
        return None
    ver = next((v for v in piece.get('versions') or [] if v.get('id') == version_id), None)
    if not ver:
        return None
    camp = (store.get('campaigns') or {}).get(piece.get('campaign_id'))
    acc = (store.get('accounts') or {}).get(ver.get('account_id'))
    return store, piece, ver, camp, acc


def _project_of(piece: dict, camp: dict | None) -> str | None:
    return (camp if camp is not None else piece).get('project_id')


def _releasable(piece: dict, camp: dict | None, acc: dict | None) -> bool:
    """The account is there, and so is the campaign when the post names one."""
    return acc is not None and (camp is not None or not piece.get('campaign_id'))


# -- the ordered checks ----------------------------------------------------------

def _refusal(store: dict, piece: dict, ver: dict, camp: dict | None, acc: dict | None,
             now: datetime, *, attended: bool, publish_now: bool = False) -> str | None:
    return _autopilot.decide(store, piece, ver, camp, acc, now, attended=attended, publish_now=publish_now).reason


# -- sending one version ---------------------------------------------------------------

def _complete_from_receipt(piece, ver, camp, acc, receipt, *, attended: bool, now: datetime) -> str:
    """`sending` -> `submitted` with a receipt in hand, the ledger row, then one
    verification attempt. Returns the version's resulting state."""
    if 'ledger_pending' not in receipt:
        _post_ledger.stage_legacy(receipt, _post_ledger.fields(piece, ver, camp, acc))
    if ver['id'] in _post_ledger.unwritten_receipt_ids():
        # The next tick repairs the receipt before it recovers sending versions.
        # A restart before repair must still recover this version as unknown.
        return 'sending'
    public_receipt = {k: v for k, v in receipt.items() if k != 'ledger_pending'}
    sub = _pieces.transition_version(piece['id'], ver['id'], to='submitted', expect='sending',
                                     receipt=public_receipt, failure=None)
    if sub is None:
        return ver.get('state') or ''
    if receipt.get('ledger_pending'):
        _post_ledger.repair(receipt)
    return _verify(piece, ver, camp, acc, attended=attended, now=now)


def _verify(piece, ver, camp, acc, *, attended: bool, now: datetime) -> str:
    """One verification attempt for a `submitted` version. Never raises."""
    snap = _snapshot(piece['id'], ver['id'])
    cur = (snap[2] if snap else ver)
    receipt = dict(cur.get('receipt') or {})
    if cur.get('state') != 'submitted' or receipt.get('verify') in ('unsupported', 'unconfirmed'):
        return cur.get('state') or ''
    try:
        ok = bool(receipt.get('verified_at')) if receipt.get('website_title') else _publish.verify_post(
                                  acc.get('platform'), cast(str, receipt.get('post_id')), consumer='desk_tick',
                                  project_id=_project_of(piece, camp), unattended=not attended,
                                  account_id=acc.get('id'), campaign_id=(camp or {}).get('id'),
                                  per_post=(cur.get('approved') or {}).get('by') == 'human')
    except _publish.ReadConsentDenied as e:
        # Refused before any token or GET: not an attempt, never `unconfirmed`,
        # so granting Read later verifies on the next pass.
        receipt['verify_error'] = str(e)[:300]
        _write_receipt(piece['id'], ver['id'], receipt)
        return 'submitted'
    except _publish.PublishError as e:
        receipt['verify_attempts'] = int(receipt.get('verify_attempts') or 0) + 1
        receipt['verify_error'] = str(e)[:300]
        if receipt['verify_attempts'] >= VERIFY_MAX_ATTEMPTS:
            receipt['verify'] = 'unconfirmed'
        _write_receipt(piece['id'], ver['id'], receipt)
        return 'submitted'
    if ok is None:
        receipt['verify'] = 'unsupported'
        _write_receipt(piece['id'], ver['id'], receipt)
        return 'submitted'
    if ok:
        receipt.pop('verify_error', None)
        receipt['verified_at'] = now.isoformat()
        out = _pieces.transition_version(piece['id'], ver['id'], to='verified_published',
                                         expect='submitted', receipt=receipt)
        return 'verified_published' if out else 'submitted'
    receipt['verify_attempts'] = int(receipt.get('verify_attempts') or 0) + 1
    receipt['verify_error'] = 'the platform does not show this post'
    if receipt['verify_attempts'] >= VERIFY_MAX_ATTEMPTS:
        receipt['verify'] = 'unconfirmed'
    _write_receipt(piece['id'], ver['id'], receipt)
    return 'submitted'


def _write_receipt(piece_id: str, version_id: str, receipt: dict) -> None:
    """Update the receipt on a `submitted` version without changing its state."""
    with _desk._store_lock:
        store = _desk._read_store()
        piece = (store.get('pieces') or {}).get(piece_id)
        ver = next((v for v in (piece or {}).get('versions') or [] if v.get('id') == version_id), None)
        if ver is None or ver.get('state') != 'submitted':
            return
        if ver.get('receipt') == receipt:
            return
        ver['receipt'] = receipt
        _desk._write_store(store)


def _process(piece_id: str, version_id: str, *, attended: bool, now: datetime, publish_now: bool = False) -> str | None:
    """Take one `approved`/`scheduled` version through the checks and, if it
    clears them, out. Caller holds `_send_lock`. Returns the state this call moved
    it to, or None when it did nothing (not eligible, or another caller got there
    first), so a pass never reports a send it did not make."""
    snap = _snapshot(piece_id, version_id)
    if snap is None:
        return None
    store, piece, ver, camp, acc = snap
    state = ver.get('state')
    per_post = state in _pieces.APPROVED_STATES
    if not per_post and not _autopilot.due_for_grant(camp, ver, now):
        return None
    if _withdrawal.withdraw_stale(piece_id, version_id):    # changed since approval: To review, not held
        return 'needs_review'
    if per_post and _recovery.waiting(piece, ver, camp, acc, now):
        return None
    if not attended and _website.is_website(acc) and _website_release.busy(acc):
        return None                      # one post at a time per site: the next pass tries again

    # An Autopilot release pins the files it saw; the publisher sends those or nothing.
    # Read before the release check, so that check sees the same bytes.
    granted = None if per_post else _autopilot.grant(camp)
    pinned = {'autopilot_files': _autopilot_media.release_binding(piece, granted)} if granted else {}
    reason = _refusal(store, piece, ver, camp, acc, now, attended=attended, publish_now=publish_now)
    if reason:
        if not per_post:
            return _autopilot.return_due_to_review(piece_id, version_id, reason, now)
        if _recovery.on_refusal(piece, ver, acc, reason):     # keeps the approval: a person can clear this
            return None
        held = _pieces.transition_version(piece_id, version_id, to='held', expect=('approved', 'scheduled'),
                                          failure=_failure(reason, now, getattr(reason, 'code', None)))
        if held:
            _log(f'[desk_tick] held version {version_id}: {reason}')
        return 'held' if held else None
    assert acc is not None
    body = _pieces._effective_body(piece, ver)

    if acc.get('capability') in ('manual', 'assisted') or (ver.get('approved') or {}).get('by_hand'):
        if ver.get('manual'):
            return None                  # the task exists; waiting for the person
        out = _pieces.transition_version(piece_id, version_id, to='approved', expect=('approved', 'scheduled'),
                                         manual=desk_manual_task.build(acc, piece, body, now.isoformat()))
        return 'approved' if out else None

    if _pieces.transition_version(piece_id, version_id, to='sending', expect=state,
                                  failure=None, now=now, attended=attended, **pinned) is None:
        return None
    if _website.is_website(acc):
        return _website_release.start(piece, ver, camp, acc, body, attended=attended, publish_now=publish_now)
    item = {'id': version_id, 'platform': acc.get('platform'), 'body': body, 'campaign_id': piece.get('campaign_id'),
            'organization_id': acc.get('organization_id') or '', 'account_id': acc.get('id')}
    try:
        receipt = _publish.publish(item, consumer='desk_tick' if not attended else 'desk_approve',
                                   project_id=_project_of(piece, camp), unattended=not attended,
                                   ledger_context=_post_ledger.fields(piece, ver, camp, acc), now=now,
                                   publish_now=publish_now)
    except _publish.PublishError as e:
        if getattr(e, 'maybe_posted', False):
            _pieces.transition_version(piece_id, version_id, to='unknown_outcome', expect='sending',
                                       failure=_failure(str(e), now))
            _log(f'[desk_tick] version {version_id} has an unknown outcome: {e}')
            return 'unknown_outcome'
        if per_post and _recovery.on_failure(piece_id, version_id, state, e, acc, now):
            return None
        _pieces.transition_version(piece_id, version_id, to='failed', expect='sending',
                                   failure=_failure(str(e), now, getattr(e, 'code', None)))
        _log(f'[desk_tick] version {version_id} failed: {e}')
        return 'failed'
    except Exception as e:
        # Anything unexpected after `sending` was written: the request may or may
        # not have left, so it is an unknown outcome, never a quiet retry.
        _pieces.transition_version(piece_id, version_id, to='unknown_outcome', expect='sending',
                                   failure=_failure(f'unexpected error while sending: {e}', now))
        _log(f'[desk_tick] version {version_id} errored while sending: {e}', level='error')
        return 'unknown_outcome'
    return _complete_from_receipt(piece, ver, camp, acc, receipt, attended=attended, now=now)


def _recover_sending(piece_id: str, version_id: str, *, now: datetime) -> str:
    """A version left in `sending` by a process that died mid-send. Caller holds
    `_send_lock`, so no live send can be in flight."""
    snap = _snapshot(piece_id, version_id)
    if snap is None or snap[2].get('state') != 'sending':
        return 'gone'
    _, piece, ver, camp, acc = snap
    receipt = _publish.get_receipt(version_id)
    if receipt and _releasable(piece, camp, acc):
        return _complete_from_receipt(piece, ver, camp, acc, receipt, attended=False, now=now)
    if version_id in _post_ledger.unwritten_receipt_ids():
        return 'sending'  # This process has the receipt and will retry saving it.
    if _website.is_website(acc):
        _pieces.transition_version(piece_id, version_id, to='failed', expect='sending',
                                   failure=_failure('The website release was interrupted. Check the publishing worktree, then continue publishing.', now, 'website'))
        return 'failed'
    _pieces.transition_version(piece_id, version_id, to='unknown_outcome', expect='sending',
                               failure=_failure('the server stopped while this was sending and no receipt '
                                                'was saved: the post MAY have gone out. Check the account '
                                                'before posting it again.', now))
    return 'unknown_outcome'


# -- entry points ------------------------------------------------------------------

def approve_and_send(piece_id: str, version_id: str, *, scheduled_at: object = ..., by: str = 'human',
                     now: datetime | None = None, shown: str | None = None, by_hand: bool = False) -> dict:
    """The human's Approve click: approve (M19), and when no future time was
    given, send it straight away as an ATTENDED caller. Returns the v1 piece.
    Raises PieceError exactly as `approve_version` does."""
    now = now or _now()
    with _send_lock:
        before = _snapshot(piece_id, version_id)
        if before and _website.is_website(before[4]) and by_hand:
            raise _pieces.PieceError('Use Publish now to release this website post.', 409, code='website')
        out = _pieces.approve_version(piece_id, version_id, scheduled_at=scheduled_at, by=by, now=now,
                                      shown=shown, publish_now=scheduled_at is None, by_hand=by_hand)
        snap = _snapshot(piece_id, version_id)
        if snap and snap[2].get('state') == 'approved' and not snap[2].get('manual'):
            _process(piece_id, version_id, attended=True, now=now, publish_now=scheduled_at is None)
            return _pieces.get_piece(piece_id)
        return out


def report_posted(piece_id: str, version_id: str, *, url: str | None = None) -> dict:
    """The person says they posted a manual version (or checked an
    `unknown_outcome` one and found it live). A statement, not a post: the ledger
    row carries `url` only if they gave one. Raises PieceError."""
    if url is not None and not (isinstance(url, str) and re.match(r'^https?://\S+$', url.strip())):
        raise _pieces.PieceError('the link must be an http(s) address, or left blank')
    url = (url or '').strip() or None
    with _send_lock:
        snap = _snapshot(piece_id, version_id)
        if snap is None:
            raise _pieces.PieceError('version not found', 404)
        store, piece, ver, camp, acc = snap
        if _website.is_website(acc):
            raise _pieces.PieceError('A website post is confirmed by checking its live page.', 409)
        state = ver.get('state')
        if state == 'unknown_outcome':
            from mc import desk_not_posted
            if desk_not_posted.recorded(piece_id, version_id):
                raise _pieces.PieceError('This version was already marked as not posted.', 409)
        if state == 'submitted' and (ver.get('receipt') or {}).get('post_id'):
            # This accepted send already has a ledger row. Confirm its receipt
            # without booking a second post or consuming the budget again.
            receipt = {**ver['receipt'], 'reported': True, 'confirmed_at': _now().isoformat()}
            confirmed = _pieces.transition_version(piece_id, version_id, to='you_reported',
                                                   expect='submitted', receipt=receipt)
            if confirmed is None:
                raise _pieces.PieceError('This post changed while confirming it. Reload the post.', 409)
            return _pieces.get_piece(piece_id)
        if not piece.get('campaign_id') and state in _pieces.APPROVED_STATES:
            unstamped = _stamp.stamp_refusal(piece, ver, store.get('accounts') or {})
            if unstamped:
                raise _pieces.PieceError(unstamped, 409)
        if state not in ('approved', 'scheduled', 'unknown_outcome') or (
                state in ('approved', 'scheduled')
                and not desk_manual_task.pending(piece, ver, store.get('accounts') or {}, fresh=False)):
            raise _pieces.PieceError(
                f'this version is {state}: only a publishing task you were handed, or an unknown outcome, '
                'can be marked as posted by you', 409)
        now = _now()
        post_id = None
        if state == 'unknown_outcome' and (acc or {}).get('platform') == 'x':
            match = re.fullmatch(r'https://(?:www\.)?(?:x|twitter)\.com/(?:[A-Za-z0-9_]{1,15}|i/web)/status/([0-9]+)(?:[/?#][^\s]*)?',
                                 url or '', flags=re.IGNORECASE)
            if not match:
                raise _pieces.PieceError('Paste the live X post link to confirm publication.', 400)
            post_id = match.group(1)
        receipt = {'post_id': post_id, 'permalink': url, 'posted_at': now.isoformat(), 'reported': True}
        out = _pieces.transition_version(piece_id, version_id, to='you_reported',
                                         expect=('approved', 'scheduled', 'unknown_outcome'),
                                         receipt=receipt, failure=None)
        if out is None:
            raise _pieces.PieceError('this version changed while you were marking it: reload and try again', 409)
        if acc is not None and _releasable(piece, camp, acc):
            body = _pieces._effective_body(piece, ver)
            cost = 0.0                       # a post a person made by hand cost the platform nothing
            if state == 'unknown_outcome':
                # The send may have posted, so it is spent: what the hold kept, or the
                # price of the post when nothing was held (a per-post approval with no
                # budget set still costs the project).
                held_amount = _publish.peek_unresolved(version_id)
                cost = held_amount if held_amount is not None else _spend.post_cost(acc.get('platform') or '', body)
            try:
                context = _post_ledger.fields(piece, ver, camp, acc)
                _desk.record_published(
                    platform=acc.get('platform'), body=body, url=url,
                    published_at=receipt['posted_at'], cost=cost, **context)
            except Exception as e:
                # The hold stays: releasing it with no ledger row would undercount the spend.
                _log(f'[desk_tick] ledger row for reported version {version_id} failed, its spend hold '
                     f'(${cost:.3f}) is kept: {e}', level='error')
                return _pieces.get_piece(piece_id)
        _publish.settle_unresolved(version_id)          # the row is written: give back the hold
        return _pieces.get_piece(piece_id)


def _due_candidates(store: dict, now: datetime) -> tuple[list, list, list]:
    """(to send, left in `sending`, `submitted` awaiting verification) as
    (piece_id, version_id) pairs, from one read of the store."""
    send, stale, verify = [], [], []
    for piece in (store.get('pieces') or {}).values():
        camp = (store.get('campaigns') or {}).get(piece.get('campaign_id'))
        for ver in piece.get('versions') or []:
            state = ver.get('state')
            key = (piece['id'], ver['id'])
            if state == 'scheduled':
                at = _parse(ver.get('scheduled_at'))
                if at is not None and at <= now:
                    send.append((at, (ver.get('approved') or {}).get('at') or '', key))
            elif state == 'approved' and not ver.get('manual'):
                send.append((now, (ver.get('approved') or {}).get('at') or '', key))
            elif _autopilot.due_for_grant(camp, ver, now):
                send.append((_parse(ver.get('scheduled_at')), '', key))
            elif state == 'sending':
                stale.append(key)
            elif state == 'submitted':
                receipt = ver.get('receipt') or {}
                posted = _parse(receipt.get('posted_at'))
                if (receipt.get('verify') not in ('unsupported', 'unconfirmed')
                        and posted is not None and now - posted <= VERIFY_WINDOW):
                    verify.append(key)
    send.sort(key=lambda t: (t[0], t[1]))
    return [k for _, _, k in send], stale, verify


def run_once(now: datetime | None = None) -> dict:
    """One background pass. Returns `{sent, held, failed, unknown, recovered,
    verified, manual, errors}` as lists of version ids, for the log and for tests.
    Never raises: a failure on one version is logged and the pass goes on."""
    now = _aware(now) if now else _now()
    result: dict = {'sent': [], 'held': [], 'failed': [], 'unknown': [], 'recovered': [],
                    'verified': [], 'manual': [], 'withdrawn': [], 'errors': []}
    try:
        with _send_lock:
            _post_ledger.repair_pending()
        with _desk._store_lock:
            store = _desk._read_store()
        send, stale, verify = _due_candidates(store, now)
    except Exception as e:
        _log(f'[desk_tick] could not read the Desk store: {e}', level='error')
        result['errors'].append(str(e))
        return result

    try:
        with _send_lock:
            result['withdrawn'] += _withdrawal.sweep(store)
    except Exception as e:
        _log(f'[desk_tick] checking approvals failed: {e}', level='error')
        result['errors'].append(str(e))
    for pid, vid in stale:
        try:
            with _send_lock:
                if _website_release.in_flight(pid, vid):
                    continue
                out = _recover_sending(pid, vid, now=now)
            result['recovered'].append((vid, out))
        except Exception as e:
            _log(f'[desk_tick] recovery of {vid} failed: {e}', level='error')
            result['errors'].append(f'{vid}: {e}')
    for pid, vid in send:
        try:
            with _send_lock:
                out = _process(pid, vid, attended=False, now=now)
        except Exception as e:
            _log(f'[desk_tick] processing {vid} failed: {e}', level='error')
            result['errors'].append(f'{vid}: {e}')
            continue
        bucket = {'submitted': 'sent', 'verified_published': 'sent', 'held': 'held', 'failed': 'failed',
                  'needs_review': 'withdrawn',
                  'unknown_outcome': 'unknown', 'approved': 'manual', 'scheduled': 'manual'}.get(out or '')
        if bucket:
            result[bucket].append(vid)
    for pid, vid in verify:
        try:
            with _send_lock:
                snap = _snapshot(pid, vid)
                if snap is None or snap[2].get('state') != 'submitted' or not _releasable(snap[1], snap[3], snap[4]):
                    continue
                out = _verify(snap[1], snap[2], snap[3], cast(dict, snap[4]), attended=False, now=now)
            if out == 'verified_published':
                result['verified'].append(vid)
        except Exception as e:
            _log(f'[desk_tick] verifying {vid} failed: {e}', level='error')
            result['errors'].append(f'{vid}: {e}')
    return result


# -- the server thread -----------------------------------------------------------------

def _loop(interval_s: float, enabled) -> None:
    while not _stop.wait(interval_s):
        try:
            if enabled():
                out = run_once()
                if any(out[k] for k in ('sent', 'held', 'failed', 'unknown', 'recovered', 'manual',
                                        'withdrawn', 'errors')):
                    _log(f"[desk_tick] pass: " + json.dumps({k: v for k, v in out.items() if v}, default=str))
        except Exception as e:
            _log(f'[desk_tick] pass crashed: {e}', level='error')


def start(*, interval_s: float = TICK_SECONDS, enabled=lambda: True) -> threading.Thread | None:
    """Start the background thread (server process only; `server.py` boot). Refuses
    to start, with a log line, unless the Desk store and the publisher's receipts
    file are both wired: a tick without durable idempotency could double post.
    `enabled` is read before every pass, so a config flip needs no restart."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return _thread
    if _desk.STORE_PATH is None or _publish.RECEIPTS_PATH is None:
        _log('[desk_tick] not started: the Desk store or the receipts file is not wired')
        return None
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(interval_s, enabled), name='desk-tick', daemon=True)
    _thread.start()
    return _thread


def stop(timeout: float = 5.0) -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None
