"""What happens after an approved post hits an obstacle (MC-1254).

Ron, 2026-12-18: keep the approval, but once given, get the post out. Before
this, a refusal at send time `held` the version (approval cleared) and a
publisher error left it `failed` (a new Approve to try again). Here the version
keeps its approval and state, with a `recovery` record saved on it in the Desk
store, so a restart loses nothing:

  retry    the platform definitely did not take it (429, a failed upload, a
           request that never left this machine, a token refresh that did not
           complete). Sent again after growing gaps, `RETRY_GAPS_S`.
  refit    the platform refused the file itself. The same approved file is
           re-encoded (`desk_media_refit`) and sent once more.
  fix      only a person can clear it (signed out, vault locked, permission
           off, X billing). The piece says what to do; the post continues when
           it is done, with no new approval.
  retry, from the release checks: the campaign's minimum gap since the last post.
           The limit and the approval are both kept, and the post goes out when
           the gap has passed. The weekly ceiling is NOT waited for: that could
           send a post days after it was approved, so it is held.
  stopped  the retries ran out. Nothing more happens until "Try now".

WHAT THIS NEVER DOES. An unknown outcome (the platform may have accepted the
post) is not handled here at all: the caller records it and it stays with the
person. Every attempt goes through the same `desk_tick._process` checks, stamp
comparison and spend guard as the first. A record is bound to one approval
stamp, so a withdrawn or replaced approval ends it, and a stopped campaign is
passed straight to the normal checks. Autopilot sends (no per-post approval)
never get a record.

The person's sign-off covered these words, this media and this account. None of
that can change under a record: the stamp comparison runs on every attempt.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from flask import jsonify, request

from mc import desk as _desk
from mc import desk_autopilot as _autopilot
from mc import desk_pieces as _pieces
from mc.core import _log, now_iso

# Seconds before retry 1, 2, ... The first attempt is not counted, so a post is
# tried len + 1 times before it stops and waits for "Try now".
RETRY_GAPS_S = (60, 300, 900, 3600, 10800)

# Refusals from the release checks (no platform call): re-checked every tick.
# 'post_permission' is `desk_connect.post_consent.CODE`, spelled out: that package
# imports the publisher, which imports this module.
CHECK_CODES = frozenset({'account_not_ready', 'vault_locked', 'attended_only', 'post_permission'})
GAP_CODE = 'minimum_gap'        # the one release check that ends by itself within hours
# Publisher refusals a person must clear: retried only once something they can
# change has changed (`_fingerprint`), so a refusing platform is not hammered.
SEND_CODES = CHECK_CODES | {'reconnect', 'credential', 'x_billing', 'post_permission', 'media_permission', 'ffmpeg'}

_PLATFORM = {'x': 'X', 'linkedin': 'LinkedIn'}


def _stamp_key(ver: dict) -> str | None:
    stamp = ver.get('approved')
    if not isinstance(stamp, dict) or stamp.get('by') != 'human':
        return None
    return f"{stamp.get('at')}|{stamp.get('digest')}"


def record(ver: dict) -> dict | None:
    """The recovery record that applies to the version as it stands, or None:
    one written for another approval, or left on a finished post, does not."""
    rec = ver.get('recovery')
    if not isinstance(rec, dict) or ver.get('state') not in (*_pieces.APPROVED_STATES, 'sending'):
        return None
    return rec if rec.get('for') and rec.get('for') == _stamp_key(ver) else None


def public(ver: dict) -> dict | None:
    """What the screen shows on the piece."""
    rec = record(ver)
    if rec is None:
        return None
    return {'kind': rec.get('kind'), 'code': rec.get('code'), 'line': rec.get('line'),
            'nextAt': rec.get('next_at')}


def wants_refit(ver: dict) -> bool:
    """The platform refused this version's file: re-encode it before uploading."""
    rec = record(ver)
    return rec is not None and rec.get('refit') is True


def _fingerprint(acc: dict | None, code: str | None = None) -> str:
    """What a person can change to clear a publisher refusal, as one string.
    Metadata only: no credential is opened."""
    from mc import desk_accounts, desk_account_refs, desk_oauth, desk_release_stamp, secrets_store
    if code == 'ffmpeg':
        from mc import desk_stitch
        return 'ffmpeg ready' if desk_stitch.ffmpeg_path() else 'no ffmpeg'
    if acc is None:
        return ''
    try:
        names = {'x.oauth-token', 'linkedin.oauth-token'}
        if acc.get('platform') == 'x':
            names.add(desk_oauth.vault_name('x', desk_account_refs.oauth_arg(acc)))
        saved = sorted((m['name'], m.get('updated_at')) for m in secrets_store.list_secrets() if m['name'] in names)
        state = desk_accounts.publish_state(acc, open_entry=False)
        return desk_release_stamp.digest([acc.get('permission_policy'), acc.get('capability'), state, saved,
                                          secrets_store.is_locked()])
    except Exception as e:
        # An unreadable vault must not turn every tick into a new attempt.
        _log(f"[desk_send_recovery] could not read the state of account {acc.get('id')}: {e}", flush=True)
        return 'unreadable'


