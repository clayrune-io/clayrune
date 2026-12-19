"""mc/claude_paths.py (MC-1286): the CLI's folder-naming rule, and keeping sight
of folders Clayrune made under its older one.

Expected names were measured on Claude Code 2.1.352 (Windows).
"""
from __future__ import annotations

import json
import os
import sys
import unicodedata
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mc import agent_runtime as art  # noqa: E402
from mc import backup as bk  # noqa: E402
from mc import claude_paths as cp  # noqa: E402
from mc import memory as mem  # noqa: E402


# ── the rule ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('raw, name', [
    ('a b', 'a-b'),
    ('a_b', 'a-b'),
    ('a.b', 'a-b'),
    ('a (e)&f+g=h,i~j', 'a--e--f-g-h-i-j'),
    (unicodedata.normalize('NFC', 'Café'), 'Caf-'),
    (unicodedata.normalize('NFD', 'Zoé'), 'Zoe-'),
    ('x\U0001F600y', 'x--y'),                        # two UTF-16 units
    ('C:\\Users\\u\\p', 'C--Users-u-p'),
])
def test_cli_name(raw, name):
    assert cp._cli_name(raw) == name


def test_long_name_is_cut_and_hashed():
    assert cp._hash('hello') == '1n1e4y'             # 31-multiplier string hash
    path = '/p/' + 'long_' * 60
    name = cp._cli_name(path)
    assert name == f"{('-p-' + 'long-' * 60)[:200]}-{cp._hash(path)}"
    assert len(cp._cli_name('a' * 200)) == 200


def test_names_are_the_cli_one_first_then_the_old_ones(tmp_path):
    project = tmp_path / 'my app_v1.2'
    names = cp.dir_names(str(project))
    assert names[0] == cp.encode(str(project))
    assert names[0].endswith('-my-app-v1-2')
    assert any(n.endswith('-my app_v1.2') for n in names), 'the old name stays readable'
    assert len(names) == len(set(names))
    assert cp.dir_names('') == [] and cp.encode(None) is None


# ── which memory folder ─────────────────────────────────────────────────────

SPECIAL = ['my app', 'my.app', 'my_app', 'Café app']


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / 'claude' / 'projects'
    h.mkdir(parents=True)
    monkeypatch.setattr(art, '_CLAUDE_HOME', h)
    monkeypatch.setattr(mem, 'CLAUDE_HOME', h)
    monkeypatch.setattr(cp, '_reported', set())
    return h


def _old_name(project: Path) -> str:
    return str(project.resolve()).replace(':', '-').replace('\\', '-').replace('/', '-')


def _vault(home: Path, name: str, text: str = '# m\n', mtime: float = 0) -> Path:
    d = home / name / 'memory'
    d.mkdir(parents=True, exist_ok=True)
    f = d / 'MEMORY.md'
    f.write_text(text, encoding='utf-8')
    if mtime:
        os.utime(f, (mtime, mtime))
    return d


def _readers(home: Path, project: Path) -> set:
    paths = {'claude_projects_dir': home}
    return {
        mem._native_memory_path(str(project)).parent,
        art.ClaudeRuntime().memory_path(str(project)).parent,
        bk._memory_dir_for({'id': 'p', 'project_path': str(project)}, paths),
    }


@pytest.mark.parametrize('leaf', SPECIAL)
def test_old_name_only_is_still_read_and_written(home, tmp_path, leaf):
    project = tmp_path / leaf
    old = _vault(home, _old_name(project))
    assert _readers(home, project) == {old}


@pytest.mark.parametrize('leaf', SPECIAL)
def test_cli_folder_is_found(home, tmp_path, leaf):
    project = tmp_path / leaf
    new = _vault(home, cp.encode(str(project)))
    assert _readers(home, project) == {new}


@pytest.mark.parametrize('leaf', SPECIAL)
def test_nothing_on_disk_means_the_cli_name(home, tmp_path, leaf):
    project = tmp_path / leaf
    assert cp.memory_dir(home, str(project)) == home / cp.encode(str(project)) / 'memory'


def test_two_folders_with_data_newest_index_wins_and_neither_is_touched(
        home, tmp_path, monkeypatch):
    project = tmp_path / 'my app'
    said = []
    monkeypatch.setattr(cp, '_log', lambda msg, **kw: said.append(msg))
    old = _vault(home, _old_name(project), '# old\n', mtime=2_000_000_000)
    new = _vault(home, cp.encode(str(project)), '# new\n', mtime=1_000_000_000)

    assert _readers(home, project) == {old}
    os.utime(new / 'MEMORY.md', (2_100_000_000, 2_100_000_000))
    assert _readers(home, project) == {new}

    assert (old / 'MEMORY.md').read_text(encoding='utf-8') == '# old\n'
    assert (new / 'MEMORY.md').read_text(encoding='utf-8') == '# new\n'
    assert len(said) == 2, 'once per choice, not once per lookup'


def test_old_folder_with_only_topic_notes_keeps_being_used(home, tmp_path):
    project = tmp_path / 'my app'
    old = home / _old_name(project) / 'memory'
    old.mkdir(parents=True)
    (old / 'topic.md').write_text('t', encoding='utf-8')
    assert cp.memory_dir(home, str(project)) == old


