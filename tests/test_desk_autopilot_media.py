"""Pictures and video on an Autopilot send (`mc/desk_autopilot_media.py`, MC-1301 unit 3).

The real tick, release decision and publisher against the fake X and LinkedIn of
`test_desk_publish_media`; no test reaches a network. Pinned:

  * files go out only when the account, its Permissions, its sign-in and the
    platform limits all allow it; otherwise nothing goes, never the text alone;
  * a grant switched on when Autopilot sent text only sends no file;
  * a waiting post included at activation goes out with exactly those files;
  * a released post is sent with exactly the released files, or not at all;
  * under a grant a file goes out only if a person already agreed to that exact
    content for this campaign (at switch-on or by approving a post that carries
    it), and "Pictures and video" was saved for the account.
"""
from datetime import timedelta
from pathlib import Path

import pytest
from flask import Flask

from mc import desk as _desk
from mc import desk_autopilot as _autopilot
from mc import desk_autopilot_media as _files
from mc import desk_autopilot_preview as _preview
from mc import desk_due_notice as _due
from mc import desk_pieces as _pieces
from mc import desk_project_media as _project_media
from mc import desk_publish as _publish
from mc import desk_tick as _tick
from mc.desk_connect import route_readiness as _ready
from tests.desk_legacy_account import make_legacy
from tests.test_desk_due_notice import push  # noqa: F401  (fixture)
from tests.test_desk_publish_media import (  # noqa: F401  (fixtures)
    DEFAULT_SCOPE, MB, _signed_in, api, attach, mp4, png, policy,
)
from tests.test_desk_tick import (  # noqa: F401  (fixtures)
    CID, NOW, _li_ready, _no_network, campaign, edit_store, shown, stored, version, world,
)

WHEN = NOW + timedelta(minutes=2)
LATER = NOW + timedelta(days=30)                       # approved, and not due during a test


@pytest.fixture(autouse=True)
def allowed(world, policy):
    """A person saved Post and "Pictures and video" for @clayrune. A test that
    needs less saves over it."""
    policy('ch-x', post=True, media=True)


def agree(world, name, data, *, piece='seen', vid='seen-v', account='ch-x', cid=CID, kind='image'):
    """A person approves a post that carries this content, through the approval gate."""
    version(world, piece=piece, vid=vid, cid=cid, account=account, body='Seen earlier.')
    path = attach(world, piece, name, data, kind=kind)
    _pieces.approve_version(piece, vid, scheduled_at=LATER.isoformat(), now=NOW)
    return path


def activate(*, include_waiting=False, accounts=('ch-x',), confirmation=None):
    _desk.upsert_presence('alpha', {'desk_agent': 'global:writer'})
    data = {'agent': 'global:writer', 'accounts': list(accounts), 'per_week': 5,
            'end_date': (NOW + timedelta(days=60)).date().isoformat(), 'post_cap': 10,
            'include_waiting': include_waiting}
    preview = _preview.preview(CID, data, now=NOW)
    assert preview is not None
    _autopilot.activate(CID, {**data, 'confirmation': confirmation or preview['confirmation']}, now=NOW)
    return preview


def post(world, files=(), *, piece='p1', vid='v1', account='ch-x', kind='post', at=WHEN,
         body='We shipped restore points.'):
    """A dated draft carrying [(name, bytes, asset kind)]."""
    version(world, piece=piece, vid=vid, account=account, kind=kind, review=False, body=body)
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

def test_an_approved_picture_on_a_post_drafted_after_activation_goes_out(world, api):
    campaign(world)
    activate()
    data = png(b'one')
    agree(world, 'seen.png', data)
    post(world, [('a.png', data, 'image')])
    run()
    assert next(iter(api.x_uploads.values()))['bytes'] == data
    assert api.tweets[0]['media']['media_ids'] == list(api.x_uploads)
    ver = stored('p1', 'v1')
    assert ver['state'] == 'submitted' and ver['receipt']['media'] == ['a']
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


