"""MC-1246: releasing a social draft releases exactly the text the person saw.

The list hands the page a `release_digest` with every draft, the page sends it
back unchanged, and the approve route refuses, before anything changes, unless
the stored draft still matches it.
"""
import json
import sys
import threading
import types
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

HUMAN = {'Origin': 'http://localhost:5199'}  # a person at the dashboard; an agent's curl sends none
QUEUE = '/api/project/proj1/social/queue'


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import server  # noqa: F401  (registers the blueprint on first import)
    from mc.blueprints import local_auth as la
    from mc.blueprints import project_routes as pr

    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    data_dir = tmp_path / 'projects'
    data_dir.mkdir()
    uploads = tmp_path / 'uploads'
    uploads.mkdir()
    monkeypatch.setattr(pr, 'DATA_DIR', data_dir)
    monkeypatch.setattr(pr, '_DATA_ROOT', tmp_path)
    monkeypatch.setattr(pr, 'UPLOADS_DIR', uploads)
    monkeypatch.setattr(pr, 'PROJECTS_BASE', tmp_path)
    monkeypatch.setattr(pr, 'get_manager',
                        lambda pid: types.SimpleNamespace(lock=threading.Lock()))
    (data_dir / 'proj1.json').write_text(json.dumps({'id': 'proj1', 'name': 'Proj 1'}), encoding='utf-8')

    server.app.config['TESTING'] = True
    c = server.app.test_client()
    c.data_dir, c.uploads, c.pr, c.app = data_dir, uploads, pr, server.app
    return c


def _add(client, **fields):
    body = {'platform': 'x', 'body': 'Shipped the thing.', 'originated': False,
            'voice': 'personal', **fields}
    return client.post(QUEUE, json=body).get_json()['item']


def _listed(client):
    return client.get(QUEUE).get_json()[0]


def _stored(client):
    return json.loads((client.data_dir / 'proj1.json').read_text(encoding='utf-8'))['social_queue'][0]


def _rewrite(client, **fields):
    """A change made somewhere else, to a field no route edits too."""
    path = client.data_dir / 'proj1.json'
    record = json.loads(path.read_text(encoding='utf-8'))
    record['social_queue'][0].update(fields)
    path.write_text(json.dumps(record), encoding='utf-8')


def _release(client, item_id, digest, client_=None):
    body = {'decided_by': 'user'}
    if digest is not None:
        body['digest'] = digest
    return (client_ or client).post(f'{QUEUE}/{item_id}/approve', json=body, headers=HUMAN)


def _assert_untouched(client, status='pending'):
    stored = _stored(client)
    assert stored['status'] == status
    assert stored['decided_at'] is None
    assert stored['released_unedited'] is False


def test_a_draft_edited_after_the_list_was_read_is_not_released(client):
    item = _add(client)
    seen = _listed(client).get('release_digest')
    client.patch(f"{QUEUE}/{item['id']}", json={'body': 'Text nobody has read.'})

    res = _release(client, item['id'], seen)

    assert res.status_code == 409, res.get_json()
    assert 'changed' in res.get_json()['error']
    _assert_untouched(client)


def test_an_unchanged_draft_is_released(client):
    item = _add(client)
    res = _release(client, item['id'], _listed(client)['release_digest'])
    assert res.status_code == 200, res.get_json()
    assert _stored(client)['status'] == 'approved'
    assert _stored(client)['decided_at']


def test_a_release_without_a_digest_is_refused(client):
    item = _add(client)
    res = _release(client, item['id'], None)
    assert res.status_code == 400, res.get_json()
    assert res.get_json()['error']
    _assert_untouched(client)