def waiting(piece: dict, ver: dict, camp: dict | None, acc: dict | None, now: datetime) -> bool:
    """True when the tick should leave this approved version alone for now."""
    rec = record(ver)
    if rec is None or _autopilot.campaign_hold(camp, piece.get('campaign_id')):
        return False        # a stopped campaign ends recovery: the normal checks hold it
    if rec.get('kind') == 'stopped':
        return True
    if rec.get('kind') == 'fix':
        return rec.get('source') == 'send' and rec.get('seen') == _fingerprint(acc, rec.get('code'))
    if rec.get('source') == 'check':
        return False        # the release checks decide, so a shorter gap counts at once
    at =_autopilot.parse_time(rec.get('next_at'))
    return at is not None and now < at


# -- writing -----------------------------------------------------------------------

def _policy_key(acc: dict | None) -> str:
    from mc.desk_release_stamp import digest
    return digest([(acc or {}).get('permission_policy'), (acc or {}).get('capability')])


def _save(piece_id: str, version_id: str, fields: dict) -> bool:
    """Put `fields` on the version under its current approval. A "Publish now"
    stamp stops being one (the scheduler runs the normal checks on a retry) and
    keeps the account permissions the click was made under (`click_covers`)."""
    with _desk._store_lock:
        store = _desk._read_store()
        piece = (store.get('pieces') or {}).get(piece_id) or {}
        ver = next((v for v in piece.get('versions') or [] if v.get('id') == version_id), None)
        key = _stamp_key(ver) if ver else None
        if ver is None or key is None:
            return False
        new = {**fields, 'for': key}
        stamp = ver['approved']
        if stamp.get('publish_now') is True:
            account = (store.get('accounts') or {}).get(ver.get('account_id'))
            ver['approved'] = {**{k: v for k, v in stamp.items() if k != 'publish_now'},
                               'clicked': _policy_key(account)}
        elif ver.get('recovery') == new:
            return True
        ver['recovery'] = new
        piece['updated_at'] = now_iso()
        _desk._write_store(store)
    return True


def click_covers(ver: dict | None, account_id: str | None) -> bool:
    """A retry of a "Publish now" click: the account permissions it was clicked
    under are unchanged, so the click still stands for this one post."""
    stamp = (ver or {}).get('approved')
    if not isinstance(stamp, dict) or not stamp.get('clicked') or ver is None or record(ver) is None:
        return False
    with _desk._store_lock:
        account = (_desk._read_store().get('accounts') or {}).get(account_id)
    return account is not None and stamp['clicked'] == _policy_key(account)


def _name(acc: dict | None) -> str:
    return str((acc or {}).get('label') or (acc or {}).get('identity') or 'this account')


def _sentence(code: str, acc: dict | None, reason: str) -> str:
    reason = reason.rstrip(' .')
    if code in ('reconnect', 'credential'):
        return f'Reconnect {_name(acc)} in Connections and this post goes out by itself: {reason}.'
    if code == 'vault_locked':
        return 'Unlock the vault and this post goes out by itself.'
    if code == 'attended_only':
        return 'Press Try now to send this post, or allow unattended use of the sign-in in the Vault.'
    if code == 'x_billing':
        return 'Add credit to the X developer account at console.x.com, then press Try now.'
    if code == GAP_CODE:
        return "Waiting for this campaign's minimum gap between posts. This post goes out by itself after it."
    if code == 'ffmpeg':
        return 'Approve the ffmpeg add-on and this video is re-encoded and goes out by itself.'
    if code == 'post_permission':
        return f"Turn on Post in {_name(acc)}'s Permissions and this post goes out by itself."
    if code == 'media_permission':
        return f"Turn on Pictures and video in {_name(acc)}'s Permissions and this post goes out by itself."
    return f'Fix this in Connections and the post goes out by itself: {reason}.'


