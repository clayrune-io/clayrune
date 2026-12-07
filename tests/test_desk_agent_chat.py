"""Desk bar conversations, from Flask requests through persistent dispatch results."""
from __future__ import annotations

import json

from flask import Flask
import pytest

from mc import caller_attribution, desk, desk_dispatch, desk_dispatch_owner, desk_story, state
from mc.blueprints import desk_agent_chat_routes, desk_routes, desk_store_unreadable_routes
from tests.test_desk_campaign_chat import CID, DAVE, URL as CAMPAIGN_URL, _piece, _reply, env  # noqa: F401

URL = '/api/desk/projects/alpha/chat'
BETA_URL = '/api/desk/projects/beta/chat'
DASHBOARD_GET = {'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors'}
DASHBOARD_POST = {'Origin': 'http://localhost:5199'}
HOME = {'surface': 'home', 'campaign_id': None, 'piece_id': None}


def _app():
    app = Flask(__name__)
    app.config['TESTING'] = True
    for routes in (desk_routes, desk_agent_chat_routes, desk_store_unreadable_routes):
        app.register_blueprint(routes.bp)
    return app


@pytest.fixture
def rig(env, monkeypatch):
    _, calls, answer = env
    answer['text'] = _reply('Here is my answer.')
    hires = [{'character': f'global:{name}'} for name in ('dave', 'posy')]
    projects = {pid: {'id': pid, 'name': pid.title(), 'roster': hires} for pid in ('alpha', 'beta')}
    chars = {'dave': DAVE, 'posy': {'name': 'posy', 'agent_name': 'Posy', 'body': 'Plan posts.', 'engine': {}}}
    monkeypatch.setattr(desk_story._chars, 'read_character', lambda _scope, name, **_k: chars.get(name))
    monkeypatch.setattr(desk_routes, 'load_project', projects.get)
    monkeypatch.setattr(state, 'CONFIG', {})
    desk.upsert_presence('beta', {'desk_agent': 'global:dave'})
    return _app().test_client(), calls, answer, projects


def _send(client, message='What should we do?', *, place=HOME, url=URL, **other):
    return client.post(url, json={'message': message, 'place': place, **other}, headers=DASHBOARD_POST)


def _read(client, url=URL):
    return client.get(url, headers=DASHBOARD_GET)


def _thread(client, url=URL):
    response = _read(client, url)
    assert response.status_code == 200, response.get_json()
    assert response.cache_control.no_store
    return response.get_json()['thread']


def test_switch_and_switch_back_isolate_agents_projects_and_old_campaign_chat(rig):
    client, calls, _, _ = rig
    assert client.post(CAMPAIGN_URL, json={'message': 'Old campaign'}, headers=DASHBOARD_POST).status_code == 200
    assert _send(client, 'Dave Alpha').status_code == 200
    dave = _thread(client)
    desk.upsert_presence('alpha', {'desk_agent': 'global:posy'})
    assert _thread(client) == []
    assert _send(client, 'Posy Alpha').get_json()['agent']['ref'] == 'global:posy'
    posy = _thread(client)
    assert [t['text'] for t in posy] == ['Posy Alpha', 'Here is my answer.']
    assert json.loads(calls[-1]['stdin_text'])['conversation'] == []
    assert _thread(client, BETA_URL) == []
    assert _send(client, 'Dave Beta', url=BETA_URL).status_code == 200
    desk.upsert_presence('alpha', {'desk_agent': 'global:dave'})
    assert _thread(client) == dave
    assert _thread(client, BETA_URL)[0]['text'] == 'Dave Beta'
    assert _send(client, 'Continue').status_code == 200
    context = json.loads(calls[-1]['stdin_text'])['conversation']
    assert [t['text'] for t in context] == ['Dave Alpha', 'Here is my answer.']
    assert client.get(CAMPAIGN_URL).get_json()['thread'][0]['text'] == 'Old campaign'


