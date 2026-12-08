"""C10/C12: project-owned posts; with no campaign, release needs the human stamp."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from flask import Flask

from mc import (
    desk, desk_accounts, desk_agent_chat, desk_campaign_chat, desk_dispatch,
    desk_dispatch_owner, desk_engagement, desk_piece_duplicate, desk_piece_lifecycle,
    desk_pieces, desk_publish, desk_story, desk_tick,
)
from mc.blueprints import desk_assisted_post_routes, desk_routes
from mc.desk_piece_campaign import NO_CAMPAIGN_HANDOFF
from mc.desk_release_stamp import NOT_APPROVED
from tests.desk_approval_shown import shown


NOW = datetime(2026, 12, 7, 18, tzinfo=timezone.utc)
WHEN = '2026-12-08T18:00:00+00:00'
CID = 'camp-on'
ACCOUNT = 'ch-blog'
PROJECTS = {
    'alpha': {'id': 'alpha', 'name': 'Alpha', 'roster': [{'character': 'global:dave'}]},
    'beta': {'id': 'beta', 'name': 'Beta'},
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(desk, 'STORE_PATH', tmp_path / 'desk.json')
    monkeypatch.setattr(desk_publish, 'RECEIPTS_PATH', tmp_path / 'receipts.json')
    monkeypatch.setattr(desk_pieces, 'UPLOADS_ROOT', tmp_path / 'uploads')
    monkeypatch.setattr(desk_routes, 'load_projects', lambda: list(PROJECTS.values()))
    monkeypatch.setattr(desk_routes, 'load_project', PROJECTS.get)
    monkeypatch.setattr(desk_routes, 'is_unattended_caller', lambda: False)
    monkeypatch.setattr(desk_routes, '_require_human_passcode', lambda _data: None)
    monkeypatch.setattr(desk_tick, '_now', lambda: NOW)
    desk_accounts.create_account('blog', 'example.com/blog', account_id=ACCOUNT)
    app = Flask(__name__)
    app.testing = True
    app.register_blueprint(desk_routes.bp)
    app.register_blueprint(desk_assisted_post_routes.bp)
    return app.test_client()


def create(client, **fields):
    response = client.post('/api/desk/pieces', json={'kind': 'post', **fields})
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def campaign(client, *, cid=CID, project='alpha'):
    response = client.post('/api/desk/campaigns?shape=v1', json={
        'id': cid, 'projectId': project, 'state': 'draft', 'rules': {},
        'plan': {'brief': 'A brief', 'title': 'Campaign', 'accounts': [ACCOUNT],
                 'cadence': {'per_week': 3}, 'end': {'post_cap': 10}},
    })
    assert response.status_code == 201, response.get_json()
    return cid


def add_review(piece_id, *, version_id='v1'):
    desk_pieces.add_version(piece_id, ACCOUNT, body='Draft text', version_id=version_id)
    desk_pieces.update_version(piece_id, version_id, {'state': 'needs_review', 'scheduled_at': WHEN})
    return version_id


@pytest.fixture
def review(client):
    piece_id = create(client, project_id='alpha')['id']
    return piece_id, add_review(piece_id)


def version_url(review, suffix=''):
    piece_id, version_id = review
    return f'/api/desk/pieces/{piece_id}/versions/{version_id}{suffix}'


def refuse(response, reason=NOT_APPROVED):
    assert response.status_code == 409, response.get_json()
    assert response.get_json()['error'] == reason


def set_release_state(review, **patch):
    """Exercise the backstops even if an inconsistent version is on disk."""
    piece_id, version_id = review
    with desk._store_lock:
        store = desk._read_store()
        version = desk_pieces._find_version(store['pieces'][piece_id], version_id)
        version.update(patch)
        desk._write_store(store)


def test_save_edit_date_review_read_and_workspace_list(client, review):
    piece_id, _ = review
    response = client.patch(f'/api/desk/pieces/{piece_id}',
                            json={'body': 'Family text', 'draft_status': 'in_review'})
    assert response.status_code == 200
    saved = response.get_json()
    assert saved['campaignId'] is None and saved['projectId'] == 'alpha'
    assert saved['body'] == 'Family text' and saved['draft']['status'] == 'in_review'
    assert saved['versions'][0]['publishAt'] == WHEN
    assert saved['versions'][0]['state'] == 'needs_review'
    assert desk_pieces.get_piece(piece_id) == saved
    assert desk_pieces.get_stored_piece(piece_id)['campaign_id'] is None
    assert client.get('/api/desk/pieces').get_json() == [saved]
    assert client.get('/api/desk/workspace').get_json()['pieces'] == [saved]


@pytest.mark.parametrize(('fields', 'status'), [
    ({}, 400), ({'project_id': []}, 400), ({'project_id': ''}, 400),
    ({'project_id': 'unknown'}, 404), ({'campaign_id': 'invalid', 'project_id': 'alpha'}, 404),
])
def test_campaignless_create_requires_a_known_project(client, fields, status):
    response = client.post('/api/desk/pieces', json={'kind': 'post', **fields})
    assert response.status_code == status, response.get_json()
    assert desk_pieces.list_pieces() == []


def test_name_serials_are_separate_by_project_campaign_and_kind(client):
    campaign(client)
    a = create(client, project_id='alpha', campaign_id=None)
    b = create(client, project_id='alpha', title='New post')
    response = client.patch(f"/api/desk/pieces/{b['id']}", json={'title': 'Renamed'})
    assert response.status_code == 200
    assert [a['title'], b['title'], create(client, project_id='alpha')['title']] == [
        'Post1', 'Post2', 'Post3',
    ]
    assert create(client, project_id='beta')['title'] == 'Post1'
    assert create(client, project_id='alpha', kind='video')['title'] == 'Video1'
    assert create(client, campaign_id=CID)['title'] == 'Post1'


def test_piece_move_withdraws_version_approval_and_campaign_slot(client, review):
    campaign(client)
    desk.start_campaign(CID, today=NOW.date().isoformat())
    before = desk._read_store()['campaigns'][CID]['approval']
    piece_id, version_id = review
    path = f'/api/desk/pieces/{piece_id}'
    into = client.patch(path, json={'campaign_id': CID}).get_json()
    assert into['campaignId'] == CID and into['projectId'] == 'alpha'
    assert into['versions'][0]['state'] == 'needs_review' and into['versions'][0]['approved'] is None
    assert not desk_tick.run_once(NOW)['sent']
    assert desk._read_store()['campaigns'][CID]['approval'] == before
    assert desk_pieces.approve_version(piece_id, version_id, now=NOW)['versions'][0]['state'] == 'scheduled'
    with desk._store_lock:
        store = desk._read_store()
        store['campaigns'][CID]['when'] = {'slots': [{
            'id': 'slot', 'at': WHEN, 'origin': 'user', 'filled': {'versionId': version_id},
        }]}
        desk._write_store(store)
    set_release_state(review, slot_id='slot', manual={'copy': 'Draft text'})
    same = client.patch(path, json={'campaign_id': CID}).get_json()
    assert same['versions'][0]['state'] == 'scheduled'
    out = client.patch(path, json={'campaign_id': None}).get_json()
    version = out['versions'][0]
    assert out['campaignId'] is None and out['projectId'] == 'alpha'
    assert version['state'] == 'needs_review' and version['approved'] is None
    assert 'manual' not in version and version['publishAt'] == WHEN
    store = desk._read_store()
    assert store['campaigns'][CID]['when']['slots'] == [{'id': 'slot', 'at': WHEN, 'origin': 'user'}]
    assert store['pieces'][piece_id]['versions'][0]['slot_id'] is None
    assert not desk_tick.run_once(datetime.fromisoformat(WHEN))['sent']


def test_move_refuses_other_projects_and_versions_in_the_send_pipeline(client, review):
    campaign(client)
    campaign(client, cid='camp-beta', project='beta')
    path = f'/api/desk/pieces/{review[0]}'
    assert client.patch(path, json={'campaign_id': 'camp-beta'}).status_code == 404
    assert client.patch(path, json={'campaign_id': []}).status_code == 400
    assert client.patch(path, json={'campaign_id': CID}).status_code == 200
    set_release_state(review, state='sending')
    assert client.patch(path, json={'campaign_id': None}).status_code == 409
    assert desk_pieces.get_piece(review[0])['campaignId'] == CID


def test_approve_now_route_releases_a_campaignless_version(client, review):
    reply = client.post(version_url(review, '/approve'),
                        json={'scheduled_at': None, 'digest': shown(*review)})
    assert reply.status_code == 200, reply.get_json()
    assert reply.get_json()['versions'][0]['state'] == 'approved'


def test_approve_schedule_route_schedules_a_campaignless_version(client, review):
    reply = client.post(version_url(review, '/approve'),
                        json={'scheduled_at': WHEN, 'digest': shown(*review)})
    assert reply.status_code == 200, reply.get_json()
    assert reply.get_json()['versions'][0]['state'] == 'scheduled'


def test_rescheduling_an_unstamped_campaignless_version_does_not_release_it(client, review):
    set_release_state(review, state='scheduled')
    assert client.patch(version_url(review), json={'scheduled_at': WHEN}).status_code == 200
    assert desk_tick.run_once(datetime.fromisoformat(WHEN))['held'] == [review[1]]


def test_tick_holds_unstamped_campaignless_due_version_before_publish_or_manual_task(client, review, monkeypatch):
    monkeypatch.setattr(desk_publish, 'publish', lambda *a, **k: pytest.fail('publish was called'))
    monkeypatch.setattr(desk_tick, 'manual_task', lambda *a, **k: pytest.fail('manual task was issued'))
    set_release_state(review, state='scheduled')
    result = desk_tick.run_once(datetime.fromisoformat(WHEN))
    assert result['held'] == [review[1]] and not result['errors']
    version = desk_pieces.get_piece(review[0])['versions'][0]
    assert version['state'] == 'held' and version['failure']['reason'] == NOT_APPROVED


def test_send_transition_cannot_arm_an_unstamped_campaignless_version(client, review):
    set_release_state(review, state='approved')
    with pytest.raises(desk_pieces.PieceError, match=NOT_APPROVED):
        desk_pieces.transition_version(*review, to='sending', expect='approved')


def test_api_publisher_refuses_unstamped_campaignless_piece_before_receipts_or_network(client, review, monkeypatch):
    monkeypatch.setattr(desk_publish, '_read_store', lambda *a, **k: pytest.fail('publisher ran'))
    item = {'id': review[1], 'platform': 'x', 'body': 'text'}
    with pytest.raises(desk_publish.PublishError, match=NOT_APPROVED):
        desk_publish.publish({**item, 'campaign_id': None})
    with pytest.raises(desk_publish.PublishError, match=NOT_APPROVED):
        desk_publish.publish(item, ledger_context={'piece_id': review[0]})


def test_manual_posted_route_refuses_unstamped_campaignless_version(client, review):
    set_release_state(review, state='approved', manual={'text': 'Draft text'})
    refuse(client.post(version_url(review, '/posted'), json={}))
    assert desk.list_ledger() == []


def test_ledger_route_refuses_an_unapproved_campaignless_piece_even_with_campaign_in_request(client, review):
    campaign(client)
    refuse(client.post('/api/desk/ledger', json={
        'platform': 'blog', 'body': 'Draft text', 'campaign_id': CID, 'piece_id': review[0],
    }))
    assert desk.list_ledger() == []


def test_assisted_post_route_refuses_unstamped_before_opening_the_pane(client, review, monkeypatch):
    from mc import desk_assisted_pane
    monkeypatch.setattr(desk_assisted_pane, 'pane_driver_for', lambda *_: pytest.fail('pane opened'))
    set_release_state(review, state='approved')
    refuse(client.post(version_url(review, '/assisted-post'), json={}))


def test_dispatch_tool_refuses_a_piece_detached_during_a_campaign_chat_turn(client, review, monkeypatch):
    campaign(client)
    piece_id, _ = review
    desk_pieces.update_piece(piece_id, {'campaign_id': CID})
    owner = desk_dispatch_owner.Owner('agent', 'global:dave', 'alpha', {
        'surface': 'piece', 'campaign_id': CID, 'piece_id': piece_id,
    })
    monkeypatch.setattr(desk_story, '_agent', lambda *_: {})
    monkeypatch.setattr(desk_dispatch, '_post_dispatch', lambda *_: pytest.fail('dispatch launched'))
    with desk_dispatch.typed_turn(owner, PROJECTS['alpha'], 'Dave') as turn:
        with desk_dispatch.tool_session(turn) as token:
            desk_pieces.update_piece(piece_id, {'campaign_id': None})
            refuse(client.post('/api/desk/dispatch-tool', headers={'X-Desk-Turn': token},
                               json={'agent': 'global:dave', 'task': 'Review the post'}),
                   NO_CAMPAIGN_HANDOFF)


def test_campaign_when_cannot_schedule_a_campaignless_version_in_a_slot(client, review):
    campaign(client)
    reply = client.patch(f'/api/desk/campaigns/{CID}?shape=v1', json={'when': {'slots': [{
        'id': 'slot', 'at': WHEN, 'origin': 'user', 'filled': {'versionId': review[1]},
    }]}})
    assert reply.status_code == 400 and 'does not have' in reply.get_json()['error']


def test_campaign_results_skip_campaignless_draft(client, review):
    campaign(client)
    assert desk.campaign_results(CID, now=NOW)['versions'] == []


def test_campaign_goal_counting_skips_campaignless_draft(client, review):
    campaign(client)
    goal = desk.campaign_results(CID, now=NOW)['goal']
    assert goal['current'] is None


def test_campaign_holds_and_reapproval_skip_campaignless_draft(client, review):
    campaign(client)
    desk.start_campaign(CID, today=NOW.date().isoformat())
    desk.update_campaign(CID, {'state': 'paused'})
    desk.approve_campaign(CID)
    piece = desk_pieces.get_stored_piece(review[0])
    assert desk_pieces._campaign_awaiting(desk._read_store(), piece) is None
    original = desk_pieces.get_piece(review[0])
    assert desk_tick.run_once(datetime.fromisoformat(WHEN))['held'] == []
    assert desk_pieces.get_piece(review[0]) == original


def test_engagement_poll_skips_campaignless_draft(client, review):
    campaign(client)
    def mentions(*, since_id, known_posts):
        assert since_id is None and known_posts == {}
        return {'resources': 0, 'items': []}

    reader = SimpleNamespace(via='pane', unit_cost=0, mentions_units=0, fetch_mentions=mentions,
                             fetch_metrics=lambda *_: pytest.fail('draft was polled for metrics'))
    desk_engagement._poll_platform('alpha', 'x', reader, {'spent': 0, 'new_items': 0}, NOW)
    assert desk.list_engagement_items(project_id='alpha', campaign_id=CID) == []


def test_campaign_chat_context_skips_campaignless_draft(client, review, monkeypatch):
    campaign(client)
    member = create(client, campaign_id=CID, title='Campaign draft')
    monkeypatch.setattr(desk_campaign_chat, '_agent_ref', lambda *_: 'global:dave')
    monkeypatch.setattr(desk_story, '_agent', lambda *_: {})
    context_piece_ids = []

    def context(_camp, _project, pieces, *_args, **_kwargs):
        context_piece_ids.extend(piece['id'] for piece in pieces)
        return {}

    monkeypatch.setattr(desk_campaign_chat._reply, 'campaign_context', context)
    monkeypatch.setattr(desk_campaign_chat._reply, 'run_reply', lambda *_: {})
    desk_campaign_chat.chat(CID, {'message': 'List the drafts'}, PROJECTS.get)
    assert context_piece_ids == [member['id']]


def test_project_chat_reads_campaignless_piece_without_campaign_context(client, review):
    place, camp, piece = desk_agent_chat._context_place(
        desk._read_store(), 'alpha', {'surface': 'piece', 'piece_id': review[0]})
    assert place['campaign_id'] is camp is None
    assert piece['id'] == review[0]


def test_campaignless_piece_can_be_duplicated_and_restored(client, review):
    copied = desk_piece_duplicate.duplicate_post(review[0])
    assert copied['campaignId'] is None and copied['projectId'] == 'alpha'
    assert copied['versions'][0]['state'] == 'drafting'
    token = desk_piece_lifecycle.trash(review[0])['token']
    from mc import desk_studio_items
    desk_studio_items.restore(token)
    assert desk_pieces.get_piece(review[0])['campaignId'] is None


def test_existing_campaign_store_round_trips_byte_for_byte(client):
    campaign(client)
    create(client, campaign_id=CID)
    path = desk.STORE_PATH
    before = path.read_bytes()
    with desk._store_lock:
        desk._write_store(desk._read_store())
    assert path.read_bytes() == before
