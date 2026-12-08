"""Desk chat proposes copy and leaves persistence to the existing human editor."""
import json

import pytest

from mc import desk, desk_pieces, desk_post_text_edit
from tests.test_desk_agent_chat import HOME, _send, _thread, env, rig  # noqa: F401
from tests.test_desk_campaign_chat import _piece

WORDS = 'Here is the rewrite.'
REPLACEMENT = 'A new opening.\n\n<img src=x onerror=alert(1)>'
EDIT = {'field': 'text', 'value': REPLACEMENT}


@pytest.fixture
def post():
    return _piece('A post', body='Original text.\nWith another line.')


def place(post):
    return {'surface': 'composer', 'piece_id': post['id']}


def proposal(answer, edit):
    answer['text'] = json.dumps({'reply': WORDS, 'suggest': None, 'edit': edit})


def test_a_valid_edit_is_transient_and_the_thread_records_only_the_summary(rig, post):
    client, calls, answer, _ = rig
    original = json.dumps(desk._read_store()['pieces'][post['id']], sort_keys=True).encode()
    proposal(answer, EDIT)
    response = _send(client, 'Rewrite this post', place=place(post))
    assert response.status_code == 200
    result = response.get_json()
    assert result['edit'] == EDIT
    assert result['turns'][-1]['place']['piece_id'] == post['id']
    assert 'only when the' in calls[-1]['prompt']
    stored = desk._read_store()
    assert json.dumps(stored['pieces'][post['id']], sort_keys=True).encode() == original
    assert 'A new opening.' not in desk.STORE_PATH.read_text(encoding='utf-8')
    turn = _thread(client)[-1]
    assert turn['text'] == 'Proposed new text for A post'
    assert 'edit' not in turn


@pytest.mark.parametrize('edit,reason', [
    ({'field': 'media', 'value': 'x'}, 'unknown or invalid post suggestion'),
    ({'field': 'time', 'value': '2026-12-09T12:00:00Z'}, 'unknown or invalid post suggestion'),
    ({'field': 'time', 'value': '25:00'}, 'unknown or invalid post suggestion'),
    ({'field': 'video_prompt', 'value': ''}, 'unknown or invalid post suggestion'),
    ({'field': 'text', 'value': ['x']}, 'must be a string'),
    ({'field': 'text', 'value': 'x' * (desk_pieces.MAX_BODY + 1)}, 'exceeds'),
    ({'field': 'text', 'value': '🌿' * (desk_pieces.MAX_BODY // 2 + 1)}, 'exceeds'),
    ({'field': 'text', 'value': '\ud800'}, 'invalid Unicode'),
    ({**EDIT, 'piece_id': 'other-post'}, 'only a field and its value'),
    ([EDIT, {'field': 'text', 'value': 'second'}], 'only a field and its value'),
])
def test_invalid_edits_are_logged_without_losing_the_words(rig, post, monkeypatch, edit, reason):
    client, _, answer, _ = rig
    logs = []
    monkeypatch.setattr(desk_post_text_edit, '_log', lambda text, **_: logs.append(text))
    proposal(answer, edit)
    response = _send(client, 'Rewrite this post', place=place(post))
    assert response.status_code == 200
    result = response.get_json()
    assert 'edit' not in result and result['turns'][-1]['text'] == WORDS
    assert len(logs) == 1 and reason in logs[0]


@pytest.mark.parametrize('field,value', [('time', '16:20'), ('image_prompt', 'An illustrated tree'),
                                         ('video_prompt', 'The leaves move in a light wind')])
def test_fill_suggestions_return_without_editing_the_post(rig, post, field, value):
    client, _, answer, _ = rig
    original = desk_pieces.get_piece(post['id'])
    edit = {'field': field, 'value': value}
    proposal(answer, edit)
    response = _send(client, f'Suggest a {field} for this post', place=place(post))
    assert response.status_code == 200
    assert response.get_json()['edit'] == edit
    assert desk_pieces.get_piece(post['id']) == original
    assert 'edit' not in _thread(client)[-1]


def test_second_edit_key_is_dropped_and_logged(rig, post, monkeypatch):
    client, _, answer, _ = rig
    logs = []
    monkeypatch.setattr(desk_post_text_edit, '_log', lambda text, **_: logs.append(text))
    answer['text'] = '{"reply": "Here is the rewrite.", "edit": ' + json.dumps(EDIT) + (
        ', "edit": {"field": "text", "value": "second"}}')
    response = _send(client, 'Rewrite this post', place=place(post))
    assert response.status_code == 200
    assert response.get_json()['edit'] == EDIT
    assert response.get_json()['turns'][-1]['text'] == 'Proposed new text for A post'
    assert logs == ['[desk] dropped post text edit: second edit in the same reply']


def test_without_a_post_in_the_message_place_the_model_cannot_target_one(rig, post):
    client, calls, answer, _ = rig
    assert _send(client, place=place(post)).status_code == 200
    proposal(answer, EDIT)
    response = _send(client, 'Rewrite the earlier post', place=HOME)
    assert response.status_code == 200
    assert 'edit' not in response.get_json()
    assert response.get_json()['turns'][-1]['text'] == WORDS
    assert 'full replacement' not in calls[-1]['prompt']


@pytest.mark.parametrize('state', ['approved', 'scheduled'])
def test_existing_save_requires_returning_to_review_before_either_kind_of_edit(rig, post, state):
    client, _, answer, _ = rig
    piece_id = post['id']
    desk_pieces.add_version(piece_id, 'ch-x', version_id='version')
    with desk._store_lock:
        store = desk._read_store()
        store['pieces'][piece_id]['versions'][0].update(state=state, approved={'at': '2026-12-07'})
        desk._write_store(store)
    url = f'/api/desk/pieces/{piece_id}'
    assert client.patch(url, json={'body': 'Typed text'}).status_code == 409
    proposal(answer, EDIT)
    response = _send(client, 'Rewrite this post', place=place(post))
    assert response.status_code == 200
    change = {'body': response.get_json()['edit']['value']}
    assert client.patch(url, json=change).status_code == 409
    assert desk._read_store()['pieces'][piece_id]['versions'][0]['state'] == state
    assert client.patch(f'{url}/versions/version', json={'state': 'needs_review'}).status_code == 200
    saved = client.patch(url, json=change)
    assert saved.status_code == 200
    assert saved.get_json()['body'] == REPLACEMENT
    version = saved.get_json()['versions'][0]
    assert version['state'] == 'needs_review' and version['approved'] is None
