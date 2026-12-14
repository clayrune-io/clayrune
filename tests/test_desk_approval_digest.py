"""One approval digest for every approve path and everything that sends.

What a person was shown (text, account, time, campaign, pictures and video) is
what they approve, what the stamp records and what may go out. Reuses the tick
tests' world: fake vault, recorded transport, no network.
"""
from datetime import timedelta

import pytest

from mc import desk as _desk
from mc import desk_assisted_post as _assisted
from mc import desk_pieces as _pieces
from mc import desk_publish as _publish
from mc import desk_release_stamp as _stamp
from mc import desk_tick as _tick
from tests.test_desk_review_queue import DASHBOARD, LATER, approve_all, listed, loose, url
from tests.test_desk_tick import (  # noqa: F401  (fixtures)
    CID, NOW, _no_network, campaign, edit_store, stored, version, world,
)

TEXT = 'A post of its own.'
LATER_SAME_DAY = '2027-01-05T19:00:00+00:00'


def due():
    return _desk._parse_dt(LATER) + timedelta(hours=2)


def attach(w, piece, name='a.png', data=b'the approved picture', aid='a1'):
    media = w.tmp / 'uploads' / name
    media.write_bytes(data)
    edit_store(lambda s: s['pieces'][piece].setdefault('assets', []).append(
        {'id': aid, 'kind': 'image', 'title': aid, 'path': str(media)}))
    return media


def digest_of(piece, vid):
    return next(v for v in _pieces.get_piece(piece)['versions'] if v['id'] == vid)['approvalDigest']


def approve(w, piece, vid, status=200, **body):
    reply = w.client.post(url(piece, vid, '/approve'), json=body, headers=DASHBOARD)
    assert reply.status_code == status, reply.get_json()
    return reply.get_json()


def scheduled(w, *, media=False, account=None):
    """Media needs a hand-posted account: the publisher sends text only."""
    piece, vid = loose(w, account=account or ('ch-blog' if media else 'ch-x'), when=LATER)
    path = attach(w, piece) if media else None
    approve(w, piece, vid, digest=digest_of(piece, vid))
    assert stored(piece, vid)['state'] == 'scheduled'
    return piece, vid, path


def old_stamp(piece, vid):
    """The shape approvals had before the digest: no `shown`, no `digest`."""
    def strip(store):
        stamp = store['pieces'][piece]['versions'][0]['approved']
        for key in ('shown', 'digest'):
            stamp.pop(key)
    edit_store(strip)


def item(vid, **over):
    return {'id': vid, 'platform': 'x', 'body': TEXT, 'campaign_id': None, 'account_id': 'ch-x', **over}


# -- the request ----------------------------------------------------------------------

@pytest.mark.parametrize('body', [{}, {'digest': ''}, {'digest': 7}, {'scheduled_at': None},
                                  {'body_sha': 'x' * 16}])
def test_approve_without_a_digest_is_400(world, body):
    piece, vid = loose(world)
    approve(world, piece, vid, status=400, **body)
    assert stored(piece, vid)['approved'] is None and world.wire.posts == []


def test_approve_all_without_a_digest_is_400_and_approves_none(world):
    first = loose(world)
    second = loose(world, piece='p2', vid='v2')
    items = listed(first, second)
    del items[1]['digest']
    approve_all(world, items, status=400)
    assert stored(*first)['approved'] is None and world.wire.posts == []


@pytest.mark.parametrize('change', [
    lambda w, p, v: _pieces.update_version(p, v, {'body': 'Rewritten.'}),
    lambda w, p, v: _pieces.update_version(p, v, {'account_id': 'ch-li'}),
    lambda w, p, v: _pieces.update_version(p, v, {'scheduled_at': LATER_SAME_DAY}),
    lambda w, p, v: _pieces.update_version(p, v, {'scheduled_at': None}),
    lambda w, p, v: edit_store(lambda s: s['pieces'][p].update(campaign_id=CID)),
    lambda w, p, v: attach(w, p, 'b.png', aid='a2'),
    lambda w, p, v: (w.tmp / 'uploads' / 'a.png').write_bytes(b'another picture entirely'),
    lambda w, p, v: edit_store(lambda s: s['pieces'][p].update(assets=[])),
], ids=['text', 'account', 'time', 'no time', 'campaign', 'attachment added', 'file content',
        'attachment removed'])
