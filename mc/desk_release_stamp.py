"""The release stamp (gate G1): what a person's approval covers.

"What was shown" is six things: the effective text, the account, where that
account posts (`desk_sign_in.where`), the scheduled time, the campaign, and the
media (ordered attachment ids with each file's content hash). `shown_parts` is
the one place that is built. The list sends its
`digest`, the approve routes refuse unless the stored version still matches it,
the stamp records it, and everything that sends compares the stored version with
the stamp.

A version may be scheduled, sent or filled in only while it carries a stamp
written by the passcode approve routes: by a human, covering what the version is
now. A post with no campaign needs that to be marked posted too. A post with a
campaign also has to pass the campaign checks (`desk_tick._refusal`). A post
with no campaign has this stamp and the account checks, and nothing else.

A stamp written before the media were covered has no `shown`. It is never
rewritten: with attachments it no longer releases anything, without them it
still covers the same text on the same account. Where that account posted was
not recorded then, so there is nothing to compare it with.
"""
from __future__ import annotations

import hashlib
import json
from datetime import timezone

from mc import desk as _desk
from mc import desk_pieces as _pieces
from mc import desk_sign_in as _sign_in
from mc.core import _log

NOT_APPROVED = 'there is no human approval on this version'
APPROVE_AGAIN_FOR_MEDIA = ('approved before pictures and video were part of approval; '
                           'approve it again')
SIGN_IN_CHANGED = 'this account now signs in as something else; approve the post again'
# Reasons that already tell the person to approve again.
SAYS_APPROVE_AGAIN = (APPROVE_AGAIN_FOR_MEDIA, SIGN_IN_CHANGED)
UNREADABLE = 'unreadable'


def _changed(what: str) -> str:
    return f'the {what} was changed after this version was approved'


MEDIA_CHANGED = _changed('picture or video')
TIME_CHANGED = _changed('time')
CAMPAIGN_CHANGED = _changed('campaign')

# path -> ((size, mtime_ns), sha). Only the list and the minute sweep read it;
# an approval and a send hash the file again.
_hashes: dict[str, tuple[tuple[int, int], str]] = {}


def _file_sha(rel, fresh: bool) -> str:
    try:
        real = _pieces._resolve_under_uploads(rel)
        stat = real.stat()
        key = (stat.st_size, stat.st_mtime_ns)
        hit = _hashes.get(str(real))
        if not fresh and hit and hit[0] == key:
            return hit[1]
        digester = hashlib.sha256()
        with open(real, 'rb') as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b''):
                digester.update(chunk)
    except (OSError, _pieces.PieceError) as e:
        _log(f'[desk_release_stamp] reading attachment {rel!r} failed: {e}', flush=True)
        return UNREADABLE
    sha = digester.hexdigest()
    _hashes[str(real)] = (key, sha)
    return sha


def instant(value) -> str | None:
    """One spelling per moment, so restating a time is not a change."""
    if not value:
        return None
    try:
        when = _desk._parse_dt(str(value))
    except (ValueError, TypeError):
        return str(value)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc).isoformat()


def shown_parts(piece: dict, ver: dict, accounts: dict, *, fresh: bool = False) -> dict:
    """`accounts` is the store's account map."""
    sign_in = _sign_in.where(accounts.get(ver.get('account_id')))
    return {
        'text': _pieces._body_sha(_pieces._effective_body(piece, ver)),
        'account': ver.get('account_id'),
        'sign_in': sign_in,
        **({'title': piece.get('title')} if sign_in and 'website' in sign_in else {}),
        'time': instant(ver.get('scheduled_at')),
        'campaign': piece.get('campaign_id') or None,
        'media': [[a.get('id'), _file_sha(a.get('path'), fresh)] for a in piece.get('assets') or []],
    }