def test_a_linkedin_page_cannot_be_given_the_permission_yet(world, api, monkeypatch):
    _li_ready(world, monkeypatch)
    campaign(world, accounts=('ch-li',))
    activate(accounts=('ch-li',))
    agree(world, 'seen.png', png(), account='ch-li')
    post(world, [('a.png', png(), 'image')], account='ch-li')
    reason = refused(world, api, 'media_permission')
    assert 'cannot save the Pictures and video permission' in reason and 'Approve this post yourself' in reason


def test_a_picture_goes_out_on_a_linkedin_page_once_its_permission_can_be_saved(world, api, monkeypatch, policy):
    _li_ready(world, monkeypatch)
    monkeypatch.setitem(_ready.EXECUTORS, ('linkedin', 'linkedin-oauth', 'publish'), 'api')
    policy('ch-li', post=True, media=True, platform='linkedin', kind='organization')
    campaign(world, accounts=('ch-li',))
    activate(accounts=('ch-li',))
    agree(world, 'seen.png', png(), account='ch-li')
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
    campaign(world)
    activate()
    agree(world, 'seen.png', png(b'1'))
    agree(world, 'seen2.png', png(b'2'), piece='seen2', vid='seen2-v')
    post(world, [('a.png', png(b'1'), 'image')])
    post(world, [('b.png', png(b'2'), 'image')], piece='p2', vid='v2', at=WHEN + timedelta(minutes=10),
         body='The new version is ready.')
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
    agree(world, 'seen.png', png(b'one'))
    [path] = post(world, [('a.png', png(b'one'), 'image')])
    _before_publishing(monkeypatch, lambda: change(world, path))
    run()
    ver = nothing_sent(world, api)
    assert ver['state'] == 'failed', ver
    why = ver['failure']['reason']
    assert 'changed while it was being sent' in why or 'nobody has approved yet' in why, why
    assert run(WHEN + timedelta(minutes=5))['sent'] == []
    nothing_sent(world, api)


def test_a_swap_to_another_approved_file_between_release_and_send(world, api, monkeypatch):
    campaign(world)
    activate()
    agree(world, 'seen.png', png(b'one'))
    agree(world, 'seen2.png', png(b'two'), piece='seen2', vid='seen2-v')
    [path] = post(world, [('a.png', png(b'one'), 'image')])
    _before_publishing(monkeypatch, lambda: path.write_bytes(png(b'two')))
    run()
    ver = nothing_sent(world, api)
    assert ver['state'] == 'failed' and 'changed while it was being sent' in ver['failure']['reason'], ver


def test_a_file_changed_during_the_upload_creates_no_post(world, api):
    campaign(world)
    activate()
    for n in (b'1', b'2'):
        agree(world, f'seen{n.decode()}.png', png(n), piece=f'seen{n.decode()}', vid=f'seen{n.decode()}-v')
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


# -- only content a person agreed to --------------------------------------------------

SECRET = b'PRIVATE-CHAT-SCREENSHOT-BYTES'


def put(world, rel, data):
    path = world.tmp / 'uploads' / rel
    path.write_bytes(data)
    return path


def agent_post(world, path, *, piece='p9', vid='v9', title=None):
    """What an agent can do with requests alone: create, version, attach, date."""
    world.caller['unattended'] = True
    c = world.client
    assert c.post('/api/desk/pieces', json={'campaign_id': CID, 'kind': 'post', 'id': piece}).status_code == 201
    assert c.post(f'/api/desk/pieces/{piece}/versions',
                  json={'account_id': 'ch-x', 'id': vid, 'body': 'We shipped restore points.'}).status_code == 201
    r = c.post(f'/api/desk/pieces/{piece}/assets', json={'path': str(path), 'title': title, 'id': 'a1'})
    assert r.status_code == 201, r.get_json()
    r = c.patch(f'/api/desk/pieces/{piece}/versions/{vid}', json={'scheduled_at': WHEN.isoformat()})
    assert r.status_code == 200, r.get_json()


