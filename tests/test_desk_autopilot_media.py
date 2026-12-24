"""Pictures and video on an Autopilot send (`mc/desk_autopilot_media.py`, MC-1301 unit 3).

The real tick, release decision and publisher against the fake X and LinkedIn of
`test_desk_publish_media`; no test reaches a network. Pinned:

  * files go out only when the account, its Permissions, its sign-in and the
    platform limits all allow it; otherwise nothing goes, never the text alone;
  * a grant switched on when Autopilot sent text only sends no file;
  * a waiting post included at activation goes out with exactly those files;
  * a released post is sent with exactly the released files, or not at all.
"""
from datetime import timedelta
from pathlib import Path

import pytest

from mc import desk as _desk
from mc import desk_autopilot as _autopilot
from mc import desk_autopilot_media as _files
from mc import desk_autopilot_preview as _preview
from mc import desk_due_notice as _due
from mc import desk_pieces as _pieces
from mc import desk_publish as _publish
from mc import desk_tick as _tick
from tests.test_desk_due_notice import push  # noqa: F401  (fixture)
from tests.test_desk_publish_media import (  # noqa: F401  (fixtures)
    DEFAULT_SCOPE, MB, _signed_in, api, attach, mp4, png, policy,
)
from tests.test_desk_tick import (  # noqa: F401  (fixtures)
    CID, NOW, _li_ready, _no_network, campaign, edit_store, stored, version, world,
)

WHEN = NOW + timedelta(minutes=2)


def activate(*, include_waiting=False, accounts=('ch-x',), confirmation=None):
    _desk.upsert_presence('alpha', {'desk_agent': 'global:writer'})
    data = {'agent': 'global:writer', 'accounts': list(accounts), 'per_week': 5,
            'end_date': (NOW + timedelta(days=60)).date().isoformat(), 'post_cap': 10,
            'include_waiting': include_waiting}
    preview = _preview.preview(CID, data, now=NOW)
    assert preview is not None
    _autopilot.activate(CID, {**data, 'confirmation': confirmation or preview['confirmation']}, now=NOW)
    return preview


def post(world, files=(), *, piece='p1', vid='v1', account='ch-x', kind='post', at=WHEN):
    """A dated draft carrying [(name, bytes, asset kind)]."""
    version(world, piece=piece, vid=vid, account=account, kind=kind, review=False,
            body='We shipped restore points.')
    paths = [attach(world, piece, name, data, kind=akind) for name, data, akind in files]
    _pieces.update_version(piece, vid, {'scheduled_at': at.isoformat()})
    return paths


def run(when=WHEN):
    return _tick.run_once(when)


def row(vid='v1'):
    return next(r for r in _preview.review(now=NOW)['versions'] if r['version_id'] == vid)


def nothing_sent(world, api, vid='v1', piece='p1'):
    assert api.tweets == [] and api.posts == [] and world.wire.posts == []
    assert api.routes('POST') == []
    return stored(piece, vid)


def refused(world, api, code, vid='v1', piece='p1'):
    assert run()['sent'] == []
    ver = nothing_sent(world, api, vid, piece)
    assert ver['state'] == 'needs_review' and ver['autopilot_deferred']['code'] == code, ver
    return ver['autopilot_deferred']['reason']


# -- what goes out ---------------------------------------------------------------

def test_a_picture_drafted_after_activation_goes_out_on_x(world, api):
    campaign(world)
    activate()
    data = png(b'one')
    post(world, [('a.png', data, 'image')])
    run()
    assert next(iter(api.x_uploads.values()))['bytes'] == data
    assert api.tweets[0]['media']['media_ids'] == list(api.x_uploads)
    ver = stored('p1', 'v1')
    assert ver['state'] == 'verified_published' and ver['receipt']['media'] == ['a']
    assert ver['autopilot_files']['media'][0][0] == 'a'
    assert run(WHEN + timedelta(minutes=1))['sent'] == [] and len(api.tweets) == 1


def test_a_waiting_video_post_included_at_activation_goes_out(world, api):
    campaign(world)
    data = mp4(seconds=12)
    post(world, [('clip.mp4', data, 'video')], kind='video')
    preview = activate(include_waiting=True)
    assert preview['waiting_media'] == {'v1': [{'name': 'clip.mp4', 'kind': 'video'}]}
    assert preview['versions'][0]['status'] == 'will_send'
    assert preview['versions'][0]['media'] == [{'name': 'clip.mp4', 'kind': 'video'}]
    run()
    assert next(iter(api.x_uploads.values()))['bytes'] == data and len(api.tweets) == 1


