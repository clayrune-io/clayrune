"""Each screen of the one Desk conversation accepts only its own operations.

Pinned: a reply carrying anything else has it removed before any write and the saved
turn says so; a malformed scene proposal writes nothing but the conversation; a
screen with no handler still saves campaign suggestions.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from mc import desk, desk_pieces as _pieces
from tests.test_desk_agent_chat import _send, _thread, rig  # noqa: F401
from tests.test_desk_campaign_chat import CID, _piece, env  # noqa: F401

LATER = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(timespec='seconds')
SUGGEST = {'what': [{'title': 'SNEAKED IN'}], 'when': [{'at': LATER, 'label': 'SNEAKED TIME'}]}
SCENES = [{'label': 'Open', 'line': 'A desk.', 'duration_sec': 4},
          {'label': 'Close', 'line': 'Fade out.', 'duration_sec': 3}]
EDIT = {'field': 'text', 'value': 'SNEAKED TEXT'}


def _stored():
    """What a reply could write besides the conversation."""
    with desk._store_lock:
        store = desk._read_store(strict=True)
    return json.dumps({k: store.get(k) for k in ('campaigns', 'pieces', 'studio_articles', 'storyboards')},
                      sort_keys=True, default=str)


def _board_turn(client, piece_id):
    place = {'surface': 'storyboard', 'campaign_id': CID, 'piece_id': piece_id,
             'board': {'kind': 'piece', 'id': piece_id}, 'scene': None}
    return _send(client, 'tighten it', place=place, context={'story': 'A story.', 'scenes': SCENES})


@pytest.mark.parametrize('change,applies', [({'remove': [1]}, True), ({'remove': [9]}, False)])
def test_a_storyboard_reply_writes_nothing_but_the_scene_change(rig, change, applies):
    client, calls, answer, _ = rig
    video = _pieces.create_piece(CID, 'video', 'Clip')
    answer['text'] = json.dumps({'reply': 'Done.', 'change': change, 'suggest': SUGGEST,
                                 'proposal': {'body': 'x'}, 'revise': 'do it'})
    before = _stored()
    out = _board_turn(client, video['id']).get_json()
    assert _stored() == before and 'campaign' not in out
    assert ('change' in out) is applies
    assert 'proposal' not in out and 'revise' not in out and 'edit' not in out
    note = out['turns'][1]['refused']
    assert 'campaign suggestions' in note and 'a draft proposal' in note
    assert _thread(client)[1]['refused'] == note
    assert 'set "suggest" to null' in calls[0]['prompt']


def test_an_article_reply_keeps_only_the_proposal(rig):
    client, _, answer, _ = rig
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store.setdefault('studio_articles', {})['art1'] = {
            'id': 'art1', 'topic': 'T', 'project_id': 'alpha', 'campaign_id': CID, 'rev': 1,
            'tabs': [{'id': 'x', 'label': 'X', 'body': 'Old.'}]}
        desk._write_store(store)
    answer['text'] = json.dumps({'reply': 'Here.', 'proposal': {'body': 'New.'}, 'suggest': SUGGEST,
                                 'change': {'remove': [1]}})
    before = _stored()
    out = _send(client, 'rewrite', place={'surface': 'article', 'campaign_id': CID, 'piece_id': None, 'article': 'art1'},
                context={'tab_id': 'x', 'body': 'Old.'}).get_json()
    assert _stored() == before and 'campaign' not in out and 'change' not in out
    assert out['proposal']['body'] == 'New.'
    assert 'campaign suggestions' in out['turns'][1]['refused'] and 'storyboard change' in out['turns'][1]['refused']


def test_a_review_reply_keeps_the_instruction_and_the_text_but_saves_no_suggestion(rig):
    client, _, answer, _ = rig
    piece = _pieces.add_version(_piece('Restore')['id'], 'ch-x', body='Old text.')
    place = {'surface': 'campaign', 'campaign_id': CID, 'piece_id': piece['id'], 'revise': piece['versions'][0]['id']}
    answer['text'] = json.dumps({'reply': '', 'edit': EDIT, 'suggest': SUGGEST, 'change': {'remove': [1]}})
    before = _stored()
    out = _send(client, 'write it yourself', place=place).get_json()
    assert out['edit'] == EDIT, out
    assert 'campaign' not in out
    assert json.loads(_stored())['campaigns'] == json.loads(before)['campaigns']
    assert 'campaign suggestions' in out['turns'][1]['refused']


def test_a_screen_with_no_handler_still_saves_suggestions(rig):
    client, _, answer, _ = rig
    answer['text'] = json.dumps({'reply': 'Saved.', 'suggest': SUGGEST})
    out = _send(client, 'suggest content', place={'surface': 'campaign', 'campaign_id': CID, 'piece_id': None}).get_json()
    assert out['campaign'] and 'refused' not in out['turns'][1]
