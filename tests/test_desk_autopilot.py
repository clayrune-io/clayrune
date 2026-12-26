"""Exercise the real Desk release gate against tmp stores and a fake platform."""
from datetime import timedelta
import json

from flask import Flask
import pytest

from mc import desk, desk_accounts, desk_account_refs, desk_autopilot, desk_autopilot_preview
from mc import desk_campaign_chat, desk_engagement, desk_spend_guard, desk_story
from mc import desk_pieces as pieces, desk_tick as tick
from mc.blueprints import desk_agent_chat_routes, desk_autopilot_routes, desk_piece_lifecycle_routes
from mc.blueprints import desk_routes
from mc.desk_agent_choice import desk_agent_ref, drafting_agent_ref
from tests.desk_approval_shown import shown
from tests.desk_legacy_account import make_legacy
from tests.test_desk_tick import (  # noqa: F401 (shared fixtures)
    CID, NOW, _no_network, campaign, edit_store, ledger, stored, version, world,
)

AGENT = 'global:writer'
ORIGIN = {'Origin': 'http://localhost:5199'}
BASE = f'/api/desk/campaigns/{CID}/autopilot'


def limits(**patch):
    return {'accounts': ['ch-x'], 'per_week': 4, 'end_date': (NOW + timedelta(days=12)).date().isoformat(),
            'agent': AGENT, **patch}


def configure(world, *, started=False, cid=CID):
    campaign(world, cid=cid, start=started)
    desk.upsert_presence('alpha', {'desk_agent': AGENT})


def date_version(pair, at):
    pieces.update_version(*pair, {'scheduled_at': at.isoformat()})
    return pair


def activate(**values):
    data = limits(**values)
    preview = desk_autopilot_preview.preview(CID, data, now=NOW)
    assert preview is not None
    out = desk_autopilot.activate(CID, {**data, 'confirmation': preview['confirmation']}, now=NOW)
    assert out is not None and desk.v1_campaign(out)['autopilot']['enabled']
    return out


def queue(now=NOW):
    return {v['version_id']: v for v in desk_autopilot_preview.review(now=now)['versions']}


@pytest.fixture(params=[False, True], ids=['attended-agent', 'unattended-agent'])
def agent_world(world, request):
    world.caller['unattended'] = request.param
    return world


def assert_no_send(world, when):
    assert tick.run_once(when)['sent'] == []
    assert world.wire.posts == []


@pytest.mark.parametrize('send_back', [False, True], ids=['F1a-excluded', 'F1c-sent-back'])
def test_skip_and_readd_cannot_rearm_post(agent_world, send_back):
    configure(agent_world)
    when = NOW + timedelta(minutes=2)
    if send_back:
        activate()
    date_version(version(agent_world, review=False), when)
    client = agent_world.client
    if send_back:
        assert client.patch('/api/desk/pieces/p1/versions/v1', json={'state': 'needs_review'}).status_code == 200
    else:
        activate()
    assert_no_send(agent_world, when)
    assert client.patch('/api/desk/pieces/p1/versions/v1', json={'state': 'skipped'}).status_code == 200
    assert client.post('/api/desk/pieces/p1/versions', json={
        'account_id': 'ch-x', 'id': 'v9', 'body': 'We shipped restore points.',
    }).status_code == 201
    assert client.patch('/api/desk/pieces/p1/versions/v9', json={'scheduled_at': when.isoformat()}).status_code == 200
    assert queue()['v9']['code'] == 'review_required'
    assert_no_send(agent_world, when)


@pytest.mark.parametrize('history', ['excluded', 'flagged', 'skipped', 'archived'])
def test_new_destination_inherits_post_review_requirement(agent_world, history):
    configure(agent_world)
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(agent_world, account='ch-blog', review=False), when)
    if history in ('skipped', 'archived'):
        pieces.update_version(*pair, {'state': history})
    activate(accounts=['ch-x', 'ch-blog'], include_waiting=history != 'excluded')
    if history == 'flagged':
        pieces.update_version(*pair, {'state': 'needs_review'})
    if history == 'excluded':
        # Even a later opt-in to waiting versions cannot make a new sibling borrow the old grant.
        desk_autopilot.turn_off(CID)
        activate(accounts=['ch-x', 'ch-blog'], include_waiting=True)
        pieces.update_version(*pair, {'scheduled_at': None})
    assert agent_world.client.post('/api/desk/pieces/p1/versions', json={
        'id': 'v2', 'account_id': 'ch-x', 'body': 'A new draft on another account.',
    }).status_code == 201
    date_version(('p1', 'v2'), when)
    assert queue()['v2']['code'] == 'review_required'
    assert_no_send(agent_world, when)


def test_f1b_whole_post_duplicate_cannot_borrow_grant(agent_world):
    configure(agent_world)
    when = NOW + timedelta(minutes=2)
    date_version(version(agent_world, review=False), when)
    pieces.add_version('p1', 'ch-blog', body='Second destination', version_id='v2')
    activate(accounts=['ch-x', 'ch-blog'])
    client = agent_world.client
    copied = client.post('/api/desk/pieces/p1/duplicate', json={'id': 'copy1'})
    assert copied.status_code == 201
    assert len(copied.json['versions']) == 2
    for row in copied.json['versions']:
        vid = row['id']
        assert client.patch(f'/api/desk/pieces/copy1/versions/{vid}',
                            json={'scheduled_at': when.isoformat()}).status_code == 200
        assert queue()[vid]['code'] == 'review_required'
    assert_no_send(agent_world, when)


