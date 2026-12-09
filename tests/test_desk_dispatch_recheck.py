"""A campaign-backed hand-off checks the article it started from when the tool runs
(unit 17, fix round 2). The campaign check alone passed while the article's stored
project had moved to another project during the model call."""
from __future__ import annotations

import pytest

from mc import desk, desk_dispatch, desk_dispatch_owner as owners
from tests.test_desk_agent_chat import rig  # noqa: F401
from tests.test_desk_agent_place_handoff import _article
from tests.test_desk_agent_place_review import post, writer_launches  # noqa: F401
from tests.test_desk_campaign_chat import CID, env  # noqa: F401


def test_a_campaign_article_that_moved_project_hands_nothing_on(rig, writer_launches):
    client, _, _, projects = rig
    launched, _ = writer_launches
    _article('art1', 'alpha')
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store['studio_articles']['art1']['campaign_id'] = CID
        desk._write_store(store)
    place = {'surface': 'article', 'campaign_id': CID, 'piece_id': None, 'article': 'art1'}
    owner = owners.Owner('agent', 'global:dave', 'alpha', place)
    turn_user = {'id': 'tn-1', 'role': 'user', 'text': 'go', 'at': 'now'}
    with desk_dispatch.typed_turn(owner, projects['alpha'], 'Dave', turn_user) as turn, \
            desk_dispatch.tool_session(turn) as token:
        with desk._store_lock:   # the draft moved to another project while the agent answered
            store = desk._read_store(strict=True)
            store['studio_articles']['art1']['project_id'] = 'beta'
            desk._write_store(store)
        sent = client.post('/api/desk/dispatch-tool', headers={'X-Desk-Turn': token},
                           json={'agent': 'global:posy', 'task': 'Build it'})
    assert sent.status_code == 404, sent.get_json()
    assert launched == []


def test_a_campaign_article_moved_to_another_campaign_hands_nothing_on(rig, writer_launches):
    """Fenn 3, finding 3: the turn named camp-c; the draft was moved to another campaign
    of the same project while the agent answered. The hand-off compares the two."""
    client, _, _, projects = rig
    launched, _ = writer_launches
    _article('art1', 'alpha')
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store['campaigns']['camp-a2'] = {**store['campaigns'][CID], 'id': 'camp-a2'}
        store['studio_articles']['art1']['campaign_id'] = CID
        desk._write_store(store)
    place = {'surface': 'article', 'campaign_id': CID, 'piece_id': None, 'article': 'art1'}
    owner = owners.Owner('agent', 'global:dave', 'alpha', place)
    turn_user = {'id': 'tn-1', 'role': 'user', 'text': 'go', 'at': 'now'}
    with desk_dispatch.typed_turn(owner, projects['alpha'], 'Dave', turn_user) as turn, \
            desk_dispatch.tool_session(turn) as token:
        with desk._store_lock:
            store = desk._read_store(strict=True)
            store['studio_articles']['art1']['campaign_id'] = 'camp-a2'
            desk._write_store(store)
        sent = client.post('/api/desk/dispatch-tool', headers={'X-Desk-Turn': token},
                           json={'agent': 'global:posy', 'task': 'Build it'})
    assert sent.status_code == 409, sent.get_json()
    assert launched == []
