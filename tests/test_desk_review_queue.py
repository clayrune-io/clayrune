"""C12: a post with no campaign is released by its own approval, and Approve all.

The four gates, each pinned by name:
  G1  nothing is scheduled or published without a human stamp on that exact text
      and account;
  G2  both approve routes are passcode-gated and refuse an unattended caller
      before any lookup;
  G3  a post with a campaign still passes every campaign check;
  G4  the account checks apply with or without a campaign.

Reuses the tick tests' world: fake vault, recorded transport, no network.
"""
import pytest
from flask import jsonify

from mc import desk as _desk
from mc import desk_assisted_post as _assisted
from mc import desk_pieces as _pieces
from mc import desk_publish as _publish
from mc import desk_review_queue as _queue
from mc import desk_tick as _tick
from mc.blueprints import desk_routes
from tests.test_desk_tick import (  # noqa: F401  (fixtures)
    CID, NOW, _no_network, campaign, edit_store, ledger, stored, version, world,
)

ALL = '/api/desk/review/approve-all'
DASHBOARD = {'Origin': 'http://localhost'}      # what the page's own fetch carries
LATER = '2027-01-05T18:00:00+00:00'


def loose(w, *, account='ch-x', body='A post of its own.', piece='p1', vid='v1', when=None):
    """A post with no campaign, waiting for review."""
    _pieces.create_piece(None, 'post', 'Loose', piece_id=piece, project_id='alpha',
                         load_project=desk_routes.load_project)
    _pieces.add_version(piece, account, body=body, version_id=vid)
    patch = {'state': 'needs_review'}
    if when:
        patch['scheduled_at'] = when
    _pieces.update_version(piece, vid, patch)
    return piece, vid


def url(piece, vid, tail=''):
    return f'/api/desk/pieces/{piece}/versions/{vid}{tail}'


def listed(*refs):
    """What the page sends: each post as it was just shown."""
    out = []
    for piece, vid in refs:
        v = next(v for v in _pieces.get_piece(piece)['versions'] if v['id'] == vid)
        out.append({'piece_id': piece, 'version_id': vid, 'digest': v['approvalDigest']})
    return out


def approve(w, piece, vid, **body):
    """The single route, with the request the page sends."""
    digest = listed((piece, vid))[0]['digest']
    return w.client.post(url(piece, vid, '/approve'), json={'digest': digest, **body}, headers=DASHBOARD)


def approve_all(w, items, status=200):
    reply = w.client.post(ALL, json={'passcode': 'p', 'items': items})
    assert reply.status_code == status, reply.get_json()
    return reply.get_json()


# -- no campaign: schedule, publish, assisted, posted -------------------------------

def test_a_post_with_no_campaign_publishes_on_approval_with_ledger_and_receipt(world):
    piece, vid = loose(world)
    reply = approve(world, piece, vid, scheduled_at=None)
    assert reply.status_code == 200, reply.get_json()
    assert stored(piece, vid)['state'] == 'verified_published'
    assert world.wire.posts == [('x', 'A post of its own.')]
    assert _publish.get_receipt(vid)['post_id'] == 'x1'
    assert not _publish.get_receipt(vid)['ledger_pending']
    row, = ledger()
    assert row['campaign_id'] is None and row['project_id'] == 'alpha' and row['piece_id'] == piece


def test_a_post_with_no_campaign_schedules_and_the_tick_sends_it(world):
    piece, vid = loose(world, when=LATER)
    assert approve(world, piece, vid).status_code == 200
    assert stored(piece, vid)['state'] == 'scheduled' and world.wire.posts == []
    assert _tick.run_once(NOW)['sent'] == []
    out = _tick.run_once(_desk._parse_dt(LATER))
    assert out['sent'] == [vid] and not out['errors'] and len(world.wire.posts) == 1


def test_a_post_with_no_campaign_has_no_cadence(world):
    for n in range(7):
        piece, vid = loose(world, piece=f'p{n}', vid=f'v{n}', body=f'Post {n}.')
        _tick.approve_and_send(piece, vid, now=NOW)
        assert stored(piece, vid)['state'] == 'verified_published'
    assert len(world.wire.posts) == 7


def test_a_manual_post_with_no_campaign_gets_a_task_and_can_be_marked_posted(world):
    piece, vid = loose(world, account='ch-blog')
    _tick.approve_and_send(piece, vid, now=NOW)
    assert stored(piece, vid)['manual']['copy_text'] == 'A post of its own.'
    reply = world.client.post(url(piece, vid, '/posted'), json={'url': 'https://clayrune.io/blog/a'})
    assert reply.status_code == 200, reply.get_json()
    assert stored(piece, vid)['state'] == 'you_reported'
    row, = ledger()
    assert row['campaign_id'] is None and row['project_id'] == 'alpha' and row['url'].endswith('/a')
    assert world.wire.posts == []