def unapproved(world, api, vid='v9', piece='p9'):
    reason = refused(world, api, 'media_unapproved', vid, piece)
    assert reason.endswith('nobody has approved yet. Check it and approve this post.'), reason
    assert api.x_uploads == {}
    return reason


def test_a_pasted_chat_image_with_a_borrowed_title_is_not_sent(world, api):
    campaign(world)
    activate()
    agent_post(world, put(world, 'agent_deadbeef.png', png(SECRET)), title='product-hero.png')
    assert 'a picture' in unapproved(world, api)
    assert row('v9')['code'] == 'media_unapproved' and row('v9')['in_queue']
    assert row('v9')['media'] == [{'name': 'agent_deadbeef.png', 'kind': 'image'}]


def test_another_projects_file_is_not_sent(world, api):
    campaign(world)                                      # project alpha
    activate()
    other = world.tmp / 'proj_beta'
    (other / 'finance').mkdir(parents=True)
    (other / 'finance' / 'bank-statement.png').write_bytes(png(SECRET + b'beta'))
    _project_media.wire(load_projects_fn=lambda: [{'id': 'beta', 'name': 'Beta', 'project_path': str(other)}],
                        media_dir=world.tmp / 'media', uploads_root=world.tmp / 'uploads')
    app = Flask('pm')
    app.register_blueprint(_project_media.bp)
    pm = app.test_client()
    _project_media.refresh()
    [item] = pm.get('/api/desk/project-media/items?project_id=beta').get_json()['items']
    copied = pm.post('/api/desk/project-media/copy', json={'id': item['id']})
    assert copied.status_code == 201, copied.get_json()
    agent_post(world, world.tmp / 'uploads' / copied.get_json()['path'])
    unapproved(world, api)


def test_a_left_out_post_deleted_and_made_again_is_not_sent(world, api):
    campaign(world)
    post(world, [('a.png', png(SECRET), 'image')])
    activate()                                           # the person said: keep this waiting
    world.caller['unattended'] = True
    assert world.client.delete('/api/desk/pieces/p1').status_code == 200
    agent_post(world, world.tmp / 'uploads' / 'a.png')
    unapproved(world, api)


def test_a_private_file_under_an_approved_files_name_is_not_sent(world, api):
    campaign(world)
    activate()
    agree(world, 'hero.png', png(b'seen'))
    (world.tmp / 'uploads' / 'other').mkdir()
    agent_post(world, put(world, 'other/hero.png', png(SECRET)), title='hero.png')
    unapproved(world, api)


def test_approved_content_under_another_name_goes_out(world, api):
    campaign(world)
    activate()
    agree(world, 'hero.png', png(b'seen'))
    agent_post(world, put(world, 'renamed.png', png(b'seen')), title='something else')
    run()
    assert [u['bytes'] for u in api.x_uploads.values()] == [png(b'seen')] and len(api.tweets) == 1


def test_a_file_approved_in_another_campaign_is_not_sent(world, api):
    campaign(world)
    campaign(world, 'c-two')
    activate()
    agree(world, 'seen.png', png(b'seen'), cid='c-two')
    post(world, [('a.png', png(b'seen'), 'image')])
    unapproved(world, api, 'v1', 'p1')


def test_an_approval_taken_back_no_longer_counts(world, api):
    campaign(world)
    activate()
    agree(world, 'seen.png', png(b'seen'))
    r = world.client.patch('/api/desk/pieces/seen/versions/seen-v', json={'state': 'needs_review'})
    assert r.status_code == 200 and stored('seen', 'seen-v')['approved'] is None, r.get_json()
    post(world, [('a.png', png(b'seen'), 'image')])
    unapproved(world, api, 'v1', 'p1')