def digest(parts: dict | list) -> str:
    packed = json.dumps(parts, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(packed.encode('utf-8')).hexdigest()[:32]


def destination_key(parts: dict) -> str:
    """The review may refresh its digest only while the destination and title match."""
    return digest([parts['sign_in'], parts['title']] if 'title' in parts else [parts['sign_in']])


def make_stamp(parts: dict, *, by: str, at: str) -> dict:
    return {'at': at, 'by': by, 'account_id': parts['account'], 'body_sha': parts['text'],
            'shown': parts, 'digest': digest(parts)}


def stamp_refusal(piece: dict, ver: dict, accounts: dict, *, fresh: bool = True) -> str | None:
    """Why the stamp on this version does not cover it as it stands, or None."""
    stamp = ver.get('approved')
    if not isinstance(stamp, dict) or stamp.get('by') != 'human':
        return NOT_APPROVED
    if stamp.get('account_id') != ver.get('account_id'):
        return _changed('account')
    if stamp.get('body_sha') != _pieces._body_sha(_pieces._effective_body(piece, ver)):
        return _changed('text')
    shown = stamp.get('shown')
    if shown is None:
        return APPROVE_AGAIN_FOR_MEDIA if piece.get('assets') else None
    now = shown_parts(piece, ver, accounts, fresh=fresh)
    # Not recorded (nothing to compare), or no such account at all (the account
    # checks say that and hold the post): the recorded value stands.
    if 'sign_in' not in shown:
        now.pop('sign_in')
    elif now['sign_in'] is None:
        now['sign_in'] = shown['sign_in']
    elif shown['sign_in'] != now['sign_in']:
        return SIGN_IN_CHANGED
    if shown.get('time') != now['time']:
        return TIME_CHANGED
    if shown.get('campaign') != now['campaign']:
        return CAMPAIGN_CHANGED
    if shown.get('title') != now.get('title'):
        return _changed('title')
    if shown.get('media') != now['media']:
        return MEDIA_CHANGED
    return None if stamp.get('digest') == digest(now) else NOT_APPROVED


def carry_time(ver: dict, old, new) -> None:
    """A person moved an approved post (`desk_schedule_rule`: any future time):
    their approval follows it. Only the time part changes, and only on a stamp
    that covered the time it had."""
    stamp = ver.get('approved')
    if not isinstance(stamp, dict):
        return
    shown = stamp.get('shown')
    if not isinstance(shown, dict) or shown.get('time') != instant(old):
        return
    shown = {**shown, 'time': instant(new)}
    ver['approved'] = {**stamp, 'shown': shown, 'digest': digest(shown)}


def item_refusal(item: dict, *, required: bool) -> str | None:
    """The publisher's own check. `item` is what it is about to send, so the
    stored version, its stamp and the item's text, account and campaign must all
    agree. `required`: the caller says this is a Desk post, so one that cannot be
    found is refused; otherwise (a reply, the legacy queue) it is not ours."""
    store, piece, ver, reason = item_binding(item)
    if reason:
        return reason
    if piece is None or ver is None:
        return NOT_APPROVED if required else None
    return stamp_refusal(piece, ver, store.get('accounts') or {})


def item_binding(item: dict) -> tuple[dict, dict | None, dict | None, str | None]:
    """Take one snapshot and bind the publisher's immutable send arguments to it."""
    with _desk._store_lock:
        store = _desk._read_store()
    for piece in (store.get('pieces') or {}).values():
        ver = next((v for v in piece.get('versions') or [] if v.get('id') == item.get('id')), None)
        if ver is None:
            continue
        reason = None
        accounts = store.get('accounts') or {}
        if piece.get('campaign_id') and not item.get('campaign_id'):
            reason = 'this post belongs to a campaign, so it cannot be sent without it'
        elif ver.get('account_id') not in accounts:
            reason = 'the account this post is for is not in the workspace'
        elif (item.get('campaign_id') or None) != (piece.get('campaign_id') or None):
            reason = 'the campaign being posted under is not the approved one'
        elif item.get('account_id') != ver.get('account_id'):
            reason = 'the account being posted to is not the approved one'
        elif (item.get('body') or '').strip() != _pieces._effective_body(piece, ver):
            reason = 'the text being posted is not the approved text'
        return store, piece, ver, reason
    return store, None, None, None
