"""Article ownership at the write (unit 17, fix round 2).

Pinned: attaching an article to a campaign advances its revision, so an editor that
loaded it earlier cannot save its old campaign back; an article with a known project
and a campaign that no longer exists is refused, not given another campaign; a
proposal saved before status existed is an open proposal, not a crash.
"""
from __future__ import annotations

import pytest

from mc import desk, desk_article_chat
from mc import desk_agent_place_article as place_article
from tests.test_desk_agent_place_article import (  # noqa: F401
    _owned, _proposed, _say, _stored, article, rig)
from tests.test_desk_campaign_chat import env  # noqa: F401
from tests.test_desk_studio_articles import CID, _put, client as studio_client  # noqa: F401


def test_attach_advances_the_article_revision(studio_client):
    client = studio_client
    assert _put(client).status_code == 200
    before = client.get('/api/desk/studio/articles/art-1').get_json()['rev']
    assert client.post('/api/desk/studio/articles/art-1/attach', json={'campaign_id': CID}).status_code == 201
    assert client.get('/api/desk/studio/articles/art-1').get_json()['rev'] == before + 1
    # The editor that loaded the draft before the attach cannot save its old campaign over it.
    stale = _put(client, rev=before, campaign_id=None)
    assert stale.status_code == 409
    assert client.get('/api/desk/studio/articles/art-1').get_json()['campaign_id'] == CID


def test_a_project_article_with_a_missing_campaign_takes_no_other_campaign(article):
    client, calls, _, _ = article
    _owned(project_id='alpha', campaign_id='camp-gone')
    place = {'surface': 'article', 'campaign_id': 'camp-a2', 'piece_id': None, 'article': 'art1'}
    response = _say(client, place=place)
    assert response.status_code == 404, response.get_json()
    assert not calls
    with desk._store_lock:
        store = desk._read_store(strict=True)
    with pytest.raises(place_article.PieceError) as refused:
        place_article.check_handoff(store, {'article': 'art1'}, 'alpha')
    assert refused.value.status == 404


def test_a_proposal_saved_without_a_status_can_be_accepted(article):
    client, _, answer, _ = article
    turn = _proposed(client, answer)
    with desk._store_lock:
        store = desk._read_store(strict=True)
        saved = place_article.find_proposal(store, 'art1', turn['id'])
        del saved['proposal']['status']
        desk._write_store(store)
    out = desk_article_chat.apply_proposal('art1', turn['id'], {'action': 'accept', 'rev': 3})
    assert out['article']['tabs'][0]['body'] == 'Tighter.'
    assert out['turn']['proposal']['status'] == 'applied'
    assert _stored()['rev'] == 4