def test_a_picture_goes_out_on_a_linkedin_page(world, api, monkeypatch):
    _li_ready(world, monkeypatch)
    campaign(world, accounts=('ch-li',))
    activate(accounts=('ch-li',))
    post(world, [('a.png', png(), 'image')], account='ch-li')
    run()
    assert len(api.posts) == 1 and len(api.li_puts) == 1
    assert stored('p1', 'v1')['state'] == 'submitted'


def test_a_waiting_post_that_was_not_included_stays(world, api):
    campaign(world)
    post(world, [('a.png', png(), 'image')])
    preview = activate()
    assert preview['versions'][0]['status'] == 'waiting_for_you'
    assert run()['sent'] == []
    assert nothing_sent(world, api)['state'] == 'drafting'


# -- each refusal ------------------------------------------------------------------

def test_a_by_hand_account_is_still_refused(world, api):
    campaign(world, accounts=('ch-blog',))
    activate(accounts=('ch-blog',))
    post(world, [('a.png', png(), 'image')], account='ch-blog')
    assert 'person to post' in refused(world, api, 'manual_account')


def test_no_pictures_and_video_permission(world, api, policy):
    policy('ch-x', post=True)
    campaign(world)
    activate()
    post(world, [('a.png', png(), 'image')])
    reason = refused(world, api, 'media_permission')
    assert 'Turn on Pictures and video in' in reason and 'approve this post' in reason


def test_permission_revoked_mid_campaign(world, api, policy):
    policy('ch-x', post=True, media=True)
    campaign(world)
    activate()
    post(world, [('a.png', png(b'1'), 'image')])
    post(world, [('b.png', png(b'2'), 'image')], piece='p2', vid='v2', at=WHEN + timedelta(minutes=10))
    run()
    assert len(api.tweets) == 1
    policy('ch-x', post=True)
    calls = len(api.calls)
    assert run(WHEN + timedelta(minutes=10))['sent'] == []
    assert len(api.calls) == calls and len(api.tweets) == 1
    assert stored('p2', 'v2')['autopilot_deferred']['code'] == 'media_permission'


def test_a_sign_in_that_cannot_upload(world, api, monkeypatch):
    _signed_in(world, monkeypatch, 'tweet.read tweet.write users.read offline.access')
    campaign(world)
    activate()
    post(world, [('a.png', png(), 'image')])
    assert 'connect' in refused(world, api, 'media_refused').lower()


def test_an_oversized_picture(world, api):
    campaign(world)
    activate()
    post(world, [('big.png', png(pad=6 * MB), 'image')])
    assert '5 MB' in refused(world, api, 'media_refused')


def test_a_video_post_with_no_video_file(world, api):
    campaign(world)
    activate()
    post(world, kind='video')
    assert 'no video file' in refused(world, api, 'media_refused')


@pytest.mark.parametrize('included', [True, False], ids=['waiting-at-activation', 'drafted-after'])
def test_a_missing_file(world, api, included):
    campaign(world)
    if not included:
        activate()
    [path] = post(world, [('a.png', png(), 'image')])
    if included:
        activate(include_waiting=True)
    path.unlink()
    assert '"a.png" cannot be read' in refused(world, api, 'media_unreadable')


# -- a grant switched on for text only --------------------------------------------

def make_old_grant():
    edit_store(lambda s: s['campaigns'][CID]['approved']['autopilot'].pop('files'))


def test_an_old_text_only_grant_sends_no_file(world, api):
    campaign(world)
    activate()
    make_old_grant()
    post(world, [('a.png', png(), 'image')])
    assert 'only sent text' in refused(world, api, 'activation_text_only')
    camp = next(c for c in _desk.list_campaigns() if c['id'] == CID)
    assert _autopilot.public_state(camp)['media'] is False


def test_an_old_text_only_grant_still_sends_text(world, api):
    campaign(world)
    activate()
    make_old_grant()
    post(world)
    run()
    assert len(api.tweets) == 1 and 'media' not in api.tweets[0]


def test_switching_off_and_on_again_includes_files(world, api):
    campaign(world)
    activate()
    make_old_grant()
    _autopilot.turn_off(CID)
    post(world, [('a.png', png(), 'image')])
    activate(include_waiting=True)
    run()
    assert len(api.tweets) == 1 and api.tweets[0]['media']['media_ids']