@pytest.mark.parametrize('change', [
    {'body': 'Other words.'},
    {'body': 'Shipped the thing. '},
    {'platform': 'linkedin'},
    {'voice': 'clayrune'},
    {'originated': True, 'body': 'Shipped the thing.'},
    {'media': ['elsewhere.png']},
], ids=['text', 'trailing-space', 'platform', 'voice', 'originated', 'media-list'])
def test_a_change_to_any_covered_field_refuses_the_release(client, change):
    item = _add(client)
    seen = _listed(client)['release_digest']
    _rewrite(client, **change)

    res = _release(client, item['id'], seen)

    assert res.status_code == 409, res.get_json()
    _assert_untouched(client)


def test_a_status_changed_elsewhere_refuses_the_release(client):
    item = _add(client)
    seen = _listed(client)['release_digest']
    client.post(f"{QUEUE}/{item['id']}/reject", json={'note': ''})  # refused: needs a note
    client.patch(f"{QUEUE}/{item['id']}", json={'status': 'rejected'})

    res = _release(client, item['id'], seen)

    assert res.status_code == 409, res.get_json()
    assert _stored(client)['status'] == 'rejected'


def test_one_draft_cannot_be_released_with_anothers_digest(client):
    first = _add(client)
    _add(client)
    by_id = {i['id']: i['release_digest'] for i in client.get(QUEUE).get_json()}
    other = next(digest for item_id, digest in by_id.items() if item_id != first['id'])
    assert _release(client, first['id'], other).status_code == 409


def test_new_bytes_under_the_same_file_name_refuse_the_release(client):
    picture = client.uploads / 'shot.png'
    picture.write_bytes(b'first picture')
    item = _add(client, media=[str(picture)])
    listed = _listed(client)
    assert listed['release_media'][0]['name'] == 'shot.png'
    assert listed['release_media'][0]['kind'] == 'image'
    picture.write_bytes(b'a different picture, same name')

    res = _release(client, item['id'], listed['release_digest'])

    assert res.status_code == 409, res.get_json()
    _assert_untouched(client)
    assert _release(client, item['id'], _listed(client)['release_digest']).status_code == 200


def test_a_file_outside_the_desk_media_folders_is_named_but_not_linked(client, tmp_path):
    outside = tmp_path / 'outside.png'
    outside.write_bytes(b'x')
    _add(client)
    _rewrite(client, media=[str(outside)])
    assert _listed(client)['release_media'] == [{'name': 'outside.png', 'kind': 'image', 'src': None}]


def test_the_digest_is_never_stored_on_the_project_record(client):
    item = _add(client)
    _release(client, item['id'], _listed(client)['release_digest'])
    client.patch(f"{QUEUE}/{item['id']}", json={'note': 'n'})
    stored = _stored(client)
    assert 'release_digest' not in stored and 'release_media' not in stored


def test_an_edit_that_lands_just_before_the_write_is_still_refused(client, monkeypatch):
    """The comparison is inside the write that flips the status, so there is no
    moment between them for another edit to slip into."""
    item = _add(client)
    seen = _listed(client)['release_digest']
    real = client.pr.mutate_project

    def edit_first(project_id, fn):
        _rewrite(client, body='Slipped in between.')
        return real(project_id, fn)

    monkeypatch.setattr(client.pr, 'mutate_project', edit_first)
    res = _release(client, item['id'], seen)

    assert res.status_code == 409, res.get_json()
    _assert_untouched(client)


def test_two_releases_at_once_release_it_once(client):
    item = _add(client)
    seen = _listed(client)['release_digest']
    start = threading.Barrier(2)
    codes = []

    def press():
        own = client.app.test_client()
        start.wait(timeout=5)
        codes.append(_release(client, item['id'], seen, own).status_code)

    threads = [threading.Thread(target=press) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert sorted(codes) == [200, 409]
    assert _stored(client)['status'] == 'approved'


def test_an_agent_with_a_good_digest_is_still_refused(client):
    item = _add(client)
    res = client.post(f"{QUEUE}/{item['id']}/approve",
                      json={'digest': _listed(client)['release_digest']})
    assert res.status_code == 403
    _assert_untouched(client)
