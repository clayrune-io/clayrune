"""MC-1254: an approved Desk post gets itself out.

Ron, 2026-12-18: keep the approval, but once given, get the post out. Pinned:

  * a definite "did not post" (429, unreachable, failed upload, token refresh)
    keeps the approval and is sent again after growing gaps, from the store, so
    a restart loses nothing;
  * an obstacle only a person can clear keeps the approval, says what to do, and
    the post goes out by itself once it is cleared;
  * a refused file is re-encoded from the SAME approved bytes, once;
  * an unknown outcome is never sent again; a changed or withdrawn approval, a
    stopped campaign and the spend guard end or block every retry.

No network and no real spending: the fixtures of the tick and media tests.
"""
import contextlib
import hashlib
import io
import subprocess
import sys
import urllib.error
from datetime import timedelta
from pathlib import Path

import pytest

from mc import desk_media_refit as _refit
from mc import desk_oauth as _oauth
from mc import desk_pieces as _pieces
from mc import desk_send_recovery as _recovery
from mc import desk_spend_guard, secrets_store
from mc import desk_tick as _tick
from mc.desk_publish_media import MediaFile
from tests.test_desk_publish_media import (  # noqa: F401  (fixtures)
    _http_error, api, mp4, png, publish_now, x_post,
)
from tests.test_desk_tick import (  # noqa: F401  (fixtures)
    CID, NOW, campaign, edit_store, go, ledger, stored, version, world,
)


def x_error(status, title='Too Many Requests'):
    return _http_error('https://api.x.com/2/tweets', status, {'title': title, 'detail': title, 'status': status})


def after(seconds):
    return NOW + timedelta(seconds=seconds)


def one(world, **kw):
    campaign(world, **kw)
    return version(world)


def piece_json(piece, vid):
    return next(v for v in _pieces.get_piece(piece)['versions'] if v['id'] == vid)


# -- retried by itself ----------------------------------------------------------------

def test_a_429_keeps_the_approval_and_goes_out_after_the_gap(world):
    piece, vid = one(world)
    world.wire.fail_x = x_error(429)
    v = go(world, piece, vid)
    stamp = v['approved']
    assert v['state'] == 'approved' and not v.get('failure')
    shown = piece_json(piece, vid)['recovery']
    assert shown['kind'] == 'retry' and shown['nextAt'] and 'try 2 of 6' in shown['line']

    world.wire.fail_x = None
    _tick.run_once(after(_recovery.RETRY_GAPS_S[0] - 5))
    assert len(world.wire.posts) == 1                      # too early
    _tick.run_once(after(_recovery.RETRY_GAPS_S[0] + 5))
    v = stored(piece, vid)
    assert v['state'] in ('submitted', 'verified_published') and v['approved'] == stamp
    assert len(world.wire.posts) == 2 and len(ledger()) == 1
    assert 'recovery' not in piece_json(piece, vid)


def test_the_gaps_grow_and_the_retries_stop(world):
    piece, vid = one(world)
    world.wire.fail_x = x_error(429)
    go(world, piece, vid)
    at, gaps = NOW, []
    while True:
        rec = stored(piece, vid)['recovery']
        if rec['kind'] == 'stopped':
            break
        nxt = _publish_time(rec['next_at'])
        assert nxt is not None
        gaps.append(int((nxt - at).total_seconds()))
        at = nxt + timedelta(seconds=1)
        _tick.run_once(at)
    assert [g - g % 10 for g in gaps] == list(_recovery.RETRY_GAPS_S)
    assert len(world.wire.posts) == len(_recovery.RETRY_GAPS_S) + 1
    v = stored(piece, vid)
    assert v['state'] == 'approved' and 'press Try now' in v['recovery']['line']
    _tick.run_once(at + timedelta(days=2))
    assert len(world.wire.posts) == len(_recovery.RETRY_GAPS_S) + 1


def _publish_time(value):
    from mc.desk_autopilot import parse_time
    return parse_time(value)


def test_try_now_sends_a_stopped_post(world):
    piece, vid = one(world)
    world.wire.fail_x = x_error(429)
    go(world, piece, vid)
    edit_store(lambda s: s['pieces'][piece]['versions'][0]['recovery'].update(kind='stopped', next_at=None))
    world.wire.fail_x = None
    url = f'/api/desk/pieces/{piece}/versions/{vid}/try-now'
    world.caller['unattended'] = True
    assert world.client.post(url, json={}).status_code == 403
    assert len(world.wire.posts) == 1
    world.caller['unattended'] = False
    res = world.client.post(url, json={'passcode': 'p'})
    assert res.status_code == 200, res.get_json()
    assert stored(piece, vid)['state'] in ('submitted', 'verified_published')
    assert world.passcodes[-1] == 'p'
    assert world.client.post(url, json={'passcode': 'p'}).status_code == 409