# -- swapped or changed files ------------------------------------------------------

def _swap(world, path):
    path.write_bytes(png(b'swapped'))


def _add(world, path):
    attach(world, 'p1', 'extra.png', png(b'extra'))


def _remove(world, path):
    edit_store(lambda s: s['pieces']['p1'].update(assets=[]))


def _replace(world, path):
    _remove(world, path)
    attach(world, 'p1', 'other.png', png(b'one'))


@pytest.mark.parametrize('change', [_swap, _add, _remove, _replace], ids=['bytes', 'added', 'removed', 'replaced'])
def test_files_changed_after_activation_send_nothing(world, api, change):
    campaign(world)
    [path] = post(world, [('a.png', png(b'one'), 'image')])
    activate(include_waiting=True)
    change(world, path)
    assert row()['code'] == 'media_changed'
    assert 'changed after Autopilot was switched on' in refused(world, api, 'media_changed')


def test_a_file_added_to_a_waiting_text_post_after_activation_sends_nothing(world, api):
    campaign(world)
    post(world)
    activate(include_waiting=True)
    attach(world, 'p1', 'late.png', png())
    refused(world, api, 'media_changed')


def test_a_swap_that_keeps_size_and_time_is_still_caught_at_release(world, api):
    import os
    campaign(world)
    [path] = post(world, [('a.png', png(b'one'), 'image')])
    activate(include_waiting=True)
    row()                                               # warm the hash cache
    before = path.stat()
    path.write_bytes(png(b'two'))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    refused(world, api, 'media_changed')


def test_a_preview_goes_stale_when_a_file_changes_before_activate(world, api):
    campaign(world)
    [path] = post(world, [('a.png', png(b'one'), 'image')])
    seen = activate(include_waiting=True)['confirmation']
    _autopilot.turn_off(CID)
    path.write_bytes(png(b'other'))
    with pytest.raises(_desk.ApprovalRefused):
        activate(include_waiting=True, confirmation=seen)


def _before_publishing(monkeypatch, change):
    real = _publish.publish

    def wrapped(item, **kw):
        change()
        return real(item, **kw)
    monkeypatch.setattr(_publish, 'publish', wrapped)


@pytest.mark.parametrize('change', [_swap, _add, _remove], ids=['bytes', 'added', 'removed'])
def test_files_changed_between_release_and_send(world, api, monkeypatch, change):
    campaign(world)
    activate()
    [path] = post(world, [('a.png', png(b'one'), 'image')])
    _before_publishing(monkeypatch, lambda: change(world, path))
    run()
    ver = nothing_sent(world, api)
    assert ver['state'] == 'failed' and 'changed while it was being sent' in ver['failure']['reason']
    assert run(WHEN + timedelta(minutes=5))['sent'] == []
    nothing_sent(world, api)


def test_a_file_changed_during_the_upload_creates_no_post(world, api):
    campaign(world)
    activate()
    _, second = post(world, [('a.png', png(b'1'), 'image'), ('b.png', png(b'2'), 'image')])
    api.on_call = lambda route: second.write_bytes(png(b'changed'))
    run()
    assert api.tweets == [] and stored('p1', 'v1')['state'] == 'failed'


def test_the_version_routes_cannot_write_the_release_record(world):
    campaign(world)
    post(world, [('a.png', png(), 'image')])
    world.client.patch('/api/desk/pieces/p1/versions/v1', json={'autopilot_files': {'media': []}})
    assert 'autopilot_files' not in stored('p1', 'v1')


# -- the person is told ------------------------------------------------------------

def test_a_refused_file_post_is_told_to_the_person(world, api, push):
    campaign(world)
    activate()
    [path] = post(world, [('a.png', png(), 'image')])
    path.unlink()
    run()
    _due.check(WHEN + timedelta(minutes=1))
    assert [p[0] for p in push.pushed] == ['A post is waiting for you'], push.pushed
    assert row()['reason'] and row()['in_queue']


def test_the_file_words_for_one_grant_record(world):
    campaign(world)
    post(world, [('a.png', png(), 'image')])
    store = _desk._read_store()
    record = _files.at_activation(store, CID, ['v1'])
    assert list(record) == ['p1'] and record['p1'][0][0] == 'a' and len(record['p1'][0][1]) == 64
    assert _files.at_activation(store, CID, []) == {}
    assert Path(store['pieces']['p1']['assets'][0]['path']).name == 'a.png'