def test_an_empty_old_index_does_not_beat_real_data(home, tmp_path):
    project = tmp_path / 'my app'
    new = _vault(home, cp.encode(str(project)), mtime=1_000_000_000)
    _vault(home, _old_name(project), '', mtime=2_000_000_000)
    assert cp.memory_dir(home, str(project)) == new


@pytest.mark.parametrize('leaf', SPECIAL)
def test_transcripts_under_either_name_are_found(home, tmp_path, leaf):
    project = tmp_path / leaf
    for name, sid in ((cp.encode(str(project)), 'new-1'), (_old_name(project), 'old-1')):
        (home / name).mkdir(exist_ok=True)
        (home / name / f'{sid}.jsonl').write_text('{}', encoding='utf-8')
    rt = art.ClaudeRuntime()
    assert rt.transcript_path(str(project), 'new-1') is not None
    assert rt.transcript_path(str(project), 'old-1') is not None


# ── backup ──────────────────────────────────────────────────────────────────

def _machine(tmp_path, tag, monkeypatch):
    root, home = tmp_path / tag / 'repo', tmp_path / tag / 'home'
    (root / 'data' / 'projects').mkdir(parents=True)
    (home / '.claude' / 'projects').mkdir(parents=True)
    monkeypatch.setenv('MC_DATA_DIR', str(root))
    monkeypatch.setenv('USERPROFILE', str(home))
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path / tag / 'clayrune'))
    monkeypatch.setenv('CLAYRUNE_SECRETS_KEY_BACKEND', 'file')
    return root, home / '.claude' / 'projects'


def test_backup_round_trip_across_a_path_with_spaces(tmp_path, monkeypatch):
    root_a, claude_a = _machine(tmp_path, 'a', monkeypatch)
    project = tmp_path / 'a' / 'My App_v1.0'
    project.mkdir()
    (root_a / 'data' / 'projects' / 'p.json').write_text(
        json.dumps({'id': 'p', 'project_path': str(project)}), encoding='utf-8')
    _vault(claude_a, _old_name(project), '# kept under the old name\n', mtime=2_000_000_000)
    _vault(claude_a, cp.encode(str(project)), '# the other one\n', mtime=1_000_000_000)
    (claude_a / cp.encode(str(project)) / 's1.jsonl').write_text('{}\n', encoding='utf-8')

    archive = Path(bk.export_project('p', vault=False)['path'])
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        assert zf.read('records/memory/p/MEMORY.md').startswith(b'# kept under')
    assert any(n.startswith('records/memory_other/p/') for n in names), names
    assert any(n.endswith('/s1.jsonl') for n in names), names

    _, claude_b = _machine(tmp_path, 'b', monkeypatch)
    monkeypatch.setattr(mem, 'CLAUDE_HOME', claude_b)
    target = tmp_path / 'b' / 'Other Place' / 'My App_v2.0'
    target.mkdir(parents=True)
    report = bk.import_project(archive, new_project_path=str(target))

    assert report['status'] == 'applied'
    index = mem._native_memory_path(str(target))
    assert index.read_text(encoding='utf-8').startswith('# kept under')
    assert (claude_b / cp.encode(str(target)) / 's1.jsonl').is_file()
    assert any('memory_other' in w for w in report['warnings']), 'skipped, and said so'


def test_restore_point_rollback_lands_where_the_reader_looks(home, tmp_path):
    project = tmp_path / 'my app'
    paths = {'claude_projects_dir': home, 'memory_fallback_dir': tmp_path / 'fallback'}
    (home / _old_name(project) / 'memory').mkdir(parents=True)   # emptied vault
    dest = bk._restore_point_dest(paths, 'p', str(project), 'memory/topic.md', 'memory_topic')
    assert dest == mem._native_memory_path(str(project)).parent / 'topic.md'
    flat = bk._restore_point_dest(paths, 'p', str(project), 'memory/p.md', 'memory_topic')
    assert flat == tmp_path / 'fallback' / 'p.md'


def test_full_backup_keeps_and_restores_both_folders(tmp_path, monkeypatch):
    root, claude = _machine(tmp_path, 'f', monkeypatch)
    project = tmp_path / 'f' / 'My App_v1.0'
    project.mkdir()
    (root / 'data' / 'projects' / 'p.json').write_text(
        json.dumps({'id': 'p', 'project_path': str(project)}), encoding='utf-8')
    old = _vault(claude, _old_name(project), '# old\n', mtime=2_000_000_000)
    new = _vault(claude, cp.encode(str(project)), '# new\n', mtime=1_000_000_000)

    archive = Path(bk.create_backup({'records': True}, dest_dir=tmp_path / 'out')['path'])
    for d in (old, new):
        (d / 'MEMORY.md').unlink()
    bk.restore_backup(archive, ['records'])

    assert (old / 'MEMORY.md').read_text(encoding='utf-8') == '# old\n'
    assert (new / 'MEMORY.md').read_text(encoding='utf-8') == '# new\n'