def test_an_unreachable_platform_is_retried_because_nothing_left(world):
    piece, vid = one(world)
    world.wire.fail_x = urllib.error.URLError(ConnectionRefusedError('refused'))
    v = go(world, piece, vid)
    assert v['state'] == 'approved' and v['recovery']['kind'] == 'retry'


@pytest.mark.parametrize('error', [
    TimeoutError('read timed out'),
    ConnectionResetError('reset'),
    urllib.error.URLError(ConnectionResetError('reset')),
])
def test_an_unknown_outcome_is_never_sent_again(world, error):
    piece, vid = one(world)
    world.wire.fail_x = error
    v = go(world, piece, vid)
    assert v['state'] == 'unknown_outcome' and 'recovery' not in v
    world.wire.fail_x = None
    _tick.run_once(after(7200))
    assert len(world.wire.posts) == 1
    with pytest.raises(_pieces.PieceError):
        _recovery.try_now(piece, vid)


def test_a_5xx_on_create_stays_unknown(world):
    piece, vid = one(world)
    world.wire.fail_x = x_error(503, 'Service Unavailable')
    assert go(world, piece, vid)['state'] == 'unknown_outcome'


@pytest.mark.parametrize('code', ['unreachable', 'refresh_failed'])
def test_a_token_refresh_that_did_not_complete_is_retried(world, monkeypatch, code):
    piece, vid = one(world)

    def fail(**kw):
        raise _oauth.OAuthError(code, 'the sign-in server did not answer')
    with monkeypatch.context() as patch:
        patch.setattr(_oauth, 'x_token', fail)
        v = go(world, piece, vid)
        assert v['state'] == 'approved' and v['recovery']['kind'] == 'retry'
        assert world.wire.posts == []
    _tick.run_once(after(120))
    assert len(world.wire.posts) == 1


def test_a_failed_media_upload_is_retried_with_the_same_approval(world, api):
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    api.fail['/2/media/upload'] = 503
    v = go(world, piece, vid)
    assert api.tweets == [] and v['state'] == 'approved' and v['recovery']['kind'] == 'retry'
    stamp = v['approved']
    api.fail.clear()
    _tick.run_once(after(120))
    v = stored(piece, vid)
    assert len(api.tweets) == 1 and v['approved'] == stamp and len(ledger()) == 1


def test_media_still_processing_is_retried(world, api, monkeypatch):
    from mc import desk_publish_media_x as _x
    clock = iter(range(0, 10_000_000, 5000))
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    api.status_script = ['in_progress'] * 3
    with monkeypatch.context() as patch:
        patch.setattr(_x, '_monotonic', lambda: next(clock))
        v = go(world, piece, vid)
    assert api.tweets == [] and v['state'] == 'approved' and v['recovery']['kind'] == 'retry'


def test_a_publish_now_click_still_covers_its_own_retry(world, api):
    piece, vid = x_post(world, [('a.png', png(), 'image')])
    api.fail['/2/media/upload'] = 503
    assert publish_now(world, piece, vid).status_code == 200
    v = stored(piece, vid)
    assert 'publish_now' not in v['approved'] and v['approved']['clicked']
    api.fail.clear()
    _tick.run_once(after(120))
    assert len(api.tweets) == 1


def test_a_missed_send_time_goes_out_on_the_next_pass(world):
    piece, vid = one(world)
    when = NOW + timedelta(hours=1)
    _pieces.update_version(piece, vid, {'scheduled_at': when.isoformat()})
    _tick.approve_and_send(piece, vid, now=NOW)
    _tick.run_once(when + timedelta(days=2))
    assert len(world.wire.posts) == 1


# -- only a person can clear it ---------------------------------------------------------

def test_a_locked_vault_keeps_the_approval_and_continues_when_unlocked(world, monkeypatch):
    piece, vid = one(world)
    when = NOW + timedelta(minutes=5)
    _pieces.update_version(piece, vid, {'scheduled_at': when.isoformat()})
    _tick.approve_and_send(piece, vid, now=NOW)
    stamp = stored(piece, vid)['approved']
    real = world.vault.get_secret_value

    def locked(*a, **k):
        raise secrets_store.VaultLocked('locked')
    with monkeypatch.context() as patch:
        patch.setattr(secrets_store, 'get_secret_value', locked)
        patch.setattr(secrets_store, 'is_locked', lambda: True)
        _tick.run_once(when)
        _tick.run_once(when + timedelta(minutes=1))
        v = stored(piece, vid)
        assert v['state'] == 'scheduled' and v['approved'] == stamp
        assert v['recovery']['kind'] == 'fix' and v['recovery']['line'].startswith('Unlock the vault')
        assert world.wire.posts == []
    assert secrets_store.get_secret_value == real
    _tick.run_once(when + timedelta(minutes=2))
    assert len(world.wire.posts) == 1 and stored(piece, vid)['approved'] == stamp