def on_refusal(piece: dict, ver: dict, acc: dict | None, reason: str) -> bool:
    """The release checks refused an approved version. True when a person can
    clear the reason, or it ends by itself (the minimum gap), and the version
    keeps its approval; False leaves it to the normal hold. A website post is
    released by a click only, so it is never kept waiting here."""
    from mc import desk_website
    code = getattr(reason, 'code', None)
    if code not in CHECK_CODES | {GAP_CODE} or desk_website.is_website(acc):
        return False
    old = record(ver) or {}
    clears_at = getattr(reason, 'clears_at', None)
    fields = {'kind': 'retry' if code == GAP_CODE else 'fix', 'source': 'check', 'code': code,
              'line': _sentence(code, acc, str(reason)), 'attempts': old.get('attempts', 0),
              'refit': old.get('refit', False), 'next_at': clears_at.isoformat() if clears_at else None}
    saved = _save(piece['id'], ver['id'], fields)
    if saved and old.get('code') != code:
        _log(f"[desk_send_recovery] version {ver['id']} is waiting: {reason}")
    return saved


def on_failure(piece_id: str, version_id: str, before_state: str, error: Exception, acc: dict | None,
               now: datetime) -> bool:
    """The publisher says, definitely, that nothing was posted. True when the
    version goes back to `before_state` with its approval and a record; False
    leaves it `failed`. One case stays `failed` on purpose: an X sign-in refused
    on a "Publish now" click, whose card reconnects and resumes it already
    (`desk_reconnect_release`)."""
    from mc import desk_tick
    snap = desk_tick._snapshot(piece_id, version_id)
    if snap is None or _stamp_key(snap[2]) is None:
        return False
    ver = snap[2]
    old = record(ver) or {}
    code = getattr(error, 'code', None)
    platform = _PLATFORM.get((acc or {}).get('platform') or '', 'The platform')
    fields = {'attempts': old.get('attempts', 0), 'refit': old.get('refit', False), 'next_at': None, 'code': code}
    if getattr(error, 'refused_file', False):
        if fields['refit']:
            error.args = (f'{error} It was refused again after re-encoding: replace the file and '
                          'approve the post again.',)
            return False
        fields.update(kind='retry', refit=True, code='refit',
                      line=f'{platform} refused the picture or video. Sending the same file again, re-encoded.')
    elif code == 'retry':
        n = fields['attempts'] + 1
        fields['attempts'] = n
        why = str(error).rstrip(' .')
        if n > len(RETRY_GAPS_S):
            fields.update(kind='stopped', line=f'{platform} did not take this post after {n} tries. Check that '
                                               f'{platform} is working, then press Try now. Last answer: {why}.')
        else:
            fields.update(kind='retry', next_at=(now + timedelta(seconds=RETRY_GAPS_S[n - 1])).isoformat(),
                          line=f'Not sent yet: {why}. Trying again by itself (try {n + 1} of '
                               f'{len(RETRY_GAPS_S) + 1}).')
    elif (code == 'reconnect' and (acc or {}).get('platform') == 'x'
          and ver['approved'].get('publish_now') is True):
        return False
    elif code in SEND_CODES:
        fields.update(kind='fix', source='send', seen=_fingerprint(acc, code), line=_sentence(code, acc, str(error)))
    else:
        return False
    if not _save(piece_id, version_id, fields):
        return False
    try:
        moved = _pieces.transition_version(piece_id, version_id, to=before_state, expect='sending', failure=None)
    except _pieces.PieceError as e:
        _log(f'[desk_send_recovery] version {version_id} is not retried, its approval no longer covers it: {e}')
        return False
    if moved is None:
        return False
    _log(f"[desk_send_recovery] version {version_id} not sent ({error}); {fields['kind']}")
    return True


# -- "Try now" ---------------------------------------------------------------------

def try_now(piece_id: str, version_id: str, *, now: datetime | None = None) -> dict:
    """A person's click: send a waiting version at once, as an attended caller,
    with the retry count started over. Every release check still applies."""
    from mc import desk_tick
    now = now or datetime.now(timezone.utc)
    with _autopilot.send_lock:
        snap = desk_tick._snapshot(piece_id, version_id)
        if snap is None:
            raise _pieces.PieceError('version not found', 404)
        ver = snap[2]
        rec = record(ver)
        if rec is None or ver.get('state') not in _pieces.APPROVED_STATES:
            raise _pieces.PieceError('This post is not waiting to be sent again.', 409)
        _save(piece_id, version_id, {'kind': 'retry', 'code': 'try_now', 'line': 'Sending now.',
                                     'attempts': 0, 'refit': rec.get('refit', False), 'next_at': None})
        desk_tick._process(piece_id, version_id, attended=True, now=now)
    return _pieces.get_piece(piece_id)


def register(bp, human_only) -> None:
    @bp.route('/api/desk/pieces/<piece_id>/versions/<version_id>/try-now', methods=['POST'])
    def try_to_send_now(piece_id, version_id):
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        refused = human_only('send', data, 'a post')
        if refused:
            return refused
        try:
            return jsonify(try_now(piece_id, version_id))
        except _pieces.PieceError as e:
            return jsonify({'error': str(e)}), e.status