def test_place_survives_reload_and_is_carried_into_the_next_surface(rig):
    client, calls, _, _ = rig
    assert _send(client).status_code == 200
    piece = _piece('Focus', piece_id='post-2')
    sent = _send(client, place={'surface': 'piece', 'piece_id': piece['id']})
    assert sent.status_code == 200, sent.get_json()
    place = {'surface': 'piece', 'campaign_id': CID, 'piece_id': piece['id']}
    assert [t['place'] for t in sent.get_json()['turns']] == [place, place]
    assert [t['place'] for t in _thread(_app().test_client())] == [HOME, HOME, place, place]
    raw = json.loads(desk.STORE_PATH.read_text(encoding='utf-8'))
    assert raw['agent_threads']['alpha']['global:dave']['chat'][-1]['place'] == place
    payload = json.loads(calls[-1]['stdin_text'])
    assert payload['place'] == place and payload['focus'] == piece['id']
    assert [t['place'] for t in payload['conversation']] == [HOME, HOME]


@pytest.mark.parametrize('surface', ['home', 'calendar', 'composer', 'piece', 'studio',
                                     'storyboard', 'article', 'connections', 'library'])
def test_non_campaign_surfaces_answer_without_suggestions_or_dispatch(rig, monkeypatch, surface):
    client, _, _, _ = rig

    def model(_provider, **kwargs):
        assert desk_dispatch.admission('claude', kwargs['project'], True)[0] is None
        return _reply('Go to the campaign to propose a post.', {'what': [{'title': 'No write'}]})

    monkeypatch.setattr(desk_story, '_call_model', model)
    response = _send(client, place={'surface': surface})
    assert response.status_code == 200, response.get_json()
    assert response.get_json()['turns'][1]['suggested'] is None
    assert not desk.list_campaigns()[0].get('suggestions')


def test_campaign_suggestions_and_thread_are_saved_together(rig, monkeypatch):
    client, _, answer, _ = rig
    answer['text'] = _reply('Try one post.', {'what': [{'title': 'One post', 'channel_id': 'ch-x'}]})
    place = {'surface': 'campaign', 'campaign_id': CID}
    old = desk.STORE_PATH.read_bytes()
    write = desk._atomic_write_text

    def fail(*_args):
        raise OSError('test disk failure before replace')

    monkeypatch.setattr(desk, '_atomic_write_text', fail)
    with pytest.raises(OSError, match='test disk failure'):
        _send(client, place=place)
    assert desk.STORE_PATH.read_bytes() == old
    monkeypatch.setattr(desk, '_atomic_write_text', write)
    sent = _send(client, place=place)
    assert sent.status_code == 200, sent.get_json()
    result = sent.get_json()
    assert result['campaign']['how']['suggested']['what'][0]['title'] == 'One post'
    assert _thread(client)[1]['suggested']['counts']['what'] == 1
    camp = desk.list_campaigns()[0]
    assert camp['state'] == 'draft' and not camp.get('approved') and not camp.get('chat')


def test_missing_agent_wrong_agent_and_cross_project_place_are_refused_before_model(rig):
    client, calls, _, _ = rig
    for ref in ('global:posy', 'global:ghost', {'ref': 'global:dave'}):
        assert _send(client, agent_ref=ref).status_code == 409
    assert _send(client, agent='global:posy').status_code == 400
    assert _send(client, url=BETA_URL, place={'surface': 'campaign', 'campaign_id': CID}).status_code == 404
    assert _send(client, place={'surface': 'home', 'campaign_id': CID}).status_code == 400
    desk.upsert_presence('alpha', {'desk_agent': 'global:ghost'})
    assert _send(client).status_code == 404
    desk.upsert_presence('alpha', {'desk_agent': None})
    for response in (_read(client), _send(client, place={'surface': 'campaign', 'campaign_id': CID})):
        assert response.status_code == 409 and 'no Desk agent' in response.get_json()['error']
    assert not calls


def test_agent_requests_are_refused_even_with_browser_headers(rig, monkeypatch):
    client, calls, _, _ = rig
    monkeypatch.setattr(caller_attribution, 'attribute_caller',
                        lambda *_: caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'agent-1'))
    assert _read(client).status_code == 403
    assert _send(client).status_code == 403
    assert not calls


def test_unattended_send_is_refused_and_dashboard_get_works_without_origin(rig, monkeypatch):
    client, calls, _, _ = rig
    monkeypatch.setattr('mc.unattended.agent_sessions', {'sid': {'status': 'running', 'trigger_type': 'dispatch'}})
    assert client.post(URL, json={'message': 'hi', 'place': HOME}).status_code == 403
    assert _read(client).status_code == 200
    assert not calls


