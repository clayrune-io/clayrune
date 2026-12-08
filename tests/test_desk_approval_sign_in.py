"""An approval covers where the account posts (Wren's second review, finding 2).

The first test is her sequence over the HTTP routes with the request the page
sends: on 59cf1bd3 the post stayed scheduled and assisted posting opened it under
the other sign-in.
"""
import pytest

from mc import desk as _desk
from mc import desk_accounts as _accounts
from mc import desk_assisted_post as _assisted
from mc import desk_pieces as _pieces
from mc import desk_release_stamp as _stamps
from mc import desk_tick as _tick
from tests.test_desk_review_queue import DASHBOARD, loose, url
from tests.test_desk_tick import (  # noqa: F401  (fixtures)
    _no_network, edit_store, stored, world,
)

CHANGED = 'this account now signs in as something else; approve the post again'


def digest_of(piece, vid):
    return next(v for v in _pieces.get_piece(piece)['versions'] if v['id'] == vid)['approvalDigest']


def instagram(world):
    _accounts.create_account('instagram', '@clayrune', account_id='ch-ig')
    piece, vid = loose(world, account='ch-ig')
    media = world.tmp / 'uploads' / 'a.png'
    media.write_bytes(b'the approved picture')
    edit_store(lambda s: s['pieces'][piece].update(
        assets=[{'id': 'a1', 'kind': 'image', 'title': 'a', 'path': str(media)}]))
    return piece, vid


def approve(world, piece, vid):
    reply = world.client.post(url(piece, vid, '/approve'), json={'digest': digest_of(piece, vid)},
                              headers=DASHBOARD)
    assert reply.status_code == 200, reply.get_json()


def patch_account(world, account_id, **fields):
    reply = world.client.patch(f'/api/desk/accounts/{account_id}', json=fields, headers=DASHBOARD)
    assert reply.status_code == 200, reply.get_json()


def test_a_profile_switch_after_approval_does_not_go_out_under_the_other_sign_in(world):
    piece, vid = instagram(world)
    approve(world, piece, vid)
    patch_account(world, 'ch-ig', browser_profile='someone-else')
    with pytest.raises(_assisted.AssistedError):
        _assisted.approved_post(piece, vid)
    assert stored(piece, vid)['state'] == 'needs_review'
    assert stored(piece, vid)['approved'] is None
    assert stored(piece, vid)['failure']['reason'] == CHANGED


def switch_behind_the_routes(account_id, **fields):
    """A writer that is not the account PATCH: only the stamp can catch it."""
    edit_store(lambda s: s['accounts'][account_id].update(fields))


def test_assisted_posting_refuses_a_stamp_made_for_another_profile(world):
    piece, vid = instagram(world)
    approve(world, piece, vid)
    switch_behind_the_routes('ch-ig', browser_profile='someone-else')
    with pytest.raises(_assisted.AssistedError) as e:
        _assisted.approved_post(piece, vid)
    assert str(e.value) == CHANGED and e.value.code == 'changed_after_approval'
    assert stored(piece, vid)['state'] == 'needs_review'


@pytest.mark.parametrize('field,value', [('identity', '@another'), ('platform', 'linkedin')])
def test_the_tick_sends_it_back_to_review_when_the_handle_or_platform_changed(world, field, value):
    piece, vid = loose(world, when='2099-01-01T10:00:00+00:00')
    approve(world, piece, vid)
    account = stored(piece, vid)['account_id']
    switch_behind_the_routes(account, **{field: value})
    _tick.run_once()
    assert stored(piece, vid)['state'] == 'needs_review'
    assert stored(piece, vid)['failure']['reason'] == CHANGED
    assert world.wire.posts == []


def test_the_publisher_refuses_a_different_credential_name(world):
    piece, vid = loose(world, when='2099-01-01T10:00:00+00:00')
    approve(world, piece, vid)
    record = stored(piece, vid)
    account = record['account_id']
    assert record['approved']['shown']['sign_in']['credential'] == 'oauth.x'
    switch_behind_the_routes(account, capability='direct', credentials={'oauth_vault': 'oauth.x.other'})
    item = {'id': vid, 'account_id': account, 'platform': 'x',
            'body': _pieces._effective_body(_desk._read_store()['pieces'][piece], record)}
    assert _stamps.item_refusal({**item, 'campaign_id': None}, required=True) == CHANGED


def test_a_sign_in_change_between_the_card_and_the_click_is_refused(world):
    piece, vid = instagram(world)
    seen = digest_of(piece, vid)
    switch_behind_the_routes('ch-ig', browser_profile='someone-else')
    reply = world.client.post(url(piece, vid, '/approve'), json={'digest': seen}, headers=DASHBOARD)
    assert reply.status_code == 409 and stored(piece, vid)['approved'] is None


def test_a_label_change_keeps_the_approval(world):
    piece, vid = instagram(world)
    approve(world, piece, vid)
    patch_account(world, 'ch-ig', label='Our pictures')
    assert stored(piece, vid)['approved'] is not None
    assert _assisted.approved_post(piece, vid)['profile'] != 'someone-else'


def old_stamp(piece, vid):
    """The shape written before approvals recorded anything but text and account."""
    edit_store(lambda s: [v.update(approved={k: v['approved'][k] for k in ('at', 'by', 'account_id', 'body_sha')})
                          for v in s['pieces'][piece]['versions'] if v['id'] == vid])


def test_an_old_text_only_approval_is_kept_when_nothing_can_be_compared(world):
    piece, vid = loose(world, when='2099-01-01T10:00:00+00:00')
    approve(world, piece, vid)
    old_stamp(piece, vid)
    _tick.run_once()
    assert stored(piece, vid)['state'] == 'scheduled'


def test_an_old_approval_is_withdrawn_when_the_change_is_made(world):
    _accounts.create_account('instagram', '@clayrune', account_id='ch-ig')
    piece, vid = loose(world, account='ch-ig', when='2099-01-01T10:00:00+00:00')
    approve(world, piece, vid)
    old_stamp(piece, vid)
    patch_account(world, 'ch-ig', browser_profile='someone-else')
    assert stored(piece, vid)['state'] == 'needs_review'
    assert stored(piece, vid)['failure']['reason'] == CHANGED
