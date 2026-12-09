"""A Studio article as a place of the one Desk conversation (`mc/desk_agent_place_article.py`).

Pinned: one model call per message with the text on screen as data; a proposal is
returned to the page and nothing is written to the article; bad input is refused
before the model is called; the old article thread is neither read nor written.
"""
from __future__ import annotations

import json

import pytest

from mc import desk, desk_agent_chat
from tests.test_desk_agent_chat import _send, rig  # noqa: F401
from tests.test_desk_campaign_chat import CID, _reply, env  # noqa: F401

OLD = [{'id': 'old-1', 'role': 'user', 'text': 'OLD ARTICLE TALK', 'at': '2026-01-01T00:00:00Z'}]
ARTICLE = {'id': 'art1', 'topic': 'Agents that wait', 'project_id': None, 'campaign_id': None, 'rev': 3,
           'tabs': [{'id': 't1', 'label': 'Draft', 'body': 'Saved text.'}], 'chat': OLD}


@pytest.fixture()
def article(rig):  # noqa: F811
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store.setdefault('studio_articles', {})['art1'] = json.loads(json.dumps(ARTICLE))
        desk._write_store(store)
    return rig


def _stored():
    with desk._store_lock:
        return desk._read_store(strict=True)['studio_articles']['art1']


def _say(client, message='Is the opening clear?', **over):
    place = over.pop('place', {'surface': 'article', 'campaign_id': None, 'piece_id': None, 'article': 'art1'})
    context = over.pop('context', {'tab_id': 't1', 'body': 'Typed just now.'})
    return _send(client, message, place=place, context=context, **over)


def test_a_question_is_one_call_with_the_text_on_screen_and_no_proposal(article):
    client, calls, answer, _ = article
    answer['text'] = json.dumps({'reply': 'Yes, it is.'})
    response = _say(client)
    assert response.status_code == 200, response.get_json()
    assert 'proposal' not in response.get_json()
    assert len(calls) == 1
    shown = json.loads(calls[0]['stdin_text'])['article']
    assert shown['tab']['body'] == 'Typed just now.' and shown['topic'] == 'Agents that wait'
    assert 'OLD ARTICLE TALK' not in calls[0]['stdin_text']
    assert _stored() == ARTICLE


def test_a_proposal_goes_to_the_page_and_writes_nothing(article):
    client, _, answer, _ = article
    answer['text'] = json.dumps({'reply': 'Here is a tighter one.', 'proposal': {'body': 'Tighter.'}})
    out = _say(client, 'tighten it').get_json()
    wanted = {'article_id': 'art1', 'tab_id': 't1', 'label': 'Draft', 'before': 'Typed just now.', 'body': 'Tighter.'}
    assert out['proposal'] == wanted
    assert out['turns'][1]['proposal'] == wanted
    assert _stored() == ARTICLE


def test_the_proposal_stays_on_the_reply_and_the_next_message_is_told_about_it(article):
    client, calls, answer, projects = article
    answer['text'] = json.dumps({'reply': 'Here is a tighter one.', 'proposal': {'body': 'Tighter.'}})
    _say(client, 'tighten it')
    saved = desk_agent_chat.read('alpha', projects.get)['thread']
    assert saved[-1]['proposal']['body'] == 'Tighter.'
    answer['text'] = json.dumps({'reply': 'Sure.'})
    _say(client, 'shorter still', context={'tab_id': 't1', 'body': 'Tighter.'})
    shown = json.loads(calls[-1]['stdin_text'])['article']['latest_proposal']
    assert shown == {'body': 'Tighter.', 'status': 'applied'}


def test_an_unusable_proposal_keeps_the_reply_and_says_so(article):
    client, _, answer, _ = article
    answer['text'] = json.dumps({'reply': 'Rewritten.', 'proposal': {'body': '   '}})
    out = _say(client, 'rewrite').get_json()
    assert 'proposal' not in out
    assert 'No proposal' in out['turns'][1]['text']


@pytest.mark.parametrize('over,status', [
    ({'place': {'surface': 'studio', 'campaign_id': None, 'piece_id': None, 'article': 'art1'}}, 400),
    ({'place': {'surface': 'article', 'campaign_id': None, 'piece_id': None, 'article': 'missing'}}, 404),
    ({'context': None}, 400),
    ({'context': {'tab_id': 't9', 'body': 'x'}}, 409),
])
def test_unusable_input_is_refused_before_the_model_is_called(article, over, status):
    client, calls, _, _ = article
    response = _say(client, **over)
    assert response.status_code == status, response.get_json()
    assert not calls


def test_another_projects_article_is_not_readable(article):
    client, calls, _, _ = article
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store['studio_articles']['art1']['project_id'] = 'somewhere-else'
        desk._write_store(store)
    assert _say(client).status_code == 404
    assert not calls


def _owned(**over):
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store.setdefault('campaigns', {})['camp-b'] = {'id': 'camp-b', 'project_id': 'beta'}
        store['campaigns']['camp-a2'] = {'id': 'camp-a2', 'project_id': 'alpha'}
        store['studio_articles']['art1'].update(over)
        desk._write_store(store)


@pytest.mark.parametrize('stored', [
    {'project_id': None, 'campaign_id': 'camp-b'},
    {'project_id': 'alpha', 'campaign_id': 'camp-b'},
    {'project_id': 'beta', 'campaign_id': None},
    {'project_id': None, 'campaign_id': 'camp-gone'},
])
def test_an_article_whose_stored_parents_are_elsewhere_is_refused(article, stored):
    client, calls, _, _ = article
    _owned(**stored)
    response = _say(client)
    assert response.status_code == 404, response.get_json()
    assert not calls


def test_a_named_campaign_never_overrides_the_articles_own(article):
    client, calls, _, _ = article
    _owned(project_id='alpha', campaign_id=CID)
    place = {'surface': 'article', 'campaign_id': 'camp-a2', 'piece_id': None, 'article': 'art1'}
    response = _say(client, place=place)
    assert response.status_code == 409, response.get_json()
    assert not calls