def test_a_rejected_sign_in_waits_until_the_sign_in_changes(world):
    piece, vid = one(world)
    when = NOW + timedelta(minutes=5)
    _pieces.update_version(piece, vid, {'scheduled_at': when.isoformat()})
    _tick.approve_and_send(piece, vid, now=NOW)
    world.wire.fail_x = x_error(401, 'Unauthorized')
    _tick.run_once(when)
    v = stored(piece, vid)
    assert v['state'] == 'scheduled' and v['recovery']['kind'] == 'fix'
    assert 'Connections' in v['recovery']['line']
    world.wire.fail_x = None
    for minute in (1, 2, 60):
        _tick.run_once(when + timedelta(minutes=minute))
    assert len(world.wire.posts) == 1                      # not hammered
    world.vault.entries['x.oauth-token']['updated_at'] = 'signed in again'
    _tick.run_once(when + timedelta(minutes=61))
    assert len(world.wire.posts) == 2
    assert stored(piece, vid)['state'] in ('submitted', 'verified_published')


def test_an_attended_only_entry_is_waiting_not_held(world):
    world.vault.add('x.oauth-token', allow_unattended=False)
    piece, vid = one(world)
    when = NOW + timedelta(minutes=5)
    _pieces.update_version(piece, vid, {'scheduled_at': when.isoformat()})
    _tick.approve_and_send(piece, vid, now=NOW)
    _tick.run_once(when)
    v = stored(piece, vid)
    assert v['state'] == 'scheduled' and v['approved'] and v['recovery']['kind'] == 'fix'
    _recovery.try_now(piece, vid, now=when)
    assert len(world.wire.posts) == 1


def test_a_website_post_is_not_kept_waiting(world):
    piece, vid = one(world)
    reason = _refusal('the account is not ready', 'account_not_ready')
    snap = _tick._snapshot(piece, vid)
    assert snap is not None
    assert _recovery.on_refusal(snap[1], stored(piece, vid),
                                {'platform': 'blog', 'kind': 'own_website', 'account_kind': 'own_website'}, reason) is False


def _refusal(text, code):
    from mc.desk_autopilot import Refusal
    return Refusal(text, code)


# -- what still ends it ------------------------------------------------------------------

def test_withdrawing_the_approval_ends_recovery(world):
    piece, vid = one(world)
    world.wire.fail_x = x_error(429)
    go(world, piece, vid)
    world.wire.fail_x = None
    _pieces.update_version(piece, vid, {'state': 'needs_review'})
    assert 'recovery' not in piece_json(piece, vid)
    _tick.run_once(after(7200))
    assert len(world.wire.posts) == 1


def test_changed_words_need_a_new_approval(world):
    piece, vid = one(world)
    world.wire.fail_x = x_error(429)
    go(world, piece, vid)
    world.wire.fail_x = None
    edit_store(lambda s: s['pieces'][piece]['versions'][0].update(body='Other words.'))
    _tick.run_once(after(120))
    assert len(world.wire.posts) == 1
    assert stored(piece, vid)['state'] == 'needs_review'


def test_a_stopped_campaign_ends_recovery(world):
    piece, vid = one(world)
    world.wire.fail_x = x_error(429)
    go(world, piece, vid)
    world.wire.fail_x = None
    edit_store(lambda s: s['campaigns'][CID].update(state='paused'))
    _tick.run_once(after(1))
    assert stored(piece, vid)['state'] == 'held'
    assert len(world.wire.posts) == 1


def test_the_budget_applies_to_every_attempt_and_is_charged_once(world):
    piece, vid = one(world, how={'budget': {'source': 'own', 'amount': 0.015}})
    world.wire.fail_x = x_error(429)
    go(world, piece, vid)
    assert desk_spend_guard.campaign_budget(CID)['remaining'] == 0.015
    world.wire.fail_x = None
    _tick.run_once(after(120))
    assert len(ledger()) == 1 and ledger()[0]['cost'] == 0.015
    assert desk_spend_guard.campaign_budget(CID)['remaining'] == 0


# -- the refused file ---------------------------------------------------------------------

def _real_png(color=(10, 20, 30)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (64, 32), color).save(buf, format='PNG')
    return buf.getvalue()


def test_a_refused_picture_is_re_encoded_from_the_approved_bytes(world, api):
    data = _real_png()
    piece, vid = x_post(world, [('a.png', data, 'image')])
    api.fail['/2/media/upload'] = 400
    v = go(world, piece, vid)
    assert v['state'] == 'approved' and v['recovery']['refit'] is True
    stamp = v['approved']
    api.fail.clear()
    _tick.run_once(after(1))
    v = stored(piece, vid)
    assert len(api.tweets) == 1 and v['approved'] == stamp
    sent = list(api.x_uploads.values())[-1]['bytes']
    assert sent != data and sent[:3] == b'\xff\xd8\xff'                 # the JPEG form
    assert (world.tmp / 'uploads' / 'a.png').read_bytes() == data       # the approved file is untouched


