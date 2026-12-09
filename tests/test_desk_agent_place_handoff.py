"""A storyboard or an article with no campaign can still hand work to a hired agent.

The real hand-off path (the `writer_launches` rig: real tool route and dispatch
entry, fake CLI process). Pinned: the launch carries a Desk sink that parses back
and the card and result land in the agent's thread with their place; an unbound
article hands on nothing; the stored owner is checked again when the tool runs.
"""
from __future__ import annotations

import json

import pytest

from mc import desk, desk_dispatch, desk_dispatch_owner as owners, desk_pieces as _pieces
from tests.test_desk_agent_chat import _send, _thread, rig  # noqa: F401
from tests.test_desk_agent_place_review import post, writer_launches  # noqa: F401
from tests.test_desk_campaign_chat import env  # noqa: F401

SCENES = [{'label': 'Open', 'line': 'A desk.', 'duration_sec': 4}]


def _article(art_id: str, project_id: str | None) -> None:
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store.setdefault('studio_articles', {})[art_id] = {
            'id': art_id, 'topic': 'T', 'project_id': project_id, 'rev': 1,
            'tabs': [{'id': 'x', 'label': 'X', 'body': 'Old.'}]}
        desk._write_store(store)


def _article_place(art_id: str) -> dict:
    return {'surface': 'article', 'campaign_id': None, 'piece_id': None, 'article': art_id}


def _board_place(kind: str, oid: str) -> dict:
    return {'surface': 'storyboard', 'campaign_id': None, 'piece_id': oid if kind == 'piece' else None,
            'board': {'kind': kind, 'id': oid}, 'scene': None}


def _ask(client, place):
    context = ({'story': 'A story.', 'scenes': SCENES} if place['surface'] == 'storyboard'
               else {'tab_id': 'x', 'body': 'Old.'})
    return _send(client, 'have posy build a page', place=place, context=context)


@pytest.mark.parametrize('where', ['studio board', 'post board', 'article'])
def test_work_with_no_campaign_is_handed_on_and_comes_back(rig, writer_launches, where):
    client = rig[0]
    launched, _ = writer_launches
    if where == 'article':
        _article('art1', 'alpha')
        place = _article_place('art1')
    elif where == 'studio board':
        place = _board_place('studio', 'draft1')
    else:
        video = _pieces.create_piece(None, 'video', 'Clip', project_id='alpha')
        place = _board_place('piece', video['id'])
    response = _ask(client, place)
    assert response.status_code == 200, response.get_json()
    assert len(launched) == 1 and launched[0].startswith(f'Origin: Desk {place["surface"]} (Desk conversation), agent ')
    assert [t['role'] for t in response.get_json()['thread']] == ['user', 'dispatch', 'agent']
    with desk._store_lock:
        sink = desk._read_store()['agent_threads']['alpha']['global:dave']['dispatch_sessions']['child-1']['sink']
    owner = owners.from_sink(sink)
    assert owner is not None and owner.project_id == 'alpha' and owner.place['surface'] == place['surface']
    assert desk_dispatch.deliver({'parent_session_id': sink, 'project_id': 'alpha', 'event_id': 'child-1:turn:1'},
                                 {'status': 'completed', 'summary': 'Built it.', 'who': 'Posy'})
    last = _thread(client)[-1]
    assert (last['role'], last['text']) == ('dispatch_result', 'Built it.')


def test_an_article_with_no_stored_project_hands_nothing_on(rig, writer_launches):
    launched, runs = writer_launches
    _article('loose', None)
    assert _ask(rig[0], _article_place('loose')).status_code == 200
    assert launched == [] and 'CLAYRUNE_DESK_TURN' not in runs[0].env


@pytest.mark.parametrize('surface', ['article', 'storyboard'])
def test_the_stored_owner_is_checked_again_when_the_tool_runs(rig, writer_launches, surface):
    client, _, _, projects = rig
    launched, _ = writer_launches
    if surface == 'article':
        _article('art1', 'alpha')
        place = _article_place('art1')
    else:
        video = _pieces.create_piece(None, 'video', 'Clip', project_id='alpha')
        place = _board_place('piece', video['id'])
    owner = owners.Owner('agent', 'global:dave', 'alpha', place)
    assert owners.from_sink(owner.sink) == owner
    turn_user = {'id': 'tn-1', 'role': 'user', 'text': 'go', 'at': 'now'}
    with desk_dispatch.typed_turn(owner, projects['alpha'], 'Dave', turn_user) as turn, \
            desk_dispatch.tool_session(turn) as token:
        with desk._store_lock:   # it moved to another project while the agent was answering
            store = desk._read_store(strict=True)
            if surface == 'article':
                store['studio_articles']['art1']['project_id'] = 'beta'
            else:
                store['pieces'][place['piece_id']]['project_id'] = 'beta'
            desk._write_store(store)
        sent = client.post('/api/desk/dispatch-tool', headers={'X-Desk-Turn': token},
                           json={'agent': 'global:posy', 'task': 'Build it'})
    assert sent.status_code == 404, sent.get_json()
    assert launched == []


def test_a_campaignless_sink_of_any_other_screen_is_refused():
    owner = owners.Owner('agent', 'global:dave', 'alpha', {'surface': 'home', 'campaign_id': None, 'piece_id': None})
    assert owners.from_sink(owner.sink) is None