@pytest.mark.parametrize('source', [None, 'paused', 'running'], ids=['F2-unlabelled', 'F2b-paused', 'other-campaign'])
def test_move_into_autopilot_requires_own_approval(agent_world, source):
    configure(agent_world)
    activate()
    when = NOW + timedelta(minutes=2)
    if source:
        campaign(agent_world, cid='other', start=True)
        if source == 'paused':
            desk.update_campaign('other', {'state': 'paused'})
        pair = version(agent_world, cid='other')
    else:
        pair = version(agent_world, cid=None, project_id='alpha')
    date_version(pair, when)
    assert_no_send(agent_world, NOW)
    response = agent_world.client.patch('/api/desk/pieces/p1', json={'campaign_id': CID})
    assert response.status_code == 200
    assert queue()['v1']['code'] == 'review_required'
    assert_no_send(agent_world, when)


@pytest.mark.parametrize('include', [False, True], ids=['F3-fresh-draft', 'F3b-included-at-activation'])
def test_revision_holds_old_and_revised_text(agent_world, monkeypatch, include):
    configure(agent_world)
    when = NOW + timedelta(minutes=2)
    if include:
        date_version(version(agent_world), when)
    activate(include_waiting=include)
    if not include:
        date_version(version(agent_world, review=False), when)
    assert queue()['v1']['status'] == 'will_send'

    def dispatch(*args, **kwargs):
        assert stored('p1', 'v1')['state'] == 'needs_review'
        assert queue()['v1']['code'] == 'review_required'
        assert_no_send(agent_world, when)
        return 'test-revision'

    monkeypatch.setattr(desk_routes, '_engine_kwargs', lambda *args: ({}, None))
    monkeypatch.setattr(desk_routes, 'dispatch_agent', dispatch)
    url = '/api/desk/pieces/p1/versions/v1'
    reply = agent_world.client.post(url + '/revise', json={'note': 'Fix the number.'})
    assert reply.status_code == 202
    assert agent_world.client.patch(url, json={'body': 'Corrected text.', 'revision': 1}).status_code == 200
    assert_no_send(agent_world, when)


def test_failed_revision_dispatch_leaves_the_post_held_for_review(agent_world, monkeypatch):
    configure(agent_world)
    activate()
    when = NOW + timedelta(minutes=2)
    date_version(version(agent_world, review=False), when)
    monkeypatch.setattr(desk_routes, '_engine_kwargs', lambda *args: ({}, None))
    monkeypatch.setattr(desk_routes, 'dispatch_agent', None)
    reply = agent_world.client.post('/api/desk/pieces/p1/versions/v1/revise', json={'note': 'Fix the number.'})
    assert reply.status_code == 503
    assert stored('p1', 'v1')['state'] == 'needs_review'
    assert queue()['v1']['code'] == 'review_required'
    assert_no_send(agent_world, when)


@pytest.mark.parametrize(('action', 'approved_sibling'), [
    ('none', False), ('revise', False), ('send-back', False), ('skip', False),
    ('revise', True), ('send-back', True),
])
def test_shared_post_review_holds_both_accounts(world, monkeypatch, action, approved_sibling):
    desk_accounts.create_account('x', '@second', account_id='ch-x2')
    make_legacy('ch-x2')
    monkeypatch.setattr(desk_account_refs, 'oauth_arg', lambda acc: None)
    accounts = ['ch-x', 'ch-x2']
    campaign(world, start=False, accounts=accounts)
    desk.upsert_presence('alpha', {'desk_agent': AGENT})
    activate(accounts=accounts)
    when = NOW + timedelta(minutes=2)
    body = 'Shared copy with the wrong number.'
    pieces.create_piece(CID, 'post', body=body, piece_id='p1')
    for vid, account in zip(('v1', 'v2'), accounts):
        pieces.add_version('p1', account, version_id=vid)
        date_version(('p1', vid), when)
    if approved_sibling:
        pieces.update_version('p1', 'v2', {'state': 'needs_review'})
        tick.approve_and_send('p1', 'v2', now=NOW)
        assert stored('p1', 'v2')['state'] == 'scheduled'
    assert {vid: row['status'] for vid, row in queue().items()} == {
        'v1': 'will_send', 'v2': 'will_send',
    }

    url = '/api/desk/pieces/p1/versions/v1'
    status = None
    if action == 'revise':
        def dispatch(*args, **kwargs):
            assert all(stored('p1', vid)['state'] == 'needs_review' for vid in ('v1', 'v2'))
            return 'test-revision'

        monkeypatch.setattr(desk_routes, '_engine_kwargs', lambda *args: ({}, None))
        monkeypatch.setattr(desk_routes, 'dispatch_agent', dispatch)
        reply = world.client.post(url + '/revise', json={'note': 'Wrong number, fix it'}, headers=ORIGIN)
        status = reply.status_code
        assert status == 202
    elif action in ('send-back', 'skip'):
        if action == 'send-back':
            pieces.update_version('p1', 'v1', {'state': 'needs_review'})
        state = 'needs_review' if action == 'send-back' else 'skipped'
        reply = world.client.patch(url, json={'state': state}, headers=ORIGIN)
        status = reply.status_code
        assert status == 200

    if action in ('revise', 'send-back'):
        for vid in ('v1', 'v2'):
            row = stored('p1', vid)
            assert row['state'] == 'needs_review'
            assert row['approved'] is None
            assert queue()[vid]['code'] == 'review_required'
    sent = tick.run_once(when)['sent']
    print(f'RESULT N1 {action} approved_sibling={approved_sibling} http={status} '
          f'tick_sent={sent} platform_posts={len(world.wire.posts)}')
    expected = {'none': ['v1', 'v2'], 'skip': ['v2']}.get(action, [])
    assert sent == expected
    assert world.wire.posts == [('x', body)] * len(expected)