@pytest.mark.parametrize('damage', ['bytes', 'thread'])
def test_unreadable_store_is_reported_and_preserved(rig, damage):
    client, calls, _, _ = rig
    assert _send(client).status_code == 200
    path = desk.STORE_PATH
    replacement = '{truncated'
    if damage == 'thread':
        store = json.loads(path.read_text(encoding='utf-8'))
        store['agent_threads']['alpha']['global:dave']['chat'] = None
        replacement = json.dumps(store)
    path.write_text(replacement, encoding='utf-8')
    for response in (_read(client), _send(client), _read(_app().test_client())):
        assert response.status_code == 503 and response.get_json()['error'] == 'desk_store_unreadable'
    kept = path if damage == 'thread' else next(path.parent.glob(path.name + '.unreadable-*'))
    assert kept.read_text(encoding='utf-8') == replacement
    assert path.exists() == (damage == 'thread')
    assert len(calls) == 1


@pytest.mark.parametrize('delivery', ['normal', 'recover', 'fast'])
def test_campaign_dispatch_result_returns_to_the_origin_agent_and_place(rig, monkeypatch, delivery):
    client, _, _, _ = rig
    launches = []
    place = {'surface': 'campaign', 'campaign_id': CID, 'piece_id': None}

    def launch(project_id, body):
        launches.append(body)
        assert project_id == 'alpha'
        return {'session_id': 'child-1'}

    def launch_entry(project_id, child):
        assert project_id == 'alpha' and child == 'child-1'
        body = launches[0]
        return {'_notify_session': body['notify_session'], 'task': body['task'],
                'character': {'scope': 'global', 'name': 'posy'}}

    def model(_provider, **kwargs):
        turn, _ = desk_dispatch.admission('claude', kwargs['project'], True)
        assert turn is not None
        with desk_dispatch.tool_session(turn) as token:
            response = client.post('/api/desk/dispatch-tool', headers={'X-Desk-Turn': token},
                                   json={'agent': 'global:posy', 'task': 'Review the brief'})
        assert response.status_code == 200, response.get_json()
        return _reply('The review was dispatched.')

    def lost_card(*_args):
        raise OSError('launch saved before chat card was written')

    def deliver():
        row = {'event_id': 'child-1:turn:1', 'parent_session_id': launches[0]['notify_session'], 'project_id': 'alpha'}
        result = {'child_session_id': 'child-1', 'summary': 'Review finished.', 'who': 'Posy'}
        assert desk_dispatch.deliver(row, result)

    append_card = desk_dispatch._append_dispatch

    def fast_result(turn, card):
        deliver()
        append_card(turn, card)

    monkeypatch.setattr(desk_story, '_call_model', model)
    monkeypatch.setattr(desk_dispatch, '_post_dispatch', launch)
    monkeypatch.setattr(desk_dispatch.desk_dispatch_model, 'launch_entry', launch_entry)
    if delivery == 'recover':
        monkeypatch.setattr(desk_dispatch, '_append_dispatch', lost_card)
    elif delivery == 'fast':
        monkeypatch.setattr(desk_dispatch, '_append_dispatch', fast_result)
    response = _send(client, place=place)
    assert response.status_code == (502 if delivery == 'recover' else 200), response.get_json()
    assert len(launches) == 1
    sink = launches[0]['notify_session']
    assert desk_dispatch_owner.from_sink(sink) == desk_dispatch_owner.Owner('agent', 'global:dave', 'alpha', place)
    desk.upsert_presence('alpha', {'desk_agent': 'global:posy'})
    deliver()
    deliver()
    assert _thread(client) == []
    desk.upsert_presence('alpha', {'desk_agent': 'global:dave'})
    turns = _thread(client)
    expected = {
        'normal': ['user', 'dispatch', 'agent', 'dispatch_result'],
        'recover': ['user', 'dispatch', 'dispatch_result'],
        'fast': ['user', 'dispatch', 'dispatch_result', 'agent'],
    }
    assert [t['role'] for t in turns] == expected[delivery]
    assert all(t['place'] == place for t in turns)
    assert next(t for t in turns if t['role'] == 'dispatch_result')['text'] == 'Review finished.'
    assert client.get(CAMPAIGN_URL).get_json()['thread'] == []