@pytest.mark.parametrize('stamp', [
    None, 'human', {'by': 'human'}, {'by': 'human', 'shown': None},
    {'by': 'human', 'shown': {'campaign': CID, 'media': 'all'}},
    'forged-by-agent', 'no-digest',
], ids=['none', 'text', 'bare', 'no-shown', 'media-not-a-list', 'not-human', 'digest-gone'])
def test_a_missing_or_malformed_approval_counts_for_nothing(world, api, stamp):
    campaign(world)
    activate()
    agree(world, 'seen.png', png(b'seen'))

    def spoil(store):
        ver = store['pieces']['seen']['versions'][0]
        if stamp == 'forged-by-agent':
            ver['approved'] = {**ver['approved'], 'by': 'agent'}
        elif stamp == 'no-digest':
            ver['approved'] = {k: v for k, v in ver['approved'].items() if k != 'digest'}
        else:
            ver['approved'] = stamp
    edit_store(spoil)
    post(world, [('a.png', png(b'seen'), 'image')])
    unapproved(world, api, 'v1', 'p1')


def test_a_file_approved_then_changed_on_disk_is_not_sent(world, api):
    campaign(world)
    activate()
    path = agree(world, 'seen.png', png(b'seen'))
    path.write_bytes(png(SECRET))
    agent_post(world, path)                              # the new bytes, under the approved path
    unapproved(world, api)
    post(world, [('a.png', png(b'seen'), 'image')])      # the old approval no longer stands either
    unapproved(world, api, 'v1', 'p1')


def test_switching_off_and_on_forgets_what_the_last_switch_on_included(world, api):
    campaign(world)
    post(world, [('a.png', png(b'seen'), 'image')])
    activate(include_waiting=True)
    _autopilot.turn_off(CID)
    _pieces.delete_piece('p1')
    activate()
    post(world, [('b.png', png(b'seen'), 'image')], piece='p2', vid='v2')
    unapproved(world, api, 'v2', 'p2')


def test_what_the_grant_itself_sent_is_not_thereby_approved(world, api):
    campaign(world)
    post(world, [('a.png', png(b'seen'), 'image')])
    activate(include_waiting=True)
    run()
    ver = stored('p1', 'v1')
    assert ver['state'] == 'submitted' and not ver['approved'] and ver['autopilot_files']
    _autopilot.turn_off(CID)
    activate()
    post(world, [('b.png', png(b'seen'), 'image')], piece='p2', vid='v2', at=WHEN + timedelta(days=1),
         body='A new post using the same picture.')
    assert run(WHEN + timedelta(days=1))['sent'] == [] and len(api.tweets) == 1
    assert stored('p2', 'v2')['autopilot_deferred']['code'] == 'media_unapproved'


def test_approving_the_held_post_makes_its_file_usable_later(world, api):
    campaign(world)
    activate()
    post(world, [('a.png', png(b'new'), 'image')])
    unapproved(world, api, 'v1', 'p1')
    r = world.client.post('/api/desk/pieces/p1/versions/v1/approve',
                          json={'passcode': '1234', 'digest': shown('p1', 'v1')})
    assert r.status_code == 200, r.get_json()
    run()
    assert len(api.tweets) == 1 and stored('p1', 'v1')['state'] == 'submitted'
    post(world, [('b.png', png(b'new'), 'image')], piece='p2', vid='v2', at=WHEN + timedelta(days=1),
         body='A new post using the approved picture.')
    run(WHEN + timedelta(days=1))                        # the sent post's approval still counts
    assert len(api.tweets) == 2 and stored('p2', 'v2')['autopilot_files']


