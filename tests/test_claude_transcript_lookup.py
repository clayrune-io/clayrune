"""Claude transcript lookup on the hot Floor and agent status paths."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from mc import agent_runtime as runtime
from mc import claude_transcript_lookup as transcript_lookup


@pytest.fixture
def lookup(tmp_path, monkeypatch):
    home = tmp_path / "home" / ".claude" / "projects"
    home.mkdir(parents=True)
    project = tmp_path / "cafe\u0301._project"
    project.mkdir()
    neutral = tmp_path / "neutral"
    monkeypatch.setattr(runtime, "_CLAUDE_HOME", home)
    monkeypatch.setattr(runtime._transform_sandbox, "neutral_cwd", lambda: str(neutral))
    return runtime.ClaudeRuntime(), home, project


def _write(home, directory, session_id="chat"):
    path = home / directory / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path


def _age(home, seconds=60):
    """Date the last folder change in the past, so a listing can be reused."""
    then = time.time_ns() - seconds * 1_000_000_000
    os.utime(home, ns=(then, then))


@pytest.fixture
def listings(lookup, monkeypatch):
    _, home, _ = lookup
    original = os.scandir
    calls = []

    def counted(path):
        if isinstance(path, (str, os.PathLike)) and Path(path) == home:
            calls.append(path)
        return original(path)

    monkeypatch.setattr(os, "scandir", counted)
    return calls


@pytest.mark.parametrize("exists", [True, False], ids=["found", "missing"])
def test_repeat_lookup_does_not_list_projects(lookup, listings, exists):
    rt, home, project = lookup
    encoding = rt._encoded_dir_candidates(str(project))[0]
    folder = f"{encoding}--clayrune-agents-helper"
    (home / folder).mkdir()
    expected = _write(home, folder) if exists else None
    _age(home)

    assert rt.transcript_path(str(project), "chat") == expected
    assert listings, "first lookup must exercise folder discovery"
    listings.clear()
    assert rt.transcript_path(str(project), "chat") == expected
    assert listings == []

    if not exists:
        # The folder already exists, so creating the file does not change the
        # projects root. The very next lookup must see it without a listing.
        expected = _write(home, folder)
        assert rt.transcript_path(str(project), "chat") == expected
        assert listings == []


def test_new_worktree_folder_is_visible_on_next_lookup(lookup):
    rt, home, project = lookup
    assert rt.transcript_path(str(project), "chat") is None
    expected = _write(home, f"{rt._encoded_dir_candidates(str(project))[0]}--clayrune-agents-new")
    assert rt.transcript_path(str(project), "chat") == expected


def test_folder_added_in_the_same_clock_tick_as_the_scan_is_found(lookup, monkeypatch):
    rt, home, project = lookup
    before = home.stat()
    monkeypatch.setattr(transcript_lookup, "time_ns", lambda: before.st_mtime_ns + 1_000_000)
    assert rt.transcript_path(str(project), "chat") is None
    expected = _write(home, f"{rt._encoded_dir_candidates(str(project))[0]}--clayrune-agents-new")
    os.utime(home, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert rt.transcript_path(str(project), "chat") == expected


def test_unreported_directory_change_is_found_at_refresh_deadline(lookup, listings, monkeypatch):
    rt, home, project = lookup
    _age(home)
    root_stat = home.stat()
    original_stat = Path.stat
    now = 0.0

    def fixed_root_stat(self, *args, **kwargs):
        return root_stat if self == home else original_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fixed_root_stat)
    monkeypatch.setattr(transcript_lookup, "monotonic", lambda: now)
    assert rt.transcript_path(str(project), "chat") is None
    listings.clear()
    folder = f"{rt._encoded_dir_candidates(str(project))[0]}--clayrune-agents-new"
    expected = _write(home, folder)

    now = 29.999
    assert rt.transcript_path(str(project), "chat") is None
    assert listings == []
    now = 30.0
    assert rt.transcript_path(str(project), "chat") == expected
    assert len(listings) == 1


@pytest.mark.parametrize("worktree", [False, True], ids=["project", "worktree"])
def test_all_encoding_variants_and_precedence(lookup, worktree):
    rt, home, project = lookup
    encodings = rt._encoded_dir_candidates(str(project))
    assert len(encodings) == 6  # CLI, composed Unicode, and four legacy variants
    paths = [_write(home, f"{name}--clayrune-agents-helper" if worktree else name)
             for name in encodings]
    for path in paths:
        assert rt.transcript_path(str(project), "chat") == path
        path.unlink()
    assert rt.transcript_path(str(project), "chat") is None


def test_project_worktree_and_transform_precedence(lookup, listings):
    rt, home, project = lookup
    first, *_, last = rt._encoded_dir_candidates(str(project))
    transform = _write(home, rt._transform_dirs()[0].name)
    worktree = _write(home, f"{first}--clayrune-agents-removed")
    assert not (project / ".clayrune" / "agents" / "removed").exists()
    _age(home)
    assert rt.transcript_path(str(project), "chat") == worktree
    listings.clear()

    # A higher-priority file can appear even while the old answer still exists.
    project_path = _write(home, last)
    _age(home, 30)
    assert rt.transcript_path(str(project), "chat") == project_path
    project_path.unlink()
    assert rt.transcript_path(str(project), "chat") == worktree
    worktree.unlink()
    assert rt.transcript_path(str(project), "chat") == transform
    # Only the creation of the new project directory can refresh the index.
    assert len(listings) == 1
    transform.unlink()
    assert rt.transcript_path(str(project), "chat") is None


def test_oversized_index_does_not_drop_worktrees(lookup, monkeypatch):
    rt, home, project = lookup
    monkeypatch.setattr(transcript_lookup, "_MAX_INDEX_ENTRIES", 1)
    encoding = rt._encoded_dir_candidates(str(project))[0]
    (home / f"{encoding}--clayrune-agents-empty").mkdir()
    path = _write(home, f"{encoding}--clayrune-agents-helper")
    assert rt.transcript_path(str(project), "chat") == path


def test_worktrees_within_one_encoding_keep_listing_order(lookup):
    rt, home, project = lookup
    encoding = rt._encoded_dir_candidates(str(project))[0]
    prefix = f"{encoding}--clayrune-agents-"
    _write(home, prefix + "z")
    _write(home, prefix + "a")
    expected = [folder / "chat.jsonl" for folder in home.glob(prefix + "*")]
    for path in expected:
        assert rt.transcript_path(str(project), "chat") == path
        path.unlink()


def test_same_session_id_is_scoped_to_project_and_home(lookup, listings, monkeypatch):
    rt, home, project = lookup
    other = project.with_name("other")
    suffix = "--clayrune-agents-helper"
    first = _write(home, rt._encoded_dir_candidates(str(project))[0] + suffix)
    _age(home)
    assert rt.transcript_path(str(project), "chat") == first
    listings.clear()
    assert rt.transcript_path(str(other), "chat") is None
    assert listings == []
    second = _write(home, rt._encoded_dir_candidates(str(other))[0] + suffix)
    assert rt.transcript_path(str(other), "chat") == second
    assert rt.transcript_path(str(project), "chat") == first

    monkeypatch.setattr(runtime, "_CLAUDE_HOME", home.with_name("new-home"))
    assert rt.transcript_path(str(project), "chat") is None


def test_concurrent_lookups_share_the_same_listing(lookup, listings):
    rt, home, project = lookup
    encoding = rt._encoded_dir_candidates(str(project))[0]
    path = _write(home, f"{encoding}--clayrune-agents-helper")
    _age(home)
    ready = Barrier(8)

    def read():
        ready.wait(timeout=5)
        return rt.transcript_path(str(project), "chat")

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(read) for _ in range(8)]
        assert [f.result(timeout=5) for f in futures] == [path] * 8
    assert len(listings) == 1


@pytest.mark.parametrize("exists", [True, False], ids=["found", "missing"])
def test_repeat_poll_disk_checks_do_not_grow_with_worktrees(lookup, monkeypatch, exists):
    rt, home, project = lookup
    prefix = f"{rt._encoded_dir_candidates(str(project))[0]}--clayrune-agents-"
    original_stat = Path.stat
    original_exists = Path.exists
    checks = []

    def count(method):
        def checked(path, *args, **kwargs):
            if path == home or home in path.parents:
                checks.append(path)
            return method(path, *args, **kwargs)
        return checked

    monkeypatch.setattr(Path, "stat", count(original_stat))
    monkeypatch.setattr(Path, "exists", count(original_exists))
    monkeypatch.setattr(transcript_lookup, "monotonic", lambda: 0.0)
    monkeypatch.setattr(transcript_lookup, "_queue_miss", lambda *_: None)

    def repeat_cost(size):
        for i in range(size):
            (home / f"{prefix}{i:04}").mkdir(exist_ok=True)
        if exists:
            last = list(home.glob(prefix + "*"))[-1]
            _write(home, last.name, f"chat-{size}")
        _age(home, size)
        rt.list_running_subagents(str(project), f"chat-{size}")
        checks.clear()
        assert rt.list_running_subagents(str(project), f"chat-{size}") == []
        return len(checks)

    small, large = repeat_cost(10), repeat_cost(1500)
    assert large <= small and large <= 20, (small, large)


def test_poll_miss_expires_and_does_not_leak_into_open(lookup, monkeypatch):
    rt, home, project = lookup
    prefix = f"{rt._encoded_dir_candidates(str(project))[0]}--clayrune-agents-"
    (home / (prefix + "existing")).mkdir()
    _age(home)
    now = 0.0
    monkeypatch.setattr(transcript_lookup, "monotonic", lambda: now)
    monkeypatch.setattr(transcript_lookup, "_queue_miss", lambda *_: None)

    assert rt.transcript_path(str(project), "chat", polling=True) is None
    path = _write(home, prefix + "existing")
    now = 4.999
    assert rt.transcript_path(str(project), "chat", polling=True) is None
    assert rt.transcript_path(str(project), "chat") == path
    now = 5.0
    assert rt.transcript_path(str(project), "chat", polling=True) == path


def test_new_folder_invalidates_a_poll_miss_immediately(lookup, monkeypatch):
    rt, home, project = lookup
    monkeypatch.setattr(transcript_lookup, "monotonic", lambda: 0.0)
    monkeypatch.setattr(transcript_lookup, "_queue_miss", lambda *_: None)
    assert rt.transcript_path(str(project), "chat", polling=True) is None
    path = _write(home, f"{rt._encoded_dir_candidates(str(project))[0]}--clayrune-agents-new")
    assert rt.transcript_path(str(project), "chat", polling=True) == path


def test_poll_hit_rechecks_direct_files_deletion_and_earlier_worktrees(lookup, monkeypatch):
    rt, home, project = lookup
    first, *_, last = rt._encoded_dir_candidates(str(project))
    earlier = first + "--clayrune-agents-earlier"
    (home / earlier).mkdir()
    late_path = _write(home, last + "--clayrune-agents-later")
    # Keep the direct directory present so adding a file does not reset the index.
    (home / first).mkdir()
    _age(home)
    now = 0.0
    monkeypatch.setattr(transcript_lookup, "monotonic", lambda: now)
    assert rt.transcript_path(str(project), "chat", polling=True) == late_path

    early_path = _write(home, earlier)
    direct = _write(home, first)
    assert rt.transcript_path(str(project), "chat", polling=True) == direct
    direct.unlink()
    now = 29.999
    assert rt.transcript_path(str(project), "chat", polling=True) == late_path
    now = 30.0
    assert rt.transcript_path(str(project), "chat", polling=True) == early_path
    early_path.unlink()
    assert rt.transcript_path(str(project), "chat", polling=True) == late_path


def test_miss_refresh_keeps_five_second_polls_off_the_scan_path(lookup, monkeypatch):
    rt, home, project = lookup
    directory = f"{rt._encoded_dir_candidates(str(project))[0]}--clayrune-agents-helper"
    (home / directory).mkdir()
    _age(home)
    now = 0.0
    jobs = []
    searches = []
    search = transcript_lookup._find_worktree

    class DeferredThread:
        def __init__(self, *, target, **kwargs):
            self.target = target

        def start(self):
            jobs.append(self.target)

    def counted(*args):
        searches.append(now)
        return search(*args)

    monkeypatch.setattr(transcript_lookup, "monotonic", lambda: now)
    monkeypatch.setattr(transcript_lookup, "Thread", DeferredThread)
    monkeypatch.setattr(transcript_lookup, "_find_worktree", counted)

    assert rt.transcript_path(str(project), "chat", polling=True) is None
    assert rt.transcript_path(str(project), "chat", polling=True) is None
    assert len(jobs) == 1
    now = 4.0
    jobs.pop()()
    now = 5.0
    assert rt.transcript_path(str(project), "chat", polling=True) is None
    assert searches == [0.0, 4.0]
    expected = _write(home, directory)
    now = 8.0
    jobs.pop()()
    now = 10.0
    assert rt.transcript_path(str(project), "chat", polling=True) == expected
    assert searches == [0.0, 4.0, 8.0]


def test_poll_results_are_bounded_and_scoped(lookup, monkeypatch):
    rt, home, project = lookup
    other = project.with_name("other")
    suffix = "--clayrune-agents-helper"
    first = _write(home, rt._encoded_dir_candidates(str(project))[0] + suffix)
    second = _write(home, rt._encoded_dir_candidates(str(other))[0] + suffix)
    monkeypatch.setattr(transcript_lookup, "_MAX_POLL_RESULTS", 1)
    monkeypatch.setattr(transcript_lookup, "_queue_miss", lambda *_: None)

    assert rt.transcript_path(str(project), "chat", polling=True) == first
    assert rt.transcript_path(str(other), "chat", polling=True) == second
    assert len(transcript_lookup._poll_results) == 1
    assert rt.transcript_path(str(project), "chat", polling=True) == first
    assert len(transcript_lookup._poll_results) == 1

    alternate = home.with_name("other-vendor-home")
    alternate.mkdir()
    monkeypatch.setattr(runtime, "_CLAUDE_HOME", alternate)
    assert rt.transcript_path(str(project), "chat", polling=True) is None
