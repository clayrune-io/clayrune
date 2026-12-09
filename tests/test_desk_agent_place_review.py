"""The review screen as a place of the one Desk conversation (`mc/desk_agent_place_review.py`).

Pinned: one model call with the version on screen as data; a change request comes
back as an instruction the page offers, and starts nothing; the instruction keeps
the revise route's own length limit; a version of another post is refused.
"""
from __future__ import annotations

import json

import pytest

from mc import desk_pieces as _pieces
from tests.test_desk_agent_chat import _send, rig  # noqa: F401
from tests.test_desk_campaign_chat import CID, _piece, _reply, env  # noqa: F401


@pytest.fixture()
def post(rig, env):  # noqa: F811
    piece = _piece('Restore points')
    piece = _pieces.add_version(piece['id'], 'ch-x', body='Restore points keep your work.')
    return rig, piece, piece['versions'][0]['id']


def _say(client, piece, version, message='Is it too long?', **over):
    place = {'surface': 'campaign', 'campaign_id': CID, 'piece_id': piece['id'], 'revise': version}
    return _send(client, message, place=over.pop('place', place), **over)


def test_a_question_is_one_call_and_offers_nothing(post):
    (client, calls, answer, _), piece, version = post
    answer['text'] = json.dumps({'reply': 'No, it is fine.', 'suggest': None})
    response = _say(client, piece, version)
    assert response.status_code == 200, response.get_json()
    assert 'revise' not in response.get_json()
    assert len(calls) == 1
    assert json.loads(calls[0]['stdin_text'])['in_review']['title'] == piece['title']


def test_a_change_request_returns_the_instruction_and_starts_nothing(post, monkeypatch):
    (client, _, answer, _), piece, version = post
    from mc.blueprints import desk_routes
    started = []
    monkeypatch.setattr(desk_routes, 'dispatch_agent', lambda *a, **k: started.append(a))
    answer['text'] = json.dumps({'reply': 'I can ask for that.', 'revise': 'x' * 1500})
    out = _say(client, piece, version, 'shorten the second paragraph').get_json()
    assert out['revise'] == {'version_id': version, 'note': 'x' * 1000}
    assert out['turns'][1]['revise'] == out['revise']   # it waits on the reply for the person's press
    assert started == []


def test_a_version_that_is_not_on_this_post_is_refused(post):
    (client, calls, _, _), piece, _version = post
    assert _say(client, piece, 'nope').status_code == 404
    assert not calls
