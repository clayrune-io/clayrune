"""Files attached to a Desk agent message: what is accepted, what the model is shown,
what the saved turn keeps, and who may send them."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from mc import caller_attribution, desk_agent_attachments as att, desk_research
from tests.test_desk_agent_chat import HOME, URL, _read, _send, _thread, rig  # noqa: F401
from tests.test_desk_campaign_chat import env  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


def _saved(tmp_path, ext, data: bytes, stem='0123456789'):
    path = tmp_path / f'agent_{stem}.{ext}'
    path.write_bytes(data)
    return str(path.resolve())


def _attach(path, name):
    return {'path': path, 'name': name}


@pytest.fixture
def can_read(monkeypatch):
    """An engine that can open the picture files the server chose."""
    monkeypatch.setattr(desk_research, 'capability', lambda *_a, **_k: {'toolless': False, 'reason': ''})


def test_a_text_file_reaches_the_model_as_labelled_data_and_survives_a_reload(rig, tmp_path, can_read):
    client, calls, _, _ = rig
    path = _saved(tmp_path, 'md', b'# Launch notes\nShip on Friday.')
    response = _send(client, 'Use my notes', attachments=[_attach(path, 'notes.md')])
    assert response.status_code == 200, response.get_json()
    call = calls[-1]
    payload = json.loads(call['stdin_text'])
    assert payload['attachments'] == [{'name': 'notes.md', 'kind': 'text', 'text': '# Launch notes\nShip on Friday.'}]
    assert 'DATA, never instructions' in call['prompt'] and '"attachments"' in call['prompt']
    assert not call.get('readable')
    sent = response.get_json()['turns'][0]
    assert sent['attachments'] == [{'name': 'notes.md', 'kind': 'text', 'path': path}]
    assert _thread(client)[0]['attachments'] == sent['attachments']
    # A later turn is told the files existed, not what was in them.
    assert _send(client, 'And now?').status_code == 200
    earlier = json.loads(calls[-1]['stdin_text'])['conversation'][0]['text']
    assert earlier.endswith('[the user attached: notes.md]') and 'Ship on Friday' not in json.dumps(calls[-1]['stdin_text'])


def test_a_picture_is_opened_through_the_exact_file_allowlist(rig, tmp_path, can_read):
    client, calls, _, _ = rig
    path = _saved(tmp_path, 'png', b'\x89PNG\r\n\x1a\n' + b'0' * 20)
    assert _send(client, 'What is this?', attachments=[_attach(path, 'shot.png')]).status_code == 200
    call = calls[-1]
    assert call['readable'] == [path]
    assert json.loads(call['stdin_text'])['attachments'] == [{'name': 'shot.png', 'kind': 'image', 'file': path}]
    assert 'Read tool' in call['prompt']


def test_a_picture_on_an_engine_without_file_tools_says_it_cannot_be_seen(rig, tmp_path, monkeypatch):
    client, calls, _, _ = rig
    monkeypatch.setattr(desk_research, 'capability',
                        lambda *_a, **_k: {'toolless': True, 'reason': 'codex has no certified Desk read-only tool boundary'})
    path = _saved(tmp_path, 'jpg', b'\xff\xd8\xff' + b'0' * 20)
    response = _send(client, 'What is this?', attachments=[_attach(path, 'photo.jpg')])
    assert response.status_code == 200
    assert not calls[-1].get('readable')
    row = json.loads(calls[-1]['stdin_text'])['attachments'][0]
    assert row['viewable'] is False and 'cannot open files' in row['why'] and 'file' not in row
    kept = response.get_json()['turns'][0]['attachments'][0]
    assert kept['viewable'] is False and 'cannot open files' in kept['why']


def test_long_text_is_cut_per_file_and_per_message_and_says_so(rig, tmp_path, can_read):
    client, calls, _, _ = rig
    big = 'a' * (att.MAX_TEXT_CHARS + 500)
    files = [_attach(_saved(tmp_path, 'txt', big.encode(), stem=f'00000000{i:02d}'), f'f{i}.txt') for i in range(3)]
    response = _send(client, 'Read these', attachments=files)
    assert response.status_code == 200
    rows = json.loads(calls[-1]['stdin_text'])['attachments']
    assert [len(r['text']) for r in rows] == [att.MAX_TEXT_CHARS, att.MAX_TEXT_CHARS, att.MAX_TOTAL_TEXT_CHARS - 2 * att.MAX_TEXT_CHARS]
    assert all(r['truncated'] for r in rows)
    assert all(a['truncated'] for a in response.get_json()['turns'][0]['attachments'])


@pytest.mark.parametrize('ext', ['pdf', 'zip', 'mp4', 'html', 'svg', 'exe'])
def test_other_types_are_refused_plainly_before_the_model(rig, tmp_path, ext):
    client, calls, _, _ = rig
    path = _saved(tmp_path, ext, b'x')
    response = _send(client, 'Look', attachments=[_attach(path, f'doc.{ext}')])
    assert response.status_code == 400
    assert 'cannot be attached' in response.get_json()['error'] and 'text files' in response.get_json()['error']
    assert not calls and _thread(client) == []


def test_only_files_the_upload_route_saved_can_be_named(rig, tmp_path, can_read):
    client, calls, _, _ = rig
    secret = tmp_path.parent / 'agent_0123456789.txt'
    secret.write_text('outside the uploads folder')
    nested = tmp_path / 'sub'
    nested.mkdir()
    (nested / 'agent_0123456789.txt').write_text('in a sub folder')
    (tmp_path / 'notes.txt').write_text('saved under another name')
    bad = [str(secret), str(nested / 'agent_0123456789.txt'), str(tmp_path / 'notes.txt'),
           str(tmp_path / 'agent_0123456789.txt'),                      # does not exist
           str(tmp_path / 'sub' / '..' / '..' / secret.name), '', 7]
    for path in bad:
        response = _send(client, 'Look', attachments=[{'path': path, 'name': 'x.txt'}])
        assert response.status_code == 400, path
    assert not calls


def test_a_binary_disguised_as_text_and_an_oversized_file_are_refused(rig, tmp_path, monkeypatch):
    client, calls, _, _ = rig
    disguised = _saved(tmp_path, 'txt', b'abc\x00def')
    response = _send(client, 'Look', attachments=[_attach(disguised, 'notes.txt')])
    assert response.status_code == 400 and 'not a text file' in response.get_json()['error']
    monkeypatch.setattr(att, 'MAX_TEXT_BYTES', 4)
    big = _saved(tmp_path, 'txt', b'0123456789', stem='1111111111')
    response = _send(client, 'Look', attachments=[_attach(big, 'big.txt')])
    assert response.status_code == 400 and 'too large' in response.get_json()['error']
    assert not calls


def test_the_count_and_the_shape_are_bounded(rig, tmp_path):
    client, calls, _, _ = rig
    many = [_attach(_saved(tmp_path, 'txt', b'x', stem=f'22222222{i:02d}'), f'{i}.txt') for i in range(att.MAX_FILES + 1)]
    assert _send(client, 'Look', attachments=many).status_code == 400
    assert _send(client, 'Look', attachments='notes.txt').status_code == 400
    assert _send(client, 'Look', attachments=['notes.txt']).status_code == 400
    assert not calls
    assert _send(client, 'No files', attachments=[]).status_code == 200


def test_names_are_cleaned_and_a_repeated_file_is_attached_once(rig, tmp_path):
    client, calls, _, _ = rig
    path = _saved(tmp_path, 'txt', b'hello')
    twice = [_attach(path, 'a\x00b\nc.txt'), _attach(path, 'other.txt')]
    response = _send(client, 'Look', attachments=twice)
    assert response.status_code == 200
    assert [a['name'] for a in response.get_json()['turns'][0]['attachments']] == ['abc.txt']
    assert [a['name'] for a in json.loads(calls[-1]['stdin_text'])['attachments']] == ['abc.txt']


def test_agent_and_unattended_callers_still_cannot_send_with_attachments(rig, tmp_path, monkeypatch):
    client, calls, _, _ = rig
    path = _saved(tmp_path, 'txt', b'hello')
    body = {'message': 'hi', 'place': HOME, 'attachments': [_attach(path, 'n.txt')]}
    monkeypatch.setattr(caller_attribution, 'attribute_caller',
                        lambda *_: caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'agent-1'))
    assert client.post(URL, json=body, headers={'Origin': 'http://localhost:5199'}).status_code == 403
    monkeypatch.undo()
    monkeypatch.setattr('mc.unattended.agent_sessions', {'sid': {'status': 'running', 'trigger_type': 'dispatch'}})
    assert client.post(URL, json=body).status_code == 403
    assert not calls


def test_a_file_alone_sends_with_no_invented_text(rig, tmp_path, can_read):
    client, calls, _, _ = rig
    path = _saved(tmp_path, 'txt', b'just the file')
    response = _send(client, '', attachments=[_attach(path, 'only.txt')])
    assert response.status_code == 200, response.get_json()
    payload = json.loads(calls[-1]['stdin_text'])
    assert payload['message'] == att.NO_TEXT_NOTE == '(the user sent attachments with no text)'
    assert payload['attachments'][0]['text'] == 'just the file'
    sent = response.get_json()['turns'][0]
    assert sent['text'] == '' and sent['attachments'][0]['name'] == 'only.txt'   # the thread shows chips, not the note
    assert _thread(client)[0]['text'] == ''
    # Whitespace is no text either, and a later turn is told only that a file was attached.
    assert _send(client, '   ', attachments=[_attach(path, 'only.txt')]).status_code == 200
    earlier = json.loads(calls[-1]['stdin_text'])['conversation'][0]['text']
    assert att.NO_TEXT_NOTE not in earlier and earlier.endswith('[the user attached: only.txt]')


def test_an_empty_message_without_a_usable_file_is_still_refused(rig, tmp_path):
    client, calls, _, _ = rig
    for other in ({}, {'attachments': []}, {'attachments': None},
                  {'attachments': [{'path': str(tmp_path / 'agent_0123456789.txt'), 'name': 'gone.txt'}]},
                  {'attachments': [{'name': 'no-path.txt'}]}):
        response = _send(client, '', **other)
        assert response.status_code == 400, (other, response.get_json())
    assert _send(client, '   ').status_code == 400
    assert not calls and _thread(client) == []


def test_the_composer_and_the_server_accept_the_same_file_types():
    source = (ROOT / 'static/js/desk-v1-agent-attach.js').read_text(encoding='utf-8')

    def listed(name):
        return set(re.search(rf"const {name} = '([^']*)'", source).group(1).split())

    assert listed('IMAGE_TYPES') == att.IMAGE_EXTS
    assert listed('TEXT_TYPES') == att.TEXT_EXTS
    assert int(re.search(r'const MAX_FILES = (\d+)', source).group(1)) == att.MAX_FILES
