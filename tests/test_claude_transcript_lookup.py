"""Claude transcript lookup on the hot Floor and agent status paths."""

import os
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


def test_unreported_directory_change_is_found_at_refresh_deadline(lookup, listings, monkeypatch):
    rt, home, project = lookup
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
    assert rt.transcript_path(str(project), "chat") == worktree
    listings.clear()

    # A higher-priority file can appear even while the old answer still exists.
    project_path = _write(home, last)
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
    ready = Barrier(8)

    def read():
        ready.wait(timeout=5)
        return rt.transcript_path(str(project), "chat")

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(read) for _ in range(8)]
        assert [f.result(timeout=5) for f in futures] == [path] * 8
    assert len(listings) == 1
