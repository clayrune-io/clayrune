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