def test_chat_text_proposal_holds_grant_before_it_reaches_the_editor(world, monkeypatch):
    configure(world)
    activate()
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world, review=False), when)
    project = {'id': 'alpha', 'name': 'Alpha', 'roster': [{'character': AGENT}]}
    character = {'name': 'writer', 'body': 'Draft posts.', 'engine': {}}
    monkeypatch.setattr(desk_routes, 'load_project', lambda _pid: project)
    monkeypatch.setattr(desk_story._chars, 'read_character', lambda *_args, **_kwargs: character)
    monkeypatch.setattr(desk_story, '_call_model', lambda *_args, **_kwargs: json.dumps({
        'reply': 'Try this.', 'edit': {'field': 'text', 'value': 'Corrected.'},
    }))
    app = Flask(__name__)
    app.register_blueprint(desk_agent_chat_routes.bp)
    assert queue()['v1']['status'] == 'will_send'
    response = app.test_client().post('/api/desk/projects/alpha/chat', headers=ORIGIN, json={
        'message': 'Rewrite this post.', 'place': {'surface': 'composer', 'piece_id': 'p1'},
    })
    assert response.status_code == 200, response.json
    assert response.json['edit']['value'] == 'Corrected.'
    assert stored(*pair)['body'] == 'We shipped restore points.'
    assert queue()['v1']['code'] == 'review_required'
    assert_no_send(world, when)


@pytest.mark.parametrize('sibling_state', ['drafting', 'planned'])
def test_sending_one_draft_to_review_holds_the_unapproved_sibling(world, monkeypatch, sibling_state):
    desk_accounts.create_account('x', '@second', account_id='ch-x2')
    make_legacy('ch-x2')
    monkeypatch.setattr(desk_account_refs, 'oauth_arg', lambda acc: None)
    accounts = ['ch-x', 'ch-x2']
    campaign(world, start=False, accounts=accounts)
    desk.upsert_presence('alpha', {'desk_agent': AGENT})
    activate(accounts=accounts)
    when = NOW + timedelta(minutes=2)
    date_version(version(world, review=False), when)
    pieces.add_version('p1', 'ch-x2', body='Copy for the second account.', version_id='v2')
    first_url = '/api/desk/pieces/p1/versions/v1'
    sibling_url = '/api/desk/pieces/p1/versions/v2'
    response = world.client.patch(sibling_url, json={
        'state': sibling_state, 'scheduled_at': when.isoformat(),
    })
    assert response.status_code == 200, response.json
    assert stored('p1', 'v2')['state'] == sibling_state
    assert not stored('p1', 'v1').get('approved')
    assert not stored('p1', 'v2').get('approved')

    response = world.client.patch(first_url, json={'state': 'needs_review'}, headers=ORIGIN)
    assert response.status_code == 200, response.json
    if sibling_state == 'planned':
        world.caller['unattended'] = True
        response = world.client.patch(sibling_url, json={'state': 'drafting'})
        assert response.status_code == 200, response.json

    assert_no_send(world, when)
    assert queue()['v1']['code'] == queue()['v2']['code'] == 'review_required'


def test_composer_send_to_review_holds_an_already_waiting_version(world):
    configure(world)
    when = NOW + timedelta(minutes=2)
    date_version(version(world), when)
    activate(include_waiting=True)
    assert queue()['v1']['status'] == 'will_send'
    response = world.client.patch('/api/desk/pieces/p1', json={'draft_status': 'in_review'}, headers=ORIGIN)
    assert response.status_code == 200
    assert queue()['v1']['code'] == 'review_required'
    assert_no_send(world, when)


@pytest.mark.parametrize('state', ['drafting', 'planned'])
def test_sending_a_new_account_version_to_review_keeps_the_other_approval(world, monkeypatch, state):
    desk_accounts.create_account('x', '@second', account_id='ch-x2')
    make_legacy('ch-x2')
    monkeypatch.setattr(desk_account_refs, 'oauth_arg', lambda acc: None)
    accounts = ['ch-x', 'ch-x2']
    campaign(world, start=False, accounts=accounts)
    desk.upsert_presence('alpha', {'desk_agent': AGENT})
    activate(accounts=accounts)
    when = NOW + timedelta(hours=1)
    pair = date_version(version(world), when)
    _approve_scheduled_version(world, pair)
    approved = stored(*pair)['approved']
    pieces.add_version('p1', 'ch-x2', body='Copy for the second account.', version_id='v2')
    pieces.update_version('p1', 'v2', {'state': state, 'scheduled_at': when.isoformat()})

    response = world.client.patch('/api/desk/pieces/p1/versions/v2',
                                  json={'state': 'needs_review'}, headers=ORIGIN)

    assert response.status_code == 200
    assert stored('p1', 'v2')['state'] == 'needs_review'
    assert queue()['v2']['code'] == 'review_required'
    assert (stored(*pair)['state'], stored(*pair)['approved']) == ('scheduled', approved)
    assert tick.run_once(when)['sent'] == ['v1']
    assert stored(*pair)['state'] == 'verified_published'
    assert world.wire.posts == [('x', 'We shipped restore points.')]