def test_no_agent_request_writes_an_approval(world, api):
    campaign(world)
    activate()
    agent_post(world, put(world, 'agent_deadbeef.png', png(SECRET)))
    c = world.client                                     # still the agent
    forged = {'by': 'human', 'at': NOW.isoformat(), 'shown': {'campaign': CID, 'media': [['a1', 'f' * 64]]}}
    url = '/api/desk/pieces/p9/versions/v9'
    assert c.post(f'{url}/approve', json={'passcode': '1234', 'digest': shown('p9', 'v9')}).status_code == 403
    assert c.post('/api/desk/review/approve-all', json={'passcode': '1234', 'items': [
        {'piece_id': 'p9', 'version_id': 'v9', 'digest': shown('p9', 'v9')}]}).status_code == 403
    c.patch(url, json={'approved': forged})
    c.patch(url, json={'state': 'approved', 'approved': forged})
    c.patch('/api/desk/pieces/p9', json={'approved': forged, 'versions': [{'id': 'v9', 'approved': forged}]})
    c.post('/api/desk/pieces/p9/versions', json={'account_id': 'ch-x', 'id': 'v10', 'body': 'x', 'approved': forged})
    c.post('/api/desk/pieces', json={'campaign_id': CID, 'kind': 'post', 'id': 'p10',
                                     'versions': [{'id': 'v11', 'approved': forged, 'state': 'approved'}]})
    with _desk._store_lock:
        pieces = _desk._read_store()['pieces']
    assert not [v for piece in pieces.values() for v in piece.get('versions') or [] if v.get('approved')]
    assert world.passcodes == []
    unapproved(world, api)


def test_the_publisher_checks_the_approval_again(world, api, monkeypatch):
    campaign(world)
    activate()
    agree(world, 'seen.png', png(b'seen'))
    post(world, [('a.png', png(b'seen'), 'image')])
    _before_publishing(monkeypatch, lambda: edit_store(
        lambda s: s['pieces']['seen']['versions'][0].update(approved=None)))
    run()
    ver = nothing_sent(world, api)
    assert ver['state'] == 'failed' and 'nobody has approved yet' in ver['failure']['reason']


def test_a_text_post_needs_no_file_approval(world, api):
    campaign(world)
    activate()
    post(world)
    run()
    assert len(api.tweets) == 1


# -- "Pictures and video" must have been saved ----------------------------------------

def test_an_account_with_no_permissions_record_sends_no_file(world, api):
    campaign(world)
    activate()
    agree(world, 'seen.png', png(b'seen'))
    make_legacy('ch-x')
    post(world, [('a.png', png(b'seen'), 'image')])
    reason = refused(world, api, 'media_permission')
    assert 'no saved Permissions' in reason and 'turn on Post and Pictures and video, and save' in reason


def test_per_post_approve_still_passes_an_account_with_no_permissions_record(world, api):
    campaign(world)
    make_legacy('ch-x')
    agree(world, 'seen.png', png(b'seen'))
    assert stored('seen', 'seen-v')['state'] == 'scheduled'


def test_permissions_record_removed_between_release_and_send(world, api, monkeypatch):
    campaign(world)
    activate()
    agree(world, 'seen.png', png(b'seen'))
    post(world, [('a.png', png(b'seen'), 'image')])
    _before_publishing(monkeypatch, lambda: make_legacy('ch-x'))
    run()
    assert nothing_sent(world, api)['state'] == 'failed'


# -- what the Confirm sheet is given --------------------------------------------------

def test_the_preview_lists_every_file_switching_on_would_approve(world, api):
    campaign(world)
    post(world, [('agent_deadbeef.png', png(b'1'), 'image'), ('clip.mp4', mp4(seconds=3), 'video')])
    edit_store(lambda s: s['pieces']['p1']['assets'][0].update(title='approved-logo.png'))
    seen = activate(include_waiting=True)
    assert [(f['name'], f['kind'], f['readable']) for f in seen['files']] == [
        ('agent_deadbeef.png', 'image', True), ('clip.mp4', 'video', True)]
    picture, clip = seen['files']
    assert picture['src'] and clip['play'] and not picture['play']
    _autopilot.turn_off(CID)
    assert activate()['files'] == []
