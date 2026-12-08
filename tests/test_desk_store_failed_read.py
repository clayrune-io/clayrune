"""A Desk writer never saves after a failed read.

`desk._read_store` answers a passing I/O error with an empty store so readers keep
working. Nothing remembered that, so a writer in the same transaction replaced the
whole `desk.json` with an almost empty one. On Python 3.14 a failing `stat` did the
same through `Path.exists()` answering False. The failures here are simulated by
making `read_text` / `stat` raise for the store path only.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
from flask import Flask

from mc import desk
from mc import desk_store_guard as guard
from mc.blueprints import desk_routes, desk_store_unreadable_routes


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(desk, 'STORE_PATH', tmp_path / 'desk.json')
    monkeypatch.setattr(desk, 'SIGNALS_PATH', tmp_path / 'desk_signals.jsonl')
    guard._unmoved.clear()
    guard._last_read.failed = False
    yield desk
    guard._unmoved.clear()
    guard._last_read.failed = False


def _seeded(store):
    store.create_campaign('kept', 'thesis')
    store.upsert_presence('alpha', {'audience': 'builders'})
    return store.STORE_PATH.read_bytes()


@contextmanager
def _failing(method, error, times: int | None = 1):
    """Make `Path.<method>` raise for the store only, `times` times (None = always)."""
    real = getattr(Path, method)
    left = [times]

    def raising(self, *args, **kwargs):
        if self == desk.STORE_PATH and (left[0] is None or left[0] > 0):
            if left[0] is not None:
                left[0] -= 1
            raise error
        return real(self, *args, **kwargs)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, method, raising)
        yield


def _locked():
    return PermissionError(32, 'The process cannot access the file')


@pytest.mark.parametrize('method, error', [
    ('read_text', _locked()),
    ('read_text', OSError(5, 'I/O error')),
    ('read_text', FileNotFoundError(2, 'vanished mid-read')),
    ('stat', _locked()),
])
def test_a_writer_whose_read_failed_refuses_and_leaves_the_bytes(store, method, error):
    before = _seeded(store)
    with _failing(method, error), pytest.raises(store.StoreUnreadable) as e:
        store.upsert_presence('beta', {'audience': 'x'})
    assert store.STORE_PATH.read_bytes() == before
    assert e.value.file_name == 'desk.json'
    assert str(store.STORE_PATH.parent) not in str(e.value)


def test_the_next_good_read_clears_it(store):
    _seeded(store)
    with _failing('read_text', _locked()):
        with pytest.raises(store.StoreUnreadable):
            store.upsert_presence('beta', {'audience': 'x'})
        assert store.upsert_presence('beta', {'audience': 'x'})['audience'] == 'x'
    assert store.get_presence('alpha')['audience'] == 'builders'
    assert [c['title'] for c in store.list_campaigns()] == ['kept']


def test_the_failed_result_stays_unwritable_after_a_later_good_read(store):
    before = _seeded(store)
    with _failing('read_text', _locked()), store._store_lock:
        bad = store._read_store()
        store._read_store()                       # succeeds, e.g. a helper re-reading
        with pytest.raises(store.StoreUnreadable):
            store._write_store(bad)
    assert store.STORE_PATH.read_bytes() == before


def test_a_failed_read_blocks_the_write_of_an_earlier_good_one(store):
    before = _seeded(store)
    with store._store_lock:
        good = store._read_store()
        with _failing('read_text', _locked()):
            store._read_store()
        with pytest.raises(store.StoreUnreadable):
            store._write_store(good)
    assert store.STORE_PATH.read_bytes() == before


def test_another_threads_good_read_does_not_lift_the_refusal(store):
    before = _seeded(store)
    with _failing('read_text', _locked()), store._store_lock:
        bad = store._read_store()
        other = threading.Thread(target=store._read_store)
        other.start()
        other.join()
        with pytest.raises(store.StoreUnreadable):
            store._write_store(bad)
    assert store.STORE_PATH.read_bytes() == before


def test_a_pure_reader_still_gets_the_degraded_result(store):
    before = _seeded(store)
    with _failing('read_text', _locked(), times=None):
        assert store.list_campaigns() == []
        assert store.get_presence('alpha') is None
    assert store.STORE_PATH.read_bytes() == before


@pytest.mark.parametrize('reader', ['voice_names', 'list_platform_rules', 'platform_rule_names'])
@pytest.mark.parametrize('method', ['read_text', 'stat'])
def test_a_reader_that_saves_its_seed_neither_errors_nor_saves(store, reader, method):
    before = _seeded(store)
    with _failing(method, _locked(), times=None):
        assert getattr(store, reader)()           # the starters, from memory
    assert store.STORE_PATH.read_bytes() == before


def test_a_fresh_install_with_no_file_still_creates_the_store(store):
    assert not store.STORE_PATH.exists()
    assert store.upsert_presence('alpha', {'audience': 'x'})['audience'] == 'x'
    assert store.STORE_PATH.exists()


@pytest.mark.parametrize('method', ['read_text', 'stat'])
def test_strict_reads_raise_on_io_errors_and_stat_errors(store, method):
    _seeded(store)
    with _failing(method, _locked()), pytest.raises(store.StoreUnreadable):
        store._read_store(strict=True)
    assert store._read_store(strict=True)['presences']['alpha']


def test_start_empty_store_does_not_treat_a_stat_error_as_no_store(store):
    before = _seeded(store)
    with _failing('stat', _locked()), pytest.raises(PermissionError):
        store.start_empty_store()
    assert store.STORE_PATH.read_bytes() == before


def test_a_route_answers_the_refusal_through_the_existing_503(store, monkeypatch, tmp_path):
    monkeypatch.setattr(desk_routes, 'is_unattended_caller', lambda: False)
    app = Flask(__name__)
    app.config['PROPAGATE_EXCEPTIONS'] = False
    desk_routes.wire(load_projects_fn=lambda: [], load_project_fn=lambda pid: None,
                     store_path=tmp_path / 'desk.json',
                     signals_path=tmp_path / 'desk_signals.jsonl', uploads_root=tmp_path)
    app.register_blueprint(desk_routes.bp)
    app.register_blueprint(desk_store_unreadable_routes.bp)
    before = _seeded(store)
    with _failing('read_text', _locked(), times=None):
        r = app.test_client().post('/api/desk/campaigns', json={'title': 'x', 'thesis': 'y'})
    assert r.status_code == 503, r.get_data(as_text=True)
    assert r.get_json()['error'] == 'desk_store_unreadable' and r.get_json()['path'] == 'desk.json'
    assert store.STORE_PATH.read_bytes() == before