def test_accepting_a_calendar_suggestion_cannot_rearm_reviewed_text(world):
    world.client.application.register_blueprint(desk_piece_lifecycle_routes.bp)
    configure(world)
    activate()
    when = NOW + timedelta(minutes=2)
    desk.set_suggestions(CID, {'what': [{'title': 'A suggested post', 'kind': 'post',
                                         'channelId': 'ch-x', 'at': when.isoformat()}]})
    url = f'/api/desk/campaigns/{CID}/materialize'
    first = world.client.post(url, json={'title': 'A suggested post'})
    assert first.status_code == 200
    pid = first.json['id']
    vid = first.json['versions'][0]['id']
    assert stored(pid, vid)['body'] == '' and queue()[vid]['code'] == 'missing_text'
    pieces.update_version(pid, vid, {'body': 'Old text', 'state': 'needs_review'})
    second = world.client.post(url, json={'title': 'A suggested post'})
    assert second.status_code == 200 and second.json['id'] == pid
    assert queue()[vid]['code'] == 'review_required'
    assert_no_send(world, when)


def test_campaign_create_without_a_budget_defaults_to_none(world):
    response = world.client.post('/api/desk/campaigns?shape=v1', json={
        'id': CID, 'state': 'draft', 'projectId': 'alpha', 'plan': {'title': 'New campaign'},
    })
    assert response.status_code == 201
    budget = desk_spend_guard.campaign_budget(CID)
    assert (budget['source'], budget['amount']) == ('none', 0.0)


def _approve_scheduled_version(world, pair):
    pid, vid = pair
    response = world.client.post(f'/api/desk/pieces/{pid}/versions/{vid}/approve',
                                 json={'digest': shown(*pair)}, headers=ORIGIN)
    assert response.status_code == 200, response.json
    assert stored(*pair)['state'] == 'scheduled'
    assert stored(*pair)['approved']['by'] == 'human'


@pytest.fixture
def approved_link_post(world):
    campaign(world, how={'budget': {'source': 'own', 'amount': 0.01}})
    when = NOW + timedelta(hours=1)
    pair = date_version(version(world, body='Read https://clayrune.io/blog now'), when)
    _approve_scheduled_version(world, pair)
    return pair, when


@pytest.mark.parametrize('unattended', [False, True], ids=['attended-agent', 'unattended-agent'])
@pytest.mark.parametrize(('how', 'shape'), [
    pytest.param({'budget': {'source': 'none'}}, '', id='explicit-none'),
    pytest.param({'budget': {'source': 'none'}}, '?shape=v1', id='explicit-none-v1'),
    pytest.param({}, '', id='omitted-budget'),
    pytest.param({'budget': {}}, '', id='empty-budget'),
    pytest.param(None, '', id='null-how'),
    pytest.param({'budget': {'source': 'own', 'amount': 5}}, '', id='raised-amount'),
])
def test_only_person_can_remove_or_raise_set_budget(world, approved_link_post, how, shape, unattended):
    pair, when = approved_link_post
    world.caller['unattended'] = unattended
    response = world.client.patch(f'/api/desk/campaigns/{CID}{shape}', json={'how': how})

    assert response.status_code == 403, response.json
    error = response.json['error']
    assert 'Only a person can remove or raise a campaign budget' in error
    assert 'existing budget back unchanged' in error
    budget = desk_spend_guard.campaign_budget(CID)
    assert (budget['source'], budget['amount']) == ('own', 0.01)
    assert stored(*pair)['state'] == 'scheduled'
    assert_no_send(world, when)
    assert stored(*pair)['failure']['code'] == 'campaign_budget'


def test_agent_can_keep_or_lower_a_set_budget(agent_world):
    campaign(agent_world, how={'budget': {'source': 'own', 'amount': 0.01}})
    url = f'/api/desk/campaigns/{CID}'
    for amount in (0.01, 0.005):
        response = agent_world.client.patch(url, json={
            'how': {'strategy': 'Updated strategy', 'budget': {'source': 'own', 'amount': amount}},
        })
        assert response.status_code == 200, response.json
        assert response.json['how']['strategy'] == 'Updated strategy'
        assert desk_spend_guard.campaign_budget(CID)['amount'] == amount


def test_campaign_patch_refuses_malformed_how_and_budget_for_every_caller(world):
    budget = {'source': 'own', 'amount': 0.01}
    campaign(world, how={'budget': budget})
    for unattended, headers in ((False, ORIGIN), (False, {}), (True, {})):
        world.caller['unattended'] = unattended
        for shape in ('', '?shape=v1'):
            url = f'/api/desk/campaigns/{CID}{shape}'
            for value in ('x', 5, True, [1]):
                for how, field in ((value, 'How'), ({'budget': value}, 'Campaign budget')):
                    response = world.client.patch(url, json={'how': how}, headers=headers)
                    assert response.status_code == 400, response.json
                    assert response.json['error'] == f'{field} must be a JSON object.'
    saved = desk_spend_guard.campaign_budget(CID)
    assert (saved['source'], saved['amount']) == ('own', 0.01)