def test_a_version_that_changed_after_it_was_shown_is_409_and_nothing_happens(world, change):
    piece, vid = loose(world, when=LATER)
    attach(world, piece)
    seen = digest_of(piece, vid)
    change(world, piece, vid)
    out = approve(world, piece, vid, status=409, digest=seen)
    assert out['code'] == 'changed_since_shown' and 'changed since you looked' in out['error']
    assert stored(piece, vid)['approved'] is None and stored(piece, vid)['state'] == 'needs_review'
    assert world.wire.posts == []


def test_the_stamp_records_the_digest_of_what_was_approved(world):
    piece, vid, _ = scheduled(world, media=True)
    stamp = stored(piece, vid)['approved']
    assert stamp['digest'] == digest_of(piece, vid) == _stamp.digest(stamp['shown'])
    assert [m[0] for m in stamp['shown']['media']] == ['a1'] and stamp['shown']['campaign'] is None


def test_approve_now_stamps_the_time_it_goes_out_at(world):
    piece, vid = loose(world, when=LATER)
    approve(world, piece, vid, digest=digest_of(piece, vid), scheduled_at=None)
    assert stored(piece, vid)['approved']['shown']['time'] is None
    assert world.wire.posts == [('x', TEXT)]


def test_an_unreadable_attachment_cannot_be_approved(world):
    piece, vid = loose(world)
    attach(world, piece).unlink()
    out = approve(world, piece, vid, status=409, digest=digest_of(piece, vid))
    assert 'cannot be read' in out['error'] and stored(piece, vid)['approved'] is None


# -- everything that sends ------------------------------------------------------------

def test_the_tick_sends_a_changed_attachment_back_to_review(world):
    piece, vid, media = scheduled(world, media=True)
    assert media is not None
    media.write_bytes(b'swapped after approval')
    out = _tick.run_once(due())
    assert out['withdrawn'] == [vid] and out['manual'] == [] and out['sent'] == []
    ver = stored(piece, vid)
    assert ver['state'] == 'needs_review' and ver['approved'] is None and not ver.get('manual')
    assert ver['failure']['reason'] == _stamp.MEDIA_CHANGED


def test_the_publisher_refuses_a_changed_attachment(world):
    piece, vid, media = scheduled(world, media=True)
    assert media is not None
    media.write_bytes(b'swapped after approval')
    with pytest.raises(_publish.PublishError, match='picture or video'):
        _publish.publish(item(vid, account_id='ch-blog'))
    with pytest.raises(_pieces.PieceError, match='picture or video'):
        _pieces.transition_version(piece, vid, to='sending', expect='scheduled')
    assert world.wire.posts == []


def test_the_publisher_refuses_a_changed_attachment_on_a_campaign_post(world):
    campaign(world)
    piece, vid = version(world, account='ch-blog')
    media = attach(world, piece)
    approve(world, piece, vid, digest=digest_of(piece, vid), scheduled_at=LATER)
    media.write_bytes(b'swapped after approval')
    with pytest.raises(_publish.PublishError, match='picture or video'):
        _publish.publish(item(vid, platform='x', account_id='ch-blog', campaign_id=CID,
                              body='We shipped restore points.'))


def test_assisted_posting_refuses_a_changed_attachment_and_returns_it_to_review(world):
    from mc import desk_accounts
    desk_accounts.create_account('instagram', '@clayrune', account_id='ch-ig')
    piece, vid = loose(world, account='ch-ig')
    media = attach(world, piece)
    approve(world, piece, vid, digest=digest_of(piece, vid))
    media.write_bytes(b'swapped after approval')
    with pytest.raises(_assisted.AssistedError, match='picture or video') as e:
        _assisted.approved_post(piece, vid)
    assert e.value.code == 'changed_after_approval'
    assert stored(piece, vid)['state'] == 'needs_review' and stored(piece, vid)['approved'] is None


@pytest.mark.parametrize('change, reason', [
    (lambda s, p: s['pieces'][p].update(campaign_id=CID), _stamp.CAMPAIGN_CHANGED),
    (lambda s, p: s['pieces'][p]['versions'][0].update(scheduled_at=LATER_SAME_DAY), _stamp.TIME_CHANGED),
], ids=['campaign', 'time'])
def test_the_tick_names_what_changed(world, change, reason):
    piece, vid, _ = scheduled(world)
    edit_store(lambda s: change(s, piece))
    assert _tick.run_once(due())['withdrawn'] == [vid]
    assert stored(piece, vid)['failure']['reason'] == reason and world.wire.posts == []


