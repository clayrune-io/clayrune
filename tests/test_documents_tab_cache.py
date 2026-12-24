"""The Documents tab's speed: a scan cache no other project can evict, one
scan at a time, and the keep-warm thread. Ron, 2026-12-24: the tab took over a
minute to open from the phone.
"""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import doc_write_cache_store as store  # noqa: E402
from mc import documents_tab as dt  # noqa: E402
from test_documents_tab import (_seed_written_doc, _transcript_dir_for,  # noqa: E402,F401
                                _write_transcript, env)


@pytest.fixture(autouse=True)
def _private_opened_list(tmp_path, monkeypatch):
    monkeypatch.setattr(dt, 'opened_path', lambda: tmp_path / 'opened.json')
    monkeypatch.setattr(dt, '_logged', set())


def _listing(env, view=''):
    res = env.client.get('/api/project/p1/documents' + (f'?view={view}' if view else ''))
    assert res.status_code == 200
    return res.get_json()


def _rels(rows):
    return sorted(r['location'].replace('\\', '/') for r in rows)


# ── A: the scan cache ────────────────────────────────────────────────────────

def _project(env, tmp_path, name, count):
    """A second (or third) project with `count` transcripts, one doc each."""
    root = tmp_path / name
    (root / 'docs').mkdir(parents=True)
    d = env.claude_home / env.art.ClaudeRuntime._encode_project_path(str(root))
    d.mkdir(parents=True)
    for i in range(count):
        target = root / 'docs' / f'{i}.md'
        target.write_text('# x', encoding='utf-8')
        _write_transcript(d / f'{name}{i}.jsonl', [
            ('2026-09-01T00:00:00Z', [{'type': 'tool_use', 'name': 'Write', 'id': 't',
                                       'input': {'file_path': str(target)}}])])
    return root, d


def _no_parsing(env, monkeypatch):
    def _boom(*a, **k):
        raise AssertionError('parse_event called on an unchanged transcript')
    monkeypatch.setattr(env.art.get_runtime('claude'), 'parse_event', _boom)


def test_opening_one_project_never_makes_another_cold(env, tmp_path, monkeypatch):
    monkeypatch.setattr(env.art, '_DOC_WRITE_CACHE_MAX', 4)
    rt = env.art.get_runtime('claude')
    a, _ = _project(env, tmp_path, 'proj_a', 5)
    b, _ = _project(env, tmp_path, 'proj_b', 5)
    assert len(rt.list_written_markdown(str(a))) == 5
    assert len(rt.list_written_markdown(str(b))) == 5
    assert len(env.art._DOC_WRITE_CACHE) == 10
    _no_parsing(env, monkeypatch)
    assert len(rt.list_written_markdown(str(a))) == 5
    assert len(rt.list_written_markdown(str(b))) == 5


def test_entries_for_deleted_transcripts_are_dropped(env, tmp_path):
    rt = env.art.get_runtime('claude')
    a, a_dir = _project(env, tmp_path, 'proj_a', 3)
    rt.list_written_markdown(str(a))
    (a_dir / 'proj_a0.jsonl').unlink()
    rt.list_written_markdown(str(a))
    assert len(env.art._DOC_WRITE_CACHE) == 2


def test_other_projects_dead_entries_go_only_over_the_bound(env, tmp_path, monkeypatch):
    rt = env.art.get_runtime('claude')
    a, a_dir = _project(env, tmp_path, 'proj_a', 3)
    b, _ = _project(env, tmp_path, 'proj_b', 3)
    rt.list_written_markdown(str(a))
    (a_dir / 'proj_a0.jsonl').unlink()
    rt.list_written_markdown(str(b))
    assert len(env.art._DOC_WRITE_CACHE) == 6
    monkeypatch.setattr(env.art, '_DOC_WRITE_CACHE_MAX', 4)
    rt.list_written_markdown(str(b))
    assert len(env.art._DOC_WRITE_CACHE) == 5   # the dead one, no live one


def test_a_second_scan_waits_for_the_saved_cache_to_load(tmp_path, monkeypatch):
    store.reset_for_tests(tmp_path / 'c.json')
    store.write_entries({'k': (1.0, 1, [])}, tmp_path / 'c.json')
    reading, release = threading.Event(), threading.Event()
    real = store.read_entries

    def slow(*a, **k):
        reading.set()
        assert release.wait(5)
        return real(*a, **k)
    monkeypatch.setattr(store, 'read_entries', slow)
    cache = {}
    first = threading.Thread(target=store.load_into, args=(cache,))
    first.start()
    assert reading.wait(5)
    seen = []
    second = threading.Thread(target=lambda: (store.load_into(cache), seen.append(len(cache))))
    second.start()
    time.sleep(0.1)
    assert seen == [], 'the second caller went on with an empty cache'
    release.set()
    first.join(5)
    second.join(5)
    assert seen == [1]


# ── A: one scan at a time ────────────────────────────────────────────────────