def test_oversized_budget_amount_blocks_an_approved_paid_post(world, approved_link_post):
    pair, when = approved_link_post
    world.caller['unattended'] = True
    response = world.client.patch(f'/api/desk/campaigns/{CID}', json={
        'how': {'budget': {'source': 'own', 'amount': 10 ** 400}},
    })
    assert response.status_code == 200, response.json

    assert_no_send(world, when)
    saved = stored(*pair)
    assert saved['state'] == 'failed'
    assert saved['failure']['code'] == 'campaign_budget'
    assert desk_spend_guard.campaign_budget(CID)['amount'] == 0.0


@pytest.mark.parametrize('budget', [{'source': 'none'}, {'source': 'own', 'amount': 5}],
                         ids=['removed-budget', 'raised-budget'])
def test_person_can_remove_or_raise_set_budget_for_an_approved_post(world, approved_link_post, budget):
    pair, when = approved_link_post
    response = world.client.patch(f'/api/desk/campaigns/{CID}?shape=v1',
                                  json={'how': {'budget': budget}}, headers=ORIGIN)

    assert response.status_code == 200, response.json
    assert response.json['how']['budget'] == budget
    assert tick.run_once(when)['sent'] == ['v1']
    assert stored(*pair)['state'] == 'verified_published'
    assert world.wire.posts == [('x', 'Read https://clayrune.io/blog now')]


@pytest.mark.parametrize(('via_grant', 'amount', 'will_send'), [
    pytest.param(False, None, True, id='per-post-unset'),
    pytest.param(False, 0.01, False, id='per-post-one-cent'),
    pytest.param(False, 0.50, True, id='per-post-funded'),
    pytest.param(True, None, False, id='autopilot-unset'),
    pytest.param(True, 0.50, True, id='autopilot-funded'),
    pytest.param(True, 0.01, False, id='autopilot-insufficient'),
])
def test_campaign_link_post_budget_agrees_in_preview_queue_and_tick(world, via_grant, amount, will_send):
    budget = {'source': 'none'} if amount is None else {'source': 'own', 'amount': amount}
    campaign(world, how={'budget': budget})
    desk.upsert_presence('alpha', {'desk_agent': AGENT})
    if via_grant:
        activate(include_waiting=True)
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world, body='Read https://clayrune.io/blog now', review=not via_grant), when)
    if not via_grant:
        tick.approve_and_send(*pair, now=NOW)

    row = queue()['v1']
    preview = desk_autopilot_preview.preview(CID, limits(include_waiting=True), now=NOW)
    assert preview['versions'] == [row]
    result = tick.run_once(when)
    if will_send:
        assert (row['status'], row['code'], row['in_queue']) == ('will_send', None, False)
        assert row['via'] == ('autopilot' if via_grant else 'per_post')
        assert result['sent'] == ['v1']
        assert stored(*pair)['state'] == 'verified_published'
        assert world.wire.verifies == 1 and len(world.wire.posts) == 1
        assert ledger()[0]['campaign_id'] == CID
        spend = desk_spend_guard.campaign_budget(CID)
        assert (spend['spent'], spend['reads'], spend['reserved']) == (
            (0.20, 0.005, 0) if amount is not None else (0, 0, 0)
        )
        assert desk_engagement.project_spend('alpha', now=when)['published'] == 0.20
        if amount is None:
            desk.update_campaign(CID, {'how': {'budget': {'source': 'own', 'amount': 0.50}}})
            assert desk_spend_guard.campaign_budget(CID)['remaining'] == 0.50
    else:
        assert (row['status'], row['code'], row['in_queue']) == ('waiting_for_you', 'campaign_budget', True)
        assert result['sent'] == [] and result['failed'] == ['v1']
        failure = stored(*pair)['failure']
        assert (failure['code'], failure['reason']) == (row['code'], row['reason'])
        assert world.wire.posts == [] and world.wire.verifies == 0


def test_per_post_unset_budget_still_verifies_on_a_later_tick_with_autopilot_on(world):
    campaign(world, how={'budget': {'source': 'none'}})
    desk.upsert_presence('alpha', {'desk_agent': AGENT})
    activate()
    world.wire.x_found = False
    pair = version(world)
    tick.approve_and_send(*pair, now=NOW)
    assert stored(*pair)['state'] == 'submitted'
    assert world.wire.verifies == 1

    world.wire.x_found = True
    assert tick.run_once(NOW + timedelta(minutes=1))['verified'] == ['v1']
    assert stored(*pair)['state'] == 'verified_published'
    assert len(world.wire.posts) == 1 and world.wire.verifies == 2
    assert desk.list_reads() == []
    assert desk_autopilot_preview.review(now=NOW)['campaigns'][CID]['weekly_count'] == 1


def test_unmarked_budget_projection_counts_verification_before_next_post(world):
    campaign(world, how={'budget': {'source': 'own', 'amount': 0.03}})
    when = NOW + timedelta(minutes=2)
    tick.approve_and_send(*date_version(version(world), when), now=NOW)
    next_at = when + timedelta(minutes=1)
    tick.approve_and_send(*date_version(version(world, piece='next', vid='next'), next_at), now=NOW)
    rows = queue()
    assert rows['v1']['status'] == 'will_send'
    assert rows['next']['code'] == 'campaign_budget'
    assert tick.run_once(when)['sent'] == ['v1']
    assert tick.run_once(next_at)['sent'] == []
    assert world.wire.verifies == 1 and len(world.wire.posts) == 1


