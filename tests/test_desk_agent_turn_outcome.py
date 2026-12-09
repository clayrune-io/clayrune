"""What became of a proposed change is saved with the reply (`mc/desk_agent_turn_outcome.py`)."""
from __future__ import annotations

import json

import pytest

from mc import desk
from tests.test_desk_agent_chat import DASHBOARD_POST, URL, _send, _thread, rig  # noqa: F401
from tests.test_desk_agent_place_review import _say as _review, post  # noqa: F401
from tests.test_desk_agent_place_story import _answer, _say as _story
from tests.test_desk_campaign_chat import env  # noqa: F401

OUTCOME = f'{URL}/outcome'


def _report(client, turn, state, **over):
    body = {'agent_ref': 'global:dave', 'turn_id': turn['id'], 'status': state, **over}
    return client.post(OUTCOME, json=body, headers=DASHBOARD_POST)


def _stored() -> bytes:
    assert desk.STORE_PATH is not None
    return desk.STORE_PATH.read_bytes()


@pytest.fixture
def changed(rig):  # noqa: F811
    client, _, answer, _ = rig
    answer['text'] = _answer('Shortened it.', {'scene': {'line': 'Door.'}})
    turn = _story(client, 'shorter', scene=2).get_json()['turns'][1]
    return client, turn


def test_a_proposed_change_is_saved_as_proposed(changed):
    client, turn = changed
    saved = _thread(client)[1]['outcome']
    assert saved == turn['outcome']
    assert saved['kind'] == 'change' and saved['status'] == 'proposed' and saved['summary']


@pytest.mark.parametrize('status,note', [('applied', ''), ('failed', 'the storyboard changed')])
def test_the_page_report_survives_a_reread_and_is_taken_once(changed, status, note):
    client, turn = changed
    response = _report(client, turn, status, note=note)
    assert response.status_code == 200, response.get_json()
    saved = _thread(client)[1]['outcome']
    assert saved['status'] == status and saved.get('note', '') == note
    other = 'failed' if status == 'applied' else 'applied'
    assert _report(client, turn, other).get_json()['outcome']['status'] == status
    assert _thread(client)[1]['outcome']['status'] == status


def test_a_writer_instruction_failure_can_be_reported_again_but_never_a_send(post):  # noqa: F811
    (client, _, answer, _), piece, version = post
    answer['text'] = json.dumps({'reply': 'Here is the instruction.', 'revise': 'Cut the second sentence.'})
    turn = _review(client, piece, version, 'shorter').get_json()['turns'][1]
    assert turn['outcome'] == {'kind': 'revise', 'status': 'proposed'}
    assert _report(client, turn, 'failed').get_json()['outcome']['status'] == 'failed'
    assert _report(client, turn, 'failed').get_json()['outcome']['status'] == 'failed'
    # The server records a send (tests/test_desk_revise_turn.py), the page cannot.
    assert _report(client, turn, 'sent').status_code == 400
    assert _thread(client)[-1]['outcome']['status'] == 'failed'


@pytest.mark.parametrize('over,code', [
    ({'status': 'sent'}, 400), ({'turn_id': 'tn-nope'}, 404), ({'agent_ref': 'global:posy'}, 404),
    ({'text': 'rewrite'}, 400), ({'status': None}, 400),
])
def test_an_unusable_report_writes_nothing(changed, over, code):
    client, turn = changed
    before = _stored()
    assert _report(client, turn, 'applied', **over).status_code == code
    assert _stored() == before


def test_only_a_person_can_report(changed):
    client, turn = changed
    before = _stored()
    response = client.post(OUTCOME, json={'agent_ref': 'global:dave', 'turn_id': turn['id'], 'status': 'applied'})
    assert response.status_code == 403
    assert _stored() == before
