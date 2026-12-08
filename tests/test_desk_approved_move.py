"""A person may move an approved post to another day and it stays approved.

The stamp's time follows the move, the post goes out at the new time and not
before, and nobody else may move it to another day. Reuses the tick tests'
world: fake vault, recorded transport, no network.
"""
from datetime import timedelta

import pytest

from mc import desk as _desk
from mc import desk_release_stamp as _stamp
from mc import desk_tick as _tick
from tests.test_desk_approval_digest import approve, digest_of, old_stamp, scheduled
from tests.test_desk_review_queue import DASHBOARD, LATER, loose, url
from tests.test_desk_tick import _no_network, stored, world  # noqa: F401  (fixtures)

ANOTHER_DAY = '2027-01-08T16:00:00+00:00'


def move(w, piece, vid, when, headers=DASHBOARD):
    return w.client.patch(url(piece, vid), json={'scheduled_at': when}, headers=headers)


def at(when, **plus):
    return _desk._parse_dt(when) + timedelta(**plus)


def test_a_persons_move_to_another_day_keeps_the_approval_and_sends_then(world):
    piece, vid, _ = scheduled(world)
    approved_at = stored(piece, vid)['approved']['at']
    reply = move(world, piece, vid, ANOTHER_DAY)
    assert reply.status_code == 200, reply.get_json()
    ver = stored(piece, vid)
    assert ver['state'] == 'scheduled' and ver['approved']['by'] == 'human'
    assert ver['approved']['at'] == approved_at
    assert ver['approved']['shown']['time'] == _stamp.instant(ANOTHER_DAY)
    assert ver['approved']['digest'] == digest_of(piece, vid)
    assert _tick.run_once(at(LATER, hours=2))['sent'] == [] and world.wire.posts == []
    out = _tick.run_once(at(ANOTHER_DAY))
    assert out['sent'] == [vid] and out['withdrawn'] == []


def test_a_waiting_hand_posting_task_moves_with_the_post(world):
    """The "Time passed" case: the task was handed out and the person moves it on."""
    piece, vid, _ = scheduled(world, media=True)
    assert _tick.run_once(at(LATER, hours=2))['manual'] == [vid]
    assert stored(piece, vid)['state'] == 'approved' and stored(piece, vid)['manual']
    reply = move(world, piece, vid, ANOTHER_DAY)
    assert reply.status_code == 200, reply.get_json()
    ver = stored(piece, vid)
    assert ver['state'] == 'scheduled' and not ver.get('manual') and ver['approved']['by'] == 'human'
    assert _tick.run_once(at(ANOTHER_DAY, hours=-1))['manual'] == []
    assert _tick.run_once(at(ANOTHER_DAY))['manual'] == [vid]


def test_a_move_does_not_send_a_post_that_was_waiting_as_approved(world):
    """The tick sends an `approved` version at once, so a moved one is `scheduled`."""
    piece, vid = loose(world, when=LATER)
    approve(world, piece, vid, digest=digest_of(piece, vid))
    from tests.test_desk_tick import edit_store
    edit_store(lambda s: s['pieces'][piece]['versions'][0].update(state='approved'))
    assert move(world, piece, vid, ANOTHER_DAY).status_code == 200
    assert stored(piece, vid)['state'] == 'scheduled'
    assert _tick.run_once(at(LATER))['sent'] == [] and world.wire.posts == []


@pytest.mark.parametrize('caller, status', [
    ('agent', 409),         # no page Origin: an attended agent or the Desk chat
    ('unattended', 403),
])
def test_nobody_but_a_person_moves_it_to_another_day(world, caller, status):
    piece, vid, _ = scheduled(world)
    before = stored(piece, vid)
    if caller == 'unattended':
        world.caller['unattended'] = True
    reply = move(world, piece, vid, ANOTHER_DAY, headers=DASHBOARD if caller == 'unattended' else {})
    assert reply.status_code == status, reply.get_json()
    assert stored(piece, vid) == before


@pytest.mark.parametrize('when', ['2020-01-01T00:00:00+00:00', None], ids=['past', 'no time'])
def test_a_person_cannot_move_it_into_the_past_or_clear_it(world, when):
    piece, vid, _ = scheduled(world)
    before = stored(piece, vid)
    reply = move(world, piece, vid, when)
    assert reply.status_code == 409, reply.get_json()
    assert stored(piece, vid) == before


@pytest.mark.parametrize('age', ['current stamp', 'stamp from before the digest'])
def test_an_agents_same_day_move_sends_it_back_to_review_whatever_the_stamps_age(world, age):
    """Only a person's move carries an approval. A stamp with no `shown` records no
    time to compare, so the move itself has to withdraw it."""
    piece, vid, _ = scheduled(world)
    if age != 'current stamp':
        old_stamp(piece, vid)
    later_that_day = at(LATER, minutes=15).isoformat()
    reply = move(world, piece, vid, later_that_day, headers={})
    assert reply.status_code == 200, reply.get_json()
    ver = stored(piece, vid)
    assert ver['state'] == 'needs_review' and ver['approved'] is None
    assert ver['failure']['reason'] == _stamp.TIME_CHANGED
    assert _tick.run_once(at(LATER, hours=2))['sent'] == [] and world.wire.posts == []


def test_a_persons_move_keeps_an_approval_from_before_the_digest(world):
    piece, vid, _ = scheduled(world)
    old_stamp(piece, vid)
    before = stored(piece, vid)['approved']
    assert move(world, piece, vid, ANOTHER_DAY).status_code == 200
    assert stored(piece, vid)['state'] == 'scheduled' and stored(piece, vid)['approved'] == before
    assert _tick.run_once(at(ANOTHER_DAY))['sent'] == [vid]