def test_f5_unmarked_campaign_holds_posts_scheduled_past_plan_end(world):
    campaign(world, end_date=(NOW + timedelta(days=2)).date().isoformat())
    late = NOW + timedelta(days=5)
    pair = date_version(version(world), late)
    tick.approve_and_send(*pair, now=NOW)
    row = queue()['v1']
    assert (row['status'], row['code']) == ('waiting_for_you', 'campaign_ended')
    assert_no_send(world, late)
    assert stored(*pair)['failure']['reason'] == row['reason']


@pytest.mark.parametrize('v1', [False, True], ids=['F6-legacy', 'F6b-v1'])
def test_agent_cannot_resume_never_started_campaign(agent_world, v1):
    configure(agent_world)
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(agent_world), when)
    tick.approve_and_send(*pair, now=NOW)
    url = f'/api/desk/campaigns/{CID}'
    assert agent_world.client.patch(url, json={'state': 'paused'}).status_code == 200
    reply = agent_world.client.patch(url + ('?shape=v1' if v1 else ''),
                                    json={'state': 'active' if v1 else 'running'})
    assert reply.status_code == 403
    assert desk.list_campaigns()[0]['state'] == 'paused'
    assert_no_send(agent_world, when)


def test_f6_started_campaign_resume_keeps_existing_agent_rules(agent_world):
    configure(agent_world, started=True)
    when = NOW + timedelta(minutes=2)
    tick.approve_and_send(*date_version(version(agent_world), when), now=NOW)
    url = f'/api/desk/campaigns/{CID}'
    assert agent_world.client.patch(url, json={'state': 'paused'}).status_code == 200
    reply = agent_world.client.patch(url, json={'state': 'running'})
    if agent_world.caller['unattended']:
        assert reply.status_code == 403
        assert_no_send(agent_world, when)
    else:
        assert reply.status_code == 200
        assert tick.run_once(when)['sent'] == ['v1']
        assert len(agent_world.wire.posts) == 1


def test_project_resume_holds_never_started_campaign_for_attended_agent(world):
    configure(world)
    client = world.client
    running = client.patch(f'/api/desk/campaigns/{CID}', json={'state': 'running'})
    assert running.status_code == 200
    assert not desk.list_campaigns()[0].get('started_at')
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world), when)
    approved = client.post('/api/desk/pieces/p1/versions/v1/approve',
                           json={'digest': shown(*pair)}, headers=ORIGIN)
    assert approved.status_code == 200
    assert stored(*pair)['state'] == 'scheduled'
    url = '/api/desk/presence/alpha'
    paused = client.patch(url, json={'state': 'paused'}, headers=ORIGIN)
    assert paused.status_code == 200

    resumed = client.patch(url, json={'state': 'active'})

    assert resumed.status_code == 200
    assert resumed.get_json()['cascade']['held'] == [
        {'id': CID, 'reasons': ['Only a person can resume this campaign.']},
    ]
    assert desk.list_campaigns()[0]['state'] == 'paused'
    sent = tick.run_once(when)['sent']
    print(f'RESULT N2 running={running.status_code} approve={approved.status_code} '
          f'pause={paused.status_code} resume={resumed.status_code} campaign=paused '
          f'tick_sent={sent} platform_posts={len(world.wire.posts)}')
    assert sent == []
    assert world.wire.posts == []


@pytest.mark.parametrize('cid', [None, CID])
def test_unmarked_needs_a_person_and_the_stamp_suffices(world, cid):
    configure(world, started=False)
    if cid:
        pair = version(world)
    else:
        pieces.create_piece(None, 'post', project_id='alpha', piece_id='p1')
        pieces.add_version('p1', 'ch-x', version_id='v1', body='A campaignless post.')
        pieces.update_version('p1', 'v1', {'state': 'needs_review'})
        pair = ('p1', 'v1')
    first_time = NOW + timedelta(minutes=2)
    date_version(pair, first_time)
    assert tick.run_once(first_time)['sent'] == []
    assert queue()['v1']['status'] == 'waiting_for_you'
    tick.approve_and_send(*pair, now=NOW)
    assert tick.run_once(first_time)['sent'] == ['v1']
    assert 'autopilot' not in ledger()[0]


def test_old_human_approval_does_not_enable_autopilot(world):
    configure(world, started=True)
    date_version(version(world), NOW + timedelta(minutes=2))
    assert not desk.v1_campaign(desk.list_campaigns()[0])['autopilot']['enabled']
    assert tick.run_once(NOW + timedelta(minutes=2))['sent'] == []


@pytest.mark.parametrize('include', [False, True])
def test_activation_exclusions_and_attribution(world, include):
    configure(world)
    when = NOW + timedelta(minutes=2)
    first = date_version(version(world), when)
    approved = activate(include_waiting=include)['approved']
    date_version(version(world, piece='p2', vid='v2', review=False, body='A post drafted after activation.'), when)
    row = queue()['v1']
    if not include:
        assert row['code'] == 'excluded_at_activation'
    assert tick.run_once(when)['sent'] == (['v1', 'v2'] if include else ['v2'])
    attribution = {'by': 'human', 'at': approved['at'], 'agent': AGENT}
    assert all(row['autopilot'] == attribution for row in ledger())
    assert {entry['publish_id'] for entry in desk.v1_campaign(desk.list_campaigns()[0])['log']} == (
        {'v1', 'v2'} if include else {'v2'})
    assert stored(*first)['approved'] is None
    desk.upsert_presence('alpha', {'desk_agent': 'global:tobin'})
    camp = desk.list_campaigns()[0]
    assert drafting_agent_ref({'id': 'alpha'}, camp) == AGENT
    assert desk_agent_ref({'id': 'alpha'}, camp) == 'global:tobin'