def test_two_simultaneous_requests_scan_once(env, monkeypatch):
    for i in range(3):
        _seed_written_doc(env, session_id=f'csid{i}', rel=f'docs/S{i}.md')
    rt = env.art.get_runtime('claude')
    real = rt.parse_event
    calls, inside, release = [], threading.Event(), threading.Event()

    def slow(raw, *a, **k):
        calls.append(raw)
        inside.set()
        assert release.wait(5)
        return real(raw, *a, **k)
    monkeypatch.setattr(rt, 'parse_event', slow)

    results = []

    def request():
        res = env.art.ClaudeRuntime.list_written_markdown(rt, str(env.project_path))
        results.append(sorted(h['path'] for h in res))

    first = threading.Thread(target=request)
    first.start()
    assert inside.wait(5)
    second = threading.Thread(target=request)
    second.start()
    time.sleep(0.2)
    assert results == []
    release.set()
    first.join(10)
    second.join(10)
    assert len(results) == 2 and results[0] == results[1] and len(results[0]) == 3
    assert len(calls) == 3, f'each transcript is parsed once, got {len(calls)} parses'


def test_a_failed_scan_reaches_the_waiter_and_the_next_call_runs_again():
    inside, release, errors = threading.Event(), threading.Event(), []

    def boom(_pace):
        inside.set()
        assert release.wait(5)
        raise OSError('disk gone')

    def call():
        try:
            dt.single_flight('k', boom)
        except OSError as e:
            errors.append(str(e))
    threads = [threading.Thread(target=call)]
    threads[0].start()
    assert inside.wait(5)
    threads.append(threading.Thread(target=call))
    threads[1].start()
    time.sleep(0.1)
    release.set()
    for t in threads:
        t.join(5)
    assert errors == ['disk gone', 'disk gone']
    assert dt.single_flight('k', lambda _pace: 7) == 7


def test_a_waiting_request_ends_the_background_scans_resting(monkeypatch):
    monkeypatch.setattr(dt, '_PACE_MAX_SECONDS', 30.0)
    resting, out = threading.Event(), []

    def slow(pace):
        resting.set()
        pace(30.0)
        return 'done'
    bg = threading.Thread(target=lambda: out.append(dt.single_flight('k', slow, background=True)))
    bg.start()
    assert resting.wait(5)
    t0 = time.monotonic()
    assert dt.single_flight('k', slow) == 'done'
    bg.join(5)
    assert time.monotonic() - t0 < 5 and out == ['done']


# ── A: keeping it warm ───────────────────────────────────────────────────────

def test_opening_the_tab_is_remembered(env):
    _listing(env)
    _listing(env)
    assert dt.opened_projects() == ['p1']
    dt.record_opened('_incognito')
    assert dt.opened_projects() == ['p1']


def test_only_opened_projects_are_refreshed_and_a_failure_does_not_stop_the_rest(monkeypatch):
    monkeypatch.setattr(dt, 'WARM_GAP_SECONDS', 0)
    for pid in ('a', 'b', 'gone'):
        dt.record_opened(pid)
    projects = {pid: {'id': pid, 'project_path': f'/x/{pid}'} for pid in ('a', 'b', 'c')}
    done = []

    def refresh(p):
        if p['id'] == 'a':
            raise RuntimeError('boom')
        done.append(p['id'])
    dt.warm_once(refresh, projects.get)
    assert done == ['b']


def test_seeding_reads_a_cache_saved_in_an_older_format(env, tmp_path):
    """The first boot after the format changed must still warm the projects
    whose Documents were opened before, or their next open is the slow one."""
    key = str(_transcript_dir_for(env) / 'old.jsonl')
    old = tmp_path / 'old_format.json'
    old.write_text(json.dumps({'version': 2, 'entries': {key: [1.0, 1, []]}}), encoding='utf-8')
    store.reset_for_tests(old)
    dt.seed_opened_from_cache([{'id': 'p1', 'project_path': str(env.project_path)}])
    assert dt.opened_projects() == ['p1']


def test_the_thread_refreshes_after_boot_and_stops(monkeypatch):
    monkeypatch.setattr(dt, 'WARM_DELAY_SECONDS', 0.01)
    monkeypatch.setattr(dt, 'WARM_INTERVAL_SECONDS', 0.01)
    monkeypatch.setattr(dt, 'WARM_GAP_SECONDS', 0)
    monkeypatch.setattr(dt, 'seed_opened_from_cache', lambda projects: None)
    dt.record_opened('a')
    twice, runs = threading.Event(), []

    def refresh(p):
        runs.append(p['id'])
        if len(runs) >= 2:
            twice.set()
    stop = dt.start(refresh=refresh, load_project=lambda pid: {'id': pid, 'project_path': '/x'},
                    load_projects=list)
    try:
        assert twice.wait(5)
    finally:
        stop.set()


def test_a_background_refresh_leaves_the_next_open_warm(env, monkeypatch):
    _seed_written_doc(env)
    env.ar.warm_documents({'id': 'p1', 'project_path': str(env.project_path)})
    _no_parsing(env, monkeypatch)
    assert _rels(_listing(env, view='all')) == ['docs/SPEC.md']


def test_projects_already_in_the_saved_cache_count_as_opened_once(env, tmp_path):
    store.reset_for_tests(tmp_path / 'seed.json')
    env.art.get_runtime('claude').list_written_markdown(str(env.project_path))
    _seed_written_doc(env)
    env.art.get_runtime('claude').list_written_markdown(str(env.project_path))
    other, _ = _project(env, tmp_path, 'never_opened', 1)
    projects = [{'id': 'p1', 'project_path': str(env.project_path)},
                {'id': 'p2', 'project_path': str(other)}]
    dt.seed_opened_from_cache(projects)
    assert dt.opened_projects() == ['p1']
    env.art.get_runtime('claude').list_written_markdown(str(other))
    dt.seed_opened_from_cache(projects)              # once only
    assert json.loads((tmp_path / 'opened.json').read_text())['projects'] == ['p1']
