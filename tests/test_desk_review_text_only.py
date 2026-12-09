"""On the review place the agent may change post text only (unit 17, fix round 2).
A time, picture prompt or video prompt from a review reply is refused and recorded."""
from __future__ import annotations

import json

import pytest

from tests.test_desk_agent_place_review import _say, post  # noqa: F401
from tests.test_desk_agent_chat import rig  # noqa: F401
from tests.test_desk_campaign_chat import env  # noqa: F401


@pytest.mark.parametrize('field,value', [('time', '09:30'), ('image_prompt', 'A desk at dawn'),
                                         ('video_prompt', 'A slow pan across a desk')])
def test_a_review_reply_cannot_change_anything_but_the_text(post, field, value):
    (client, _, answer, _), piece, version = post
    answer['text'] = json.dumps({'reply': 'Done.', 'edit': {'field': field, 'value': value}})
    out = _say(client, piece, version, 'change it').get_json()
    assert 'edit' not in out
    agent = out['turns'][1]
    assert agent['refused'].startswith('Not done from this screen:') and 'only the text' in agent['refused']


def test_a_review_reply_may_still_change_the_text(post):
    (client, _, answer, _), piece, version = post
    answer['text'] = json.dumps({'reply': 'Done.', 'edit': {'field': 'text', 'value': 'A shorter post.'}})
    out = _say(client, piece, version, 'rewrite it').get_json()
    assert out['edit'] == {'field': 'text', 'value': 'A shorter post.'}
    assert 'refused' not in out['turns'][1]