def test_preview_counts_hand_approved_and_matches_tick(world):
    configure(world)
    when = NOW + timedelta(minutes=2)
    hand = date_version(version(world, piece='hand', vid='hand'), when)
    tick.approve_and_send(*hand, now=NOW)
    date_version(version(world, piece='auto', vid='auto', body='The second post this week.'), when + timedelta(minutes=1))
    date_version(version(world, piece='over', vid='over', body='The third post this week.'), when + timedelta(minutes=2))
    house = desk.STORE_PATH
    assert house is not None
    before = house.read_bytes()
    preview = desk_autopilot_preview.preview(CID, limits(per_week=2, include_waiting=True), now=NOW)
    assert preview is not None
    rows = {row['version_id']: row for row in preview['versions']}
    assert house.read_bytes() == before
    assert rows['hand']['via'] == 'per_post'
    assert rows['auto']['via'] == 'autopilot'
    assert rows['over']['code'] == 'weekly_ceiling'
    activate(per_week=2, include_waiting=True)
    sent = []
    for i in range(3):
        sent += tick.run_once(when + timedelta(minutes=i))['sent']
    assert sent == [vid for vid, row in rows.items() if row['status'] == 'will_send']
    assert queue()['over']['code'] == 'weekly_ceiling'


@pytest.mark.parametrize('change', ['raise', 'lower', 'off', 'pause', 'done', 'dropped', 'trash'])
def test_campaign_changes_hold_or_remove_autopilot(world, change):
    configure(world)
    when = NOW + timedelta(days=3)
    activate(per_week=2)
    pair = date_version(version(world, review=False), when)
    if change in ('raise', 'lower'):
        plan = desk.list_campaigns()[0]['plan']
        if change == 'raise':
            plan['cadence']['per_week'] = 3
        else:
            plan['end']['date'] = NOW.date().isoformat()
        out = desk.update_campaign(CID, {'plan': plan})
        assert bool(desk_autopilot.grant(out)) == (change == 'lower')
        assert queue()['v1']['code'] == ('limits_changed' if change == 'raise' else 'campaign_ended')
    elif change == 'off':
        assert desk_autopilot.turn_off(CID) is not None
        assert queue()['v1']['code'] == 'turned_off'
    elif change == 'trash':
        assert desk.delete_campaign(CID)
    else:
        desk.update_campaign(CID, {'state': 'paused' if change == 'pause' else change})
        assert queue()['v1']['code'] == 'campaign_held'
    assert tick.run_once(when)['sent'] == []
    if change == 'trash':
        assert not desk_autopilot.grant(desk.restore_campaign(CID))
    if change in ('off', 'raise'):
        pieces.update_version(*pair, {'state': 'needs_review'})
        tick.approve_and_send(*pair, now=NOW)
        assert tick.run_once(when)['sent'] == ['v1']


def test_a_raise_back_to_original_ceiling_still_voids(world):
    configure(world)
    activate(per_week=5)
    plan = desk.list_campaigns()[0]['plan']
    plan['cadence']['per_week'] = 1
    assert desk_autopilot.grant(desk.update_campaign(CID, {'plan': plan}))
    plan['cadence']['per_week'] = 5
    assert not desk_autopilot.grant(desk.update_campaign(CID, {'plan': plan}))


@pytest.mark.parametrize(('exception', 'code'), [
    ('vault', 'attended_only'), ('media', 'media_refused'), ('destination', 'destination_changed'),
    ('no_date', 'missing_time'), ('flag', 'review_required'), ('skip', 'review_required'),
    ('outside', 'account_outside_grant'), ('manual', 'manual_account'),
])
def test_grant_exceptions_go_to_review_without_a_send(world, exception, code):
    configure(world)
    when = NOW + timedelta(minutes=2)
    activate(accounts=['ch-blog'] if exception == 'manual' else ['ch-x'])
    pair = version(world, account='ch-blog' if exception in ('outside', 'manual') else 'ch-x',
                   kind='video' if exception == 'media' else 'post', review=False)
    if exception != 'no_date':
        date_version(pair, when)
    if exception == 'vault':
        world.vault.add('x.oauth-token', allow_unattended=False)
    elif exception == 'destination':
        edit_store(lambda s: s['accounts']['ch-x'].update(identity='@different'))
    elif exception == 'flag':
        pieces.update_version(*pair, {'state': 'needs_review'})
    elif exception == 'skip':
        pieces.update_version(*pair, {'state': 'skipped'})
        pieces.update_version(*pair, {'state': 'drafting'})
    assert queue()['v1']['code'] == code
    assert tick.run_once(when)['sent'] == []


@pytest.mark.parametrize('change', ['text', 'account'])
def test_changed_hand_approval_does_not_fall_through_to_the_grant(world, change):
    configure(world)
    activate(accounts=['ch-x', 'ch-blog'])
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world), when)
    tick.approve_and_send(*pair, now=NOW)
    patch = {'body': 'A different post.'} if change == 'text' else {'account_id': 'ch-blog'}
    pieces.update_version(*pair, patch, person=True)
    assert stored(*pair)['state'] == 'needs_review'
    assert tick.run_once(when)['sent'] == []
    assert queue()['v1']['code'] == 'changed_after_approval'


