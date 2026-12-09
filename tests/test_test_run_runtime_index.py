"""The Floor and job polls read selected runs after the startup scan."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from mc import test_run_flows as flows, test_run_store as runs
from mc.test_run_runtime_index import RuntimeRunIndexes


def test_warm_reads_include_old_active_runs_and_only_their_flow_history(tmp_path, monkeypatch):
    store = runs.TestRunStore(tmp_path)
    first = store.create('p', observed_at=0, runner='launcher', job_id='suite')
    child = store.create('p', observed_at=1, parent_run_id=first['run_id'])
    store.finish('p', child['run_id'], state='passed', exit_code=0, observed_at=2)
    store.finish('p', first['run_id'], state='passed', exit_code=0, observed_at=2)
    active = store.create('p', observed_at=3, runner='launcher', job_id='suite')
    for t in range(4, 110):
        historical = store.create('p', observed_at=t, runner='launcher', job_id=f'old-{t}')
        store.finish('p', historical['run_id'], state='passed', exit_code=0, observed_at=t)

    # Start from the records laid out by an earlier server process.
    monkeypatch.setattr(runs, '_RUNTIME', RuntimeRunIndexes())
    store = runs.TestRunStore(tmp_path)
    assert store.runtime_active_snapshots('p') == [active]
    folder = store._path('p', active['run_id']).parent
    walked = Path.iterdir
    globbed = Path.glob
    statted = store._fingerprint
    selected = {first['run_id'], child['run_id'], active['run_id']}

    def iterdir(path):
        assert path != folder
        return walked(path)

    def glob(path, pattern):
        assert path != folder
        return globbed(path, pattern)

    def fingerprint(path):
        assert path.stem in selected, 'warm runtime reader inspected unrelated history'
        return statted(path)

    monkeypatch.setattr(Path, 'iterdir', iterdir)
    monkeypatch.setattr(Path, 'glob', glob)
    monkeypatch.setattr(store, '_fingerprint', fingerprint)
    for _ in range(3):
        [flow] = flows.read_floor(store, 'p', store.runtime_active_snapshots('p'))
        assert set(flow['run_ids']) == selected and flow['passed'] == 1
        assert store.runtime_covered_jobs('p', {'old-4', 'suite', 'unknown'}) == {'old-4', 'suite'}


def test_enrollment_finish_and_expiration_update_warm_index(tmp_path):
    store = runs.TestRunStore(tmp_path)
    writer = runs.TestRunStore(tmp_path)
    assert store.runtime_active_snapshots('p') == []
    parent = writer.create('p', observed_at=1, runner='launcher', job_id='suite')
    rid = parent['run_id']
    assert store.runtime_active_snapshots('p') == [parent]
    writer.apply('p', rid, dict(schema=1, run_id=rid, producer_id='fixture', producer_seq=1,
                               observed_at=2, type='collection',
                               payload={'selected_total': 5, 'revision': 1}))
    assert store.runtime_active_snapshots('p')[0]['selected_total'] == 5
    writer.finish('p', rid, state='passed', exit_code=0, observed_at=3)
    assert store.runtime_active_snapshots('p') == []
    assert store.runtime_covered_jobs('p', {'suite'}) == {'suite'}
    assert writer.expire(writer._path('p', rid), 4) is not None
    assert store.runtime_covered_jobs('p', {'suite'}) == set()


def test_create_and_finish_during_bootstrap_are_reflected_in_first_read(tmp_path, monkeypatch):
    store = runs.TestRunStore(tmp_path)
    old = store.create('p', observed_at=1)
    entered, resume = Event(), Event()
    original = store._runtime_snapshot

    def paused(project, path, index, *, bootstrap=False):
        if bootstrap and path.stem == old['run_id']:
            entered.set()
            assert resume.wait(5)
        return original(project, path, index, bootstrap=bootstrap)

    monkeypatch.setattr(runs, '_RUNTIME', RuntimeRunIndexes())
    monkeypatch.setattr(store, '_runtime_snapshot', paused)
    with ThreadPoolExecutor(1) as executor:
        result = executor.submit(store.runtime_active_snapshots, 'p')
        try:
            assert entered.wait(5)
            store.finish('p', old['run_id'], state='passed', exit_code=0, observed_at=2)
            fresh = store.create('p', observed_at=3)
        finally:
            resume.set()
        assert result.result(5) == [fresh]


def test_unreadable_bootstrap_record_retries_in_place(tmp_path, monkeypatch):
    store = runs.TestRunStore(tmp_path)
    parent = store.create('p', observed_at=1, runner='launcher', job_id='suite')
    path = store._path('p', parent['run_id'])
    original = path.read_bytes()
    path.write_text('broken', encoding='utf-8')

    with pytest.raises(runs.StoreError):
        store.runtime_active_snapshots('p')
    with pytest.raises(runs.StoreError):
        store.runtime_covered_jobs('p', {'suite'})

    monkeypatch.setattr(Path, 'iterdir', lambda _: pytest.fail('bootstrap was repeated'))
    path.write_bytes(original)
    assert store.runtime_covered_jobs('p', {'suite'}) == {'suite'}
    assert store.runtime_active_snapshots('p') == [parent]