def test_an_approved_post_with_no_campaign_can_be_opened_for_assisted_posting(world):
    from mc import desk_accounts
    desk_accounts.create_account('instagram', '@clayrune', account_id='ch-ig')
    piece, vid = loose(world, account='ch-ig')
    media = world.tmp / 'uploads' / 'a.png'
    media.write_bytes(b'png')
    edit_store(lambda s: s['pieces'][piece].update(
        assets=[{'id': 'a1', 'kind': 'image', 'title': 'a', 'path': str(media)}]))
    with pytest.raises(_assisted.AssistedError):                 # not approved yet
        _assisted.approved_post(piece, vid)
    _tick.approve_and_send(piece, vid, now=NOW)
    post = _assisted.approved_post(piece, vid)
    assert post['body'] == 'A post of its own.' and post['account_id'] == 'ch-ig'


# -- G1: the human stamp on that exact version --------------------------------------

@pytest.mark.parametrize('stamp_patch, outcome', [
    (None, 'held'), ({'by': 'agent'}, 'held'),                   # no human approval at all
    ({'account_id': 'ch-li'}, 'withdrawn'), ({'body_sha': '0' * 16}, 'withdrawn'),     # To review
])
def test_g1_the_tick_and_the_publisher_refuse_without_a_matching_human_stamp(world, stamp_patch, outcome):
    piece, vid = loose(world, when=LATER)
    _tick.approve_and_send(piece, vid, now=NOW)

    def spoil(store):
        ver = store['pieces'][piece]['versions'][0]
        ver['approved'] = None if stamp_patch is None else {**ver['approved'], **stamp_patch}

    edit_store(spoil)
    item = {'id': vid, 'platform': 'x', 'body': 'A post of its own.', 'campaign_id': None,
            'account_id': 'ch-x'}
    with pytest.raises(_publish.PublishError):
        _publish.publish(item)
    with pytest.raises(_pieces.PieceError):
        _pieces.transition_version(piece, vid, to='sending', expect='scheduled')
    assert _tick.run_once(_desk._parse_dt(LATER))[outcome] == [vid]
    assert world.wire.posts == []


@pytest.mark.parametrize('change', [
    {'body': 'Something else.'}, {'account_id': 'ch-li'}, {'id': 'nobody'},
])
def test_g1_the_publisher_sends_only_the_approved_text_to_the_approved_account(world, change):
    piece, vid = loose(world, when=LATER)
    _tick.approve_and_send(piece, vid, now=NOW)
    item = {'id': vid, 'platform': 'x', 'body': 'A post of its own.', 'campaign_id': None,
            'account_id': 'ch-x', **change}
    with pytest.raises(_publish.PublishError):
        _publish.publish(item)
    assert world.wire.posts == []


def test_g1_a_campaign_post_cannot_be_sent_as_if_it_had_no_campaign(world):
    campaign(world)
    piece, vid = version(world)
    _tick.approve_and_send(piece, vid, scheduled_at=LATER, now=NOW)
    with pytest.raises(_publish.PublishError, match='belongs to a campaign'):
        _publish.publish({'id': vid, 'platform': 'x', 'body': 'We shipped restore points.',
                          'campaign_id': None, 'account_id': 'ch-x'})
    assert world.wire.posts == []


# -- G2: passcode, and no unattended caller, before any lookup ----------------------

def _deny(monkeypatch):
    monkeypatch.setattr(desk_routes, '_require_human_passcode',
                        lambda data: (jsonify({'error': 'passcode_required'}), 403))


@pytest.mark.parametrize('who', ['unattended', 'no_passcode'])
def test_g2_both_approve_routes_refuse_before_any_lookup(world, monkeypatch, who):
    piece, vid = loose(world)
    items = listed((piece, vid))
    if who == 'unattended':
        world.caller['unattended'] = True
    else:
        _deny(monkeypatch)
    monkeypatch.setattr(_desk, '_read_store', lambda: pytest.fail('the store was read'))
    for path, body in ((url(piece, vid, '/approve'), {'digest': items[0]['digest']}), (ALL, {'items': items})):
        reply = world.client.post(path, json=body)
        assert reply.status_code == 403, reply.get_json()
    assert world.wire.posts == []