def test_move_cannot_borrow_its_previous_campaign_stamp(world):
    configure(world)
    configure(world, cid='previous')
    activate()
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world, cid='previous', account='ch-blog'), when)
    tick.approve_and_send(*pair, now=NOW)
    pieces.update_piece(pair[0], {'campaign_id': CID})
    assert stored(*pair)['approved'] is None
    assert tick.run_once(when)['sent'] == []


def test_human_route_and_untrusted_writes(world, monkeypatch):
    world.client.application.register_blueprint(desk_piece_lifecycle_routes.bp)
    configure(world)
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world), when)
    monkeypatch.setattr(desk_autopilot_routes, '_require_human_passcode',
                        lambda data: None if data.get('passcode') == 'test' else ('bad passcode', 403))
    data = limits(passcode='test')
    assert world.client.post(BASE + '/activate', json=data).status_code == 403
    assert world.client.post(BASE + '/activate', json=limits(), headers=ORIGIN).status_code == 403
    from mc import unattended
    with monkeypatch.context() as guard:
        guard.setattr(unattended, 'is_unattended_caller', lambda: True)
        assert world.client.post(BASE + '/activate', json=data, headers=ORIGIN).status_code == 403
    with monkeypatch.context() as guard:
        guard.setattr('mc.project_safety_settings.is_agent_caller', lambda: True)
        assert world.client.post(BASE + '/activate', json=data, headers=ORIGIN).status_code == 403
    preview = world.client.post(BASE + '/preview', json=limits())
    assert preview.status_code == 200
    data['confirmation'] = preview.get_json()['confirmation']
    response = world.client.post(BASE + '/activate', json=data, headers=ORIGIN)
    assert response.status_code == 200, response.get_json()
    approved = desk.list_campaigns()[0]['approved']
    malicious = {'autopilot': {'enabled': True}, 'approved': {'by': 'agent'},
                 'autopilot_excluded': False, 'excluded_versions': [], 'autopilot_review': None}
    assert world.client.patch(f'/api/desk/campaigns/{CID}', json=malicious).status_code == 200
    forged = world.client.patch(f'/api/desk/campaigns/{CID}',
                                json={'log': [{'kind': 'autopilot_send', 'text': 'Forged.'}]})
    assert forged.status_code == 200
    assert desk.v1_campaign(desk.list_campaigns()[0])['log'] == []
    pid, vid = pair
    assert world.client.patch(f'/api/desk/pieces/{pid}/versions/{vid}', json=malicious).status_code == 400
    with desk_campaign_chat._edit(CID, 'alpha') as (_, save):
        with pytest.raises(ValueError):
            save(malicious)
    desk.set_suggestions(CID, {'what': [{'title': 'Suggested', 'kind': 'post', 'because': ['Reason.']}]})
    accepted = world.client.post(f'/api/desk/campaigns/{CID}/materialize', json={'title': 'Suggested', **malicious})
    assert accepted.status_code in (200, 201), accepted.get_json()
    assert accepted.get_json()['versions'] == []
    assert desk.list_campaigns()[0]['approved'] == approved
    assert queue()['v1']['code'] == 'excluded_at_activation'
    assert tick.run_once(when)['sent'] == []
    assert world.client.post(BASE + '/off').status_code == 403
    assert world.client.post(BASE + '/off', headers=ORIGIN).status_code == 200
    assert not desk_autopilot.grant(desk.list_campaigns()[0])


def test_activate_refuses_a_destination_changed_since_preview(world):
    configure(world)
    data = limits()
    preview = desk_autopilot_preview.preview(CID, data, now=NOW)
    assert preview is not None
    edit_store(lambda s: s['accounts']['ch-x'].update(identity='@different'))
    with pytest.raises(desk.ApprovalRefused, match='preview changed'):
        desk_autopilot.activate(CID, {**data, 'confirmation': preview['confirmation']}, now=NOW)
    assert not desk_autopilot.grant(desk.list_campaigns()[0])


@pytest.mark.parametrize('enabled', [False, True])
def test_agent_cannot_resume_a_label_into_a_publishable_draft(world, monkeypatch, enabled):
    configure(world)
    if enabled:
        activate()
    assert world.client.patch('/api/desk/presence/alpha', json={'state': 'paused'}).status_code == 200
    with monkeypatch.context() as guard:
        guard.setattr('mc.project_safety_settings.is_agent_caller', lambda: True)
        direct = world.client.patch(f'/api/desk/campaigns/{CID}', json={'state': 'draft'}, headers=ORIGIN)
        assert direct.status_code == 403
        cascade = world.client.patch('/api/desk/presence/alpha', json={'state': 'active'}, headers=ORIGIN)
        assert cascade.get_json()['cascade']['held'][0]['id'] == CID
    assert desk.list_campaigns()[0]['state'] == 'paused'
    reply = world.client.patch('/api/desk/presence/alpha', json={'state': 'active'}, headers=ORIGIN)
    assert reply.get_json()['cascade']['changed'] == 1


def test_sign_in_change_stays_excluded_even_if_destination_fields_change_back(world):
    from mc import desk_sign_in

    configure(world)
    activate()
    when = NOW + timedelta(minutes=2)
    date_version(version(world, review=False), when)

    def rewrite(store):
        account = store['accounts']['ch-x']
        original = account['identity']
        where = desk_sign_in.where(account)
        account['identity'] = '@other'
        desk_sign_in.record_change(store, 'ch-x', where)
        account['identity'] = original

    edit_store(rewrite)
    assert queue()['v1']['code'] == 'destination_changed'
    assert tick.run_once(when)['sent'] == []