def test_moving_a_post_to_another_campaign_says_the_campaign_changed(world):
    campaign(world)
    piece, vid, _ = scheduled(world)
    reply = world.client.patch(f'/api/desk/pieces/{piece}', json={'campaign_id': CID}, headers=DASHBOARD)
    assert reply.status_code == 200, reply.get_json()
    ver = stored(piece, vid)
    assert ver['state'] == 'needs_review' and ver['failure']['reason'] == _stamp.CAMPAIGN_CHANGED


def test_a_persons_move_within_the_day_keeps_the_approval(world):
    piece, vid, _ = scheduled(world)
    reply = world.client.patch(url(piece, vid), json={'scheduled_at': LATER_SAME_DAY}, headers=DASHBOARD)
    assert reply.status_code == 200, reply.get_json()
    assert stored(piece, vid)['state'] == 'scheduled'
    out = _tick.run_once(_desk._parse_dt(LATER_SAME_DAY))
    assert out['sent'] == [vid] and out['withdrawn'] == []


def test_an_agent_chats_move_returns_the_post_to_review(world):
    piece, vid, _ = scheduled(world)
    reply = world.client.patch(url(piece, vid), json={'scheduled_at': LATER_SAME_DAY})   # no page Origin
    assert reply.status_code == 200, reply.get_json()
    ver = stored(piece, vid)
    assert ver['state'] == 'needs_review' and ver['failure']['reason'] == _stamp.TIME_CHANGED
    assert _tick.run_once(due())['sent'] == [] and world.wire.posts == []


# -- approvals made before the media were covered ----------------------------------------

def test_an_old_stamp_with_attachments_goes_back_to_review_and_is_not_rewritten(world):
    piece, vid, _ = scheduled(world, media=True)
    old_stamp(piece, vid)
    before = dict(stored(piece, vid)['approved'])
    with pytest.raises(_publish.PublishError, match='approve it again'):
        _publish.publish(item(vid, account_id='ch-blog'))
    assert stored(piece, vid)['approved'] == before
    out = _tick.run_once(NOW)                               # not due yet: still moved
    assert out['withdrawn'] == [vid]
    ver = stored(piece, vid)
    assert ver['state'] == 'needs_review' and ver['failure']['reason'] == _stamp.APPROVE_AGAIN_FOR_MEDIA
    assert world.wire.posts == []


def test_an_old_stamp_without_attachments_still_goes_out_untouched(world):
    piece, vid, _ = scheduled(world)
    old_stamp(piece, vid)
    before = dict(stored(piece, vid)['approved'])
    out = _tick.run_once(due())
    assert out['sent'] == [vid] and out['withdrawn'] == [] and world.wire.posts == [('x', TEXT)]
    assert stored(piece, vid)['approved'] == before


# -- Approve all ----------------------------------------------------------------------

def test_approve_all_answers_per_version_and_stamps_nothing_it_skipped(world):
    campaign(world, 'camp-draft', start=False)
    _desk.update_campaign('camp-draft', {'state': 'paused'})
    good = loose(world, piece='p1', vid='v1')
    changed = loose(world, piece='p2', vid='v2')
    unstarted = version(world, piece='p3', vid='v3', cid='camp-draft')
    swapped = loose(world, piece='p4', vid='v4')
    media = attach(world, swapped[0], 'd.png')
    items = listed(good, changed, unstarted, swapped)
    _pieces.update_version(*changed, {'body': 'Rewritten.'})
    media.write_bytes(b'swapped after the list was built')
    out = approve_all(world, items)['results']
    assert [(r['version_id'], r['result']) for r in out] == [
        ('v1', 'approved'), ('v2', 'skipped'), ('v3', 'skipped'), ('v4', 'skipped')]
    assert all(r['reason'] for r in out[1:]) and 'not active' in out[2]['reason']
    for ref in (changed, unstarted, swapped):
        assert stored(*ref)['approved'] is None and stored(*ref)['state'] == 'needs_review'
    assert len(world.wire.posts) == 1


def test_one_passcode_covers_the_list(world):
    approve_all(world, listed(loose(world), loose(world, piece='p2', vid='v2')))
    assert world.passcodes == ['p']


def test_the_list_carries_what_x_charges(world):
    piece, vid = loose(world)
    link = loose(world, piece='p2', vid='v2', body='Read https://clayrune.io today.')
    assert _pieces.get_piece(piece)['versions'][0]['xPostPrice'] == _tick.X_POST_COST
    assert _pieces.get_piece(link[0])['versions'][0]['xPostPrice'] == _tick.X_LINK_POST_COST