def test_g2_an_agent_without_the_passcode_is_refused_by_the_real_gate(world, monkeypatch):
    from mc.blueprints import local_auth, secrets_routes
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', world.tmp / 'local_auth.json')
    monkeypatch.setattr(desk_routes, '_require_human_passcode', secrets_routes._require_human_passcode)
    local_auth._local_auth_set_passcode('the-passcode')
    local_auth._LOCAL_AUTH_FAILS.clear()
    piece, vid = loose(world)
    for body in ({}, {'passcode': 'guess'}):
        reply = world.client.post(ALL, json={**body, 'items': listed((piece, vid))})
        assert reply.status_code == 403, reply.get_json()
    assert stored(piece, vid)['approved'] is None
    local_auth._LOCAL_AUTH_FAILS.clear()


# -- G3: a post with a campaign passes every campaign check -------------------------

def test_g3_a_paused_campaign_still_refuses_and_holds(world):
    campaign(world, start=False)
    piece, vid = version(world)
    _desk.update_campaign(CID, {'state': 'paused'})
    with pytest.raises(_pieces.PieceError, match='not active'):
        _pieces.approve_version(piece, vid)
    _desk.update_campaign(CID, {'state': 'draft'})
    _tick.approve_and_send(piece, vid, scheduled_at=LATER, now=NOW)
    edit_store(lambda s: s['campaigns'][CID].update(state='paused'))
    assert _tick.run_once(_desk._parse_dt(LATER))['held'] == [vid]
    assert 'not active' in stored(piece, vid)['failure']['reason']


def test_g3_cadence_still_holds_a_campaign_post_and_approve_all_says_so(world):
    from tests.test_desk_tick import enable_autopilot
    campaign(world, post_cap=1)
    enable_autopilot()
    first = version(world)
    second = version(world, piece='p2', vid='v2', body='A second one.')
    out = approve_all(world, listed(first, second))['results']
    assert [r['result'] for r in out] == ['approved', 'skipped']
    assert 'post cap' in out[1]['reason']
    assert stored(*second)['approved'] is None and len(world.wire.posts) == 1


def test_g3_a_vanished_campaign_still_holds(world):
    campaign(world)
    piece, vid = version(world)
    _tick.approve_and_send(piece, vid, scheduled_at=LATER, now=NOW)
    edit_store(lambda s: s['campaigns'].pop(CID))
    assert _tick.run_once(_desk._parse_dt(LATER))['held'] == [vid]
    assert stored(piece, vid)['failure']['reason'] == 'the campaign no longer exists'


# -- G4: account checks, with or without a campaign ---------------------------------

def test_g4_an_account_that_cannot_publish_refuses_approval_with_no_campaign(world):
    piece, vid = loose(world)
    world.vault.entries.clear()
    with pytest.raises(_pieces.PieceError, match='cannot publish'):
        _pieces.approve_version(piece, vid)


@pytest.mark.parametrize(('spoil', 'reason'), [
    (lambda w: w.vault.entries.clear(), 'cannot publish'),
    (lambda w: edit_store(lambda s: s['accounts'].pop('ch-x')), 'not in the workspace'),
    (lambda w: w.vault.add('x.oauth-token', allow_unattended=False), 'unattended'),
])
def test_g4_the_tick_stops_a_post_with_no_campaign_on_an_account_check(world, spoil, reason):
    piece, vid = loose(world, when=LATER)
    _tick.approve_and_send(piece, vid, now=NOW)
    spoil(world)
    out = _tick.run_once(_desk._parse_dt(LATER))
    if reason == 'not in the workspace':
        assert out['held'] == [vid] and reason in stored(piece, vid)['failure']['reason']
    else:       # MC-1254: a person can clear it, so the approval stays and it waits
        v = stored(piece, vid)
        assert out['held'] == [] and v['approved'] and v['recovery']['kind'] == 'fix'
    assert world.wire.posts == []


# -- Approve all --------------------------------------------------------------------

def test_approve_all_approves_what_was_listed_and_nothing_else(world):
    campaign(world)
    a = version(world)
    b = loose(world, piece='p2', vid='v2', when=LATER)
    left_out = loose(world, piece='p3', vid='v3')
    out = approve_all(world, listed(a, b))['results']
    assert [(r['version_id'], r['result'], r['state']) for r in out] == [
        ('v1', 'approved', 'verified_published'), ('v2', 'approved', 'scheduled')]
    assert stored(*b)['approved']['by'] == 'human'
    assert stored(*left_out)['state'] == 'needs_review' and stored(*left_out)['approved'] is None
    assert len(world.wire.posts) == 1


