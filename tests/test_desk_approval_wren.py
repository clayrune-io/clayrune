"""Wren's three C12 sequences, each of which published before the approval digest.

Written against the HTTP routes only and with the request the page sends, so the
file runs unchanged on the commit that had the holes (c5240d03), where all three
fail: there `approvalDigest` is absent and the page sent `{}` / `body_sha`.
"""
import pytest

from mc import desk_assisted_post as _assisted
from mc import desk_pieces as _pieces
from tests.test_desk_review_queue import ALL, DASHBOARD, loose, url
from tests.test_desk_tick import (  # noqa: F401  (fixtures)
    _no_network, campaign, edit_store, stored, version, world,
)


def shown(piece, vid):
    return next(v for v in _pieces.get_piece(piece)['versions'] if v['id'] == vid)


def test_card_approve_cannot_post_text_the_person_never_saw(world):
    piece, vid = loose(world)
    seen = shown(piece, vid)                                  # the card is on screen
    world.caller['unattended'] = True
    assert world.client.patch(url(piece, vid), json={'body': 'Rewritten behind your back.'}).status_code == 200
    world.caller['unattended'] = False
    body = {'digest': seen['approvalDigest']} if 'approvalDigest' in seen else {}
    reply = world.client.post(url(piece, vid, '/approve'), json=body, headers=DASHBOARD)
    assert reply.status_code == 409, reply.get_json()
    assert world.wire.posts == [] and stored(piece, vid)['approved'] is None


def test_approve_all_cannot_drop_a_post_out_of_its_unstarted_campaign(world):
    campaign(world, start=False)
    piece, vid = version(world)
    seen = shown(piece, vid)
    item = {'piece_id': piece, 'version_id': vid, 'account_id': seen['channelId'], 'scheduled_at': None}
    item.update({'digest': seen['approvalDigest']} if 'approvalDigest' in seen else {'body_sha': seen['bodySha']})
    assert world.client.patch(f'/api/desk/pieces/{piece}', json={'campaign_id': None},
                              headers=DASHBOARD).status_code == 200
    assert world.client.post(ALL, json={'passcode': 'p', 'items': [item]}).status_code == 200
    assert world.wire.posts == [] and stored(piece, vid)['approved'] is None


def test_assisted_posting_refuses_a_file_swapped_after_approval(world):
    from mc import desk_accounts
    desk_accounts.create_account('instagram', '@clayrune', account_id='ch-ig')
    piece, vid = loose(world, account='ch-ig')
    media = world.tmp / 'uploads' / 'a.png'
    media.write_bytes(b'the approved picture')
    edit_store(lambda s: s['pieces'][piece].update(
        assets=[{'id': 'a1', 'kind': 'image', 'title': 'a', 'path': str(media)}]))
    seen = shown(piece, vid)
    body = {'digest': seen['approvalDigest']} if 'approvalDigest' in seen else {}
    assert world.client.post(url(piece, vid, '/approve'), json=body).status_code == 200
    _assisted.approved_post(piece, vid)                       # as approved: it opens
    media.write_bytes(b'a different picture')
    with pytest.raises(_assisted.AssistedError):
        _assisted.approved_post(piece, vid)
