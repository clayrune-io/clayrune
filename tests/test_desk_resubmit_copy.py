"""Calendar resubmit: a published post dragged to another day becomes a copy.

The original stays published and untouched; the copy has its own media files,
carries no approval, and Undo removes it only while nothing on it is approved.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from mc import desk, desk_pieces as pieces
from tests.test_desk_piece_duplicate import duplicate, env  # noqa: F401  (fixture)

NEXT = '2030-01-09T12:00:00Z'
NOON = '2030-01-09T20:00:00Z'
PUBLISHED = 'verified_published'


@pytest.fixture
def published(env):  # noqa: F811
    client, uploads, tmp = env
    with desk._store_lock:
        store = desk._read_store()
        store['pieces']['original']['versions'][0]['state'] = PUBLISHED
        desk._write_store(store)
    vid = desk._read_store()['pieces']['original']['versions'][0]['id']
    return client, uploads, tmp, vid


def raw(piece_id):
    return desk._read_store()['pieces'][piece_id]


def files(uploads):
    return sorted(p for p in Path(uploads).rglob('*') if p.is_file())


def resubmit(client, vid, **when):
    return duplicate(client, {'version_id': vid, **(when or {'scheduled_at': NEXT})})


def test_the_copy_takes_one_version_and_leaves_the_original_published(published):
    client, uploads, _, vid = published
    before = desk._read_store()['pieces']['original']
    reply = resubmit(client, vid)
    assert reply.status_code == 201, reply.get_json()
    post = reply.get_json()
    assert raw('original') == before and raw('original')['versions'][0]['state'] == PUBLISHED
    copy = raw(post['id'])
    assert copy['body'] == 'X customized' and copy['campaign_id'] == 'source'
    assert copy['copied_from'] == {'piece_id': 'original', 'version_id': vid}
    [version] = copy['versions']
    assert version['account_id'] == 'x' and version['scheduled_at'] == NEXT
    assert version['state'] == 'drafting' and version['revision'] == 0 and not version['claims_state']
    for key in ('approved', 'receipt', 'failure', 'slot_id'):
        assert version[key] is None
    assert 'manual' not in version and 'approved' not in copy


def test_the_copy_has_its_own_media_files(published):
    client, uploads, _, vid = published
    original = raw('original')['assets']
    copy = raw(resubmit(client, vid).get_json()['id'])['assets']
    assert [a['kind'] for a in copy] == [a['kind'] for a in original]
    assert not {a['path'] for a in copy} & {a['path'] for a in original}
    for was, now in zip(original, copy):
        old, new = (pieces._resolve_under_uploads(a['path']) for a in (was, now))
        assert old != new and old.read_bytes() == new.read_bytes()
        new.write_bytes(b'changed')
        assert old.read_bytes() == b'fixture'


def test_another_desk_write_finishes_while_resubmit_copies_media(published, monkeypatch):
    client, _, _, vid = published
    copying, resume_copy, writer_started = Event(), Event(), Event()
    write_file = pieces._write_library_file

    def pause_copy(*args, **kwargs):
        copying.set()
        assert resume_copy.wait(10), 'test did not release the media copy'
        return write_file(*args, **kwargs)

    def write_post():
        writer_started.set()
        pieces.create_piece('source', 'post', 'Concurrent write', piece_id='concurrent')

    monkeypatch.setattr(pieces, '_write_library_file', pause_copy)
    with ThreadPoolExecutor(max_workers=2) as threads:
        submitted = threads.submit(resubmit, client, vid)
        try:
            assert copying.wait(5), 'resubmit never entered the media writer'
            writer = threads.submit(write_post)
            assert writer_started.wait(5), 'concurrent writer never started'
            writer.result(timeout=2)
        finally:
            resume_copy.set()
        assert submitted.result(timeout=5).status_code == 201
    assert raw('concurrent')['title'] == 'Concurrent write'


def test_a_day_without_a_time_is_kept_on_the_post(published):
    client, _, _, vid = published
    post = resubmit(client, vid, planned_at=NOON).get_json()
    assert post['plannedAt'] == NOON and not post['versions'][0].get('publishAt')


def test_a_failed_write_leaves_no_half_made_media(published, monkeypatch):
    client, uploads, _, vid = published
    before = files(uploads)

    def boom(store):
        raise pieces.PieceError('disk full', 500)

    monkeypatch.setattr(desk, '_write_store', boom)
    assert resubmit(client, vid).status_code == 500
    assert files(uploads) == before


def test_a_conflicting_write_during_the_copy_leaves_no_staged_media(published, monkeypatch):
    client, uploads, _, vid = published
    write_file = pieces._write_library_file
    before = files(uploads)
    replacement = uploads / 'replacement.png'

    def change_source(*args, **kwargs):
        if not replacement.exists():
            replacement.write_bytes(b'replacement')
            assert desk._store_lock.acquire(timeout=2), 'store lock held during the media copy'
            try:
                store = desk._read_store()
                store['pieces']['original']['assets'][0]['path'] = 'replacement.png'
                desk._write_store(store)
            finally:
                desk._store_lock.release()
        return write_file(*args, **kwargs)

    monkeypatch.setattr(pieces, '_write_library_file', change_source)
    reply = resubmit(client, vid)
    assert reply.status_code == 409, reply.get_json()
    assert set(desk._read_store()['pieces']) == {'original'}
    assert files(uploads) == sorted([*before, replacement])
    assert not list(uploads.rglob('.resubmit-*'))


@pytest.mark.parametrize('data, status', [
    ({'version_id': 'nope'}, 404),
    ({'planned_at': NOON}, 400),            # a time only goes with version_id
])
def test_refusals_never_write(published, data, status):
    client, uploads, tmp, _ = published
    before = (tmp / 'desk.json').read_bytes(), files(uploads)
    assert duplicate(client, data).status_code == status
    assert ((tmp / 'desk.json').read_bytes(), files(uploads)) == before


def discard(client, piece_id):
    return client.delete(f'/api/desk/pieces/{piece_id}/duplicate')


def test_undo_deletes_owned_media_and_keeps_shared_files(published):
    client, uploads, _, vid = published
    original_files = files(uploads)
    post = resubmit(client, vid).get_json()
    shared, owned = [pieces._resolve_under_uploads(a['path']) for a in raw(post['id'])['assets']]
    pieces.add_asset(post['id'], path='image.png')
    (uploads / 'added-later.png').write_bytes(b'library material')
    pieces.add_asset(post['id'], path='added-later.png')
    pieces.create_piece('source', 'post', 'Reuses copied media', piece_id='reuse')
    pieces.add_asset('reuse', path=pieces._rel_of(shared))

    assert discard(client, post['id']).status_code == 200
    assert not owned.exists()
    assert files(uploads) == sorted([*original_files, shared, uploads / 'added-later.png'])


def test_undo_keeps_media_if_saving_the_deletion_fails(published, monkeypatch):
    client, uploads, _, vid = published
    post = resubmit(client, vid).get_json()
    before = files(uploads)

    def boom(store):
        raise pieces.PieceError('disk full', 500)

    monkeypatch.setattr(desk, '_write_store', boom)
    assert discard(client, post['id']).status_code == 500
    assert raw(post['id'])['copied_from']
    assert files(uploads) == before


def test_undo_of_legacy_copy_keeps_media_without_ownership(published):
    client, uploads, _, vid = published
    post = resubmit(client, vid).get_json()
    before = files(uploads)
    with desk._store_lock:
        store = desk._read_store()
        del store['pieces'][post['id']]['resubmit_media_paths']
        desk._write_store(store)

    assert discard(client, post['id']).status_code == 200
    assert post['id'] not in desk._read_store()['pieces']
    assert files(uploads) == before


@pytest.mark.parametrize('state', ['drafting', 'needs_review'])
def test_undo_removes_a_copy_nothing_is_approved_on(published, state):
    client, _, _, vid = published
    post = resubmit(client, vid).get_json()
    with desk._store_lock:
        store = desk._read_store()
        store['pieces'][post['id']]['versions'][0]['state'] = state
        desk._write_store(store)
    assert discard(client, post['id']).status_code == 200
    assert post['id'] not in desk._read_store()['pieces'] and 'original' in desk._read_store()['pieces']


@pytest.mark.parametrize('state', ['approved', 'scheduled', 'sending', PUBLISHED])
def test_undo_is_refused_once_the_copy_has_moved_on(published, state):
    client, _, _, vid = published
    post = resubmit(client, vid).get_json()
    with desk._store_lock:
        store = desk._read_store()
        store['pieces'][post['id']]['versions'][0]['state'] = state
        desk._write_store(store)
    assert discard(client, post['id']).status_code == 409
    assert post['id'] in desk._read_store()['pieces']


def test_the_undo_route_deletes_calendar_copies_only(published):
    client, _, _, _ = published
    assert discard(client, 'original').status_code == 409
    plain = duplicate(client).get_json()
    assert discard(client, plain['id']).status_code == 409
    assert discard(client, 'unknown').status_code == 404