@pytest.mark.parametrize('change', [
    {'body': 'Rewritten after the list was shown.'},
    {'account_id': 'ch-li'},
    {'scheduled_at': None},          # the time was removed: approving would post at once
])
def test_approve_all_reports_a_post_that_changed_after_the_list(world, change):
    a = loose(world, when=LATER)
    b = loose(world, piece='p2', vid='v2', when=LATER)
    items = listed(a, b)
    _pieces.update_version(*a, change)
    out = approve_all(world, items)['results']
    assert [r['result'] for r in out] == ['skipped', 'approved']
    assert out[0]['code'] == 'changed_since_shown'
    assert stored(*a)['state'] == 'needs_review' and stored(*a)['approved'] is None
    assert world.wire.posts == []


def test_approve_all_refuses_a_version_that_is_not_the_listed_piece(world):
    a = loose(world)
    loose(world, piece='p2', vid='v2')
    item = {**listed(a)[0], 'piece_id': 'p2'}
    out, = approve_all(world, [item])['results']
    assert out['result'] == 'skipped'
    assert stored(*a)['approved'] is None and stored('p2', 'v2')['approved'] is None


def test_approve_all_refuses_more_than_the_limit_without_approving_any(world):
    piece, vid = loose(world)
    out = approve_all(world, listed((piece, vid)) * (_queue.MAX_ITEMS + 1), status=400)
    assert str(_queue.MAX_ITEMS) in out['error']
    assert stored(piece, vid)['approved'] is None


@pytest.mark.parametrize('bad', [None, [], 'v1', [{'piece_id': 'p1'}]])
def test_approve_all_refuses_a_malformed_list_whole(world, bad):
    piece, vid = loose(world)
    items = listed((piece, vid)) + bad if isinstance(bad, list) and bad else bad
    approve_all(world, items, status=400)
    assert stored(piece, vid)['approved'] is None


# -- a person's Save returns a changed post to review -------------------------------

def _scheduled(world, account='ch-x'):
    piece, vid = loose(world, account=account, when=LATER)
    _tick.approve_and_send(piece, vid, now=NOW)
    assert stored(piece, vid)['state'] == 'scheduled'
    return piece, vid


@pytest.mark.parametrize('patch', [{'body': 'Edited by a person.'}, {'account_id': 'ch-li'}])
def test_save_of_changed_text_or_account_clears_the_stamp(world, patch):
    piece, vid = _scheduled(world)
    reply = world.client.patch(url(piece, vid), json=patch, headers=DASHBOARD)
    assert reply.status_code == 200, reply.get_json()
    ver = stored(piece, vid)
    assert ver['state'] == 'needs_review' and ver['approved'] is None and ver['scheduled_at'] == LATER
    assert _tick.run_once(_desk._parse_dt(LATER))['sent'] == [] and world.wire.posts == []


def test_save_of_the_same_text_keeps_the_approval(world):
    piece, vid = _scheduled(world)
    reply = world.client.patch(url(piece, vid), json={'body': 'A post of its own.'}, headers=DASHBOARD)
    assert reply.status_code == 200, reply.get_json()
    assert stored(piece, vid)['state'] == 'scheduled' and stored(piece, vid)['approved']['by'] == 'human'


@pytest.mark.parametrize('unattended, headers', [(True, DASHBOARD), (False, {})],
                         ids=['unattended', 'agent chat'])
def test_an_agent_save_cannot_change_an_approved_post(world, unattended, headers):
    piece, vid = _scheduled(world)
    world.caller['unattended'] = unattended
    reply = world.client.patch(url(piece, vid), json={'body': 'Edited by an agent.'}, headers=headers)
    assert reply.status_code == 409, reply.get_json()
    assert stored(piece, vid)['body'] == 'A post of its own.'
    assert stored(piece, vid)['approved']['by'] == 'human'


def test_save_of_the_shared_text_withdraws_only_the_versions_that_use_it(world):
    _pieces.create_piece(None, 'post', 'Shared', piece_id='p1', project_id='alpha',
                         load_project=desk_routes.load_project, body='Shared text.')
    for vid, account, body in (('v1', 'ch-x', ''), ('v2', 'ch-blog', 'Its own text.')):
        _pieces.add_version('p1', account, body=body, version_id=vid)
        _pieces.update_version('p1', vid, {'state': 'needs_review', 'scheduled_at': LATER})
        _tick.approve_and_send('p1', vid, now=NOW)
    refused = world.client.patch('/api/desk/pieces/p1', json={'body': 'From an agent chat.'})
    assert refused.status_code == 409, refused.get_json()
    reply = world.client.patch('/api/desk/pieces/p1', json={'body': 'New shared text.'}, headers=DASHBOARD)
    assert reply.status_code == 200, reply.get_json()
    assert stored('p1', 'v1')['state'] == 'needs_review' and stored('p1', 'v1')['approved'] is None
    assert stored('p1', 'v2')['state'] == 'scheduled' and stored('p1', 'v2')['approved']['by'] == 'human'