def test_a_file_refused_twice_fails_and_says_so(world, api):
    piece, vid = x_post(world, [('a.png', _real_png(), 'image')])
    api.fail['/2/media/upload'] = 400
    go(world, piece, vid)
    _tick.run_once(after(1))
    v = stored(piece, vid)
    assert v['state'] == 'failed' and 'after re-encoding' in v['failure']['reason']
    assert api.tweets == []


def test_a_file_swapped_before_the_re_encode_is_never_sent(world, api):
    piece, vid = x_post(world, [('a.png', _real_png(), 'image')])
    api.fail['/2/media/upload'] = 400
    go(world, piece, vid)
    api.fail.clear()
    (world.tmp / 'uploads' / 'a.png').write_bytes(_real_png((200, 0, 0)))
    _tick.run_once(after(1))
    assert api.tweets == [] and stored(piece, vid)['state'] != 'verified_published'


def test_a_refused_video_is_re_encoded_from_the_approved_bytes(world, api, monkeypatch):
    from mc import addons, desk_stitch
    data, encoded, commands = mp4(seconds=5), mp4(seconds=5, payload=900), []
    piece, vid = x_post(world, [('clip.mp4', data, 'video')], kind='video')

    def run(cmd):
        commands.append(cmd)
        assert open(cmd[cmd.index('-i') + 1], 'rb').read() == data
        open(cmd[-1], 'wb').write(encoded)
        return 0, ''
    monkeypatch.setattr(desk_stitch, 'ffmpeg_path', lambda: 'ffmpeg')
    monkeypatch.setattr(desk_stitch, 'run_ffmpeg', run)
    monkeypatch.setattr(addons, 'hold', lambda *a: contextlib.nullcontext())
    api.status_script = ['failed']
    assert go(world, piece, vid)['recovery']['refit'] is True
    api.status_script = ['succeeded']
    _tick.run_once(after(1))
    assert len(commands) == 1 and len(api.tweets) == 1
    assert list(api.x_uploads.values())[-1]['bytes'] == encoded


def test_a_re_encode_without_ffmpeg_waits_for_the_add_on(world, api, monkeypatch):
    from mc import desk_stitch
    asked = []
    piece, vid = x_post(world, [('clip.mp4', mp4(), 'video')], kind='video')
    monkeypatch.setattr(desk_stitch, 'ffmpeg_path', lambda: None)
    monkeypatch.setattr(desk_stitch, 'request_ffmpeg', asked.append)
    api.status_script = ['failed']
    go(world, piece, vid)
    _tick.run_once(after(1))
    _tick.run_once(after(2))
    v = stored(piece, vid)
    assert v['state'] == 'approved' and v['recovery']['code'] == 'ffmpeg' and len(asked) == 1
    assert 'ffmpeg' in v['recovery']['line'] and api.tweets == []


def test_an_animated_gif_keeps_every_frame(tmp_path):
    from PIL import Image
    frames = [Image.new('RGB', (1600, 900), (i * 60, 0, 0)) for i in range(4)]
    source = tmp_path / 'a.gif'
    frames[0].save(source, save_all=True, append_images=frames[1:], duration=120, loop=0)
    data = source.read_bytes()
    mf = MediaFile('a', source, 'a.gif', hashlib.sha256(data).hexdigest(),
                   {'format': 'gif', 'kind': 'image', 'frames': 4})
    out = _refit._refit(mf, tmp_path)
    with Image.open(out.path) as im:
        assert getattr(im, 'n_frames') == 4 and im.width <= 1280 and im.height <= 1080


def test_the_video_command_re_encodes_without_cutting():
    cmd = _refit.video_command('ffmpeg', 'in', 'out.mp4', fps=120.0)
    assert '-t' not in cmd and '-ss' not in cmd and '-frames:v' not in cmd
    assert cmd[cmd.index('-r') + 1] == '60' and cmd[-1] == 'out.mp4'
    assert '-r' not in _refit.video_command('ffmpeg', 'in', 'out.mp4', fps=30.0)


@pytest.mark.parametrize('module', ['mc.desk_publish', 'mc.desk_send_recovery', 'mc.desk_media_refit',
                                    'mc.desk_tick', 'mc.desk_accounts'])
def test_each_module_imports_on_its_own(module):
    """The recovery module sits under the publisher: importing the permission
    package at module level there made a cycle that broke by import order."""
    done = subprocess.run([sys.executable, '-c', f'import {module}'], capture_output=True, text=True,
                          cwd=Path(__file__).resolve().parents[1])
    assert done.returncode == 0, done.stderr[-600:]
