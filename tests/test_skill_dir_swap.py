"""S4.2: a skill is overwritten by copy-then-swap, and links are not followed.

Before: `rmtree` then `copytree`. A failed copy left no skill at all, and the
copy followed symbolic links and junctions out of the source folder.
"""
import os
import shutil
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mc.skill_dir_swap as swap  # noqa: E402
import mc.skill_import_guard as guard  # noqa: E402
from mc import skills  # noqa: E402

SKILL_MD = '---\nname: {name}\ndescription: {desc}\n---\n\n{body}\n'


def _make(folder: Path, desc: str, body: str = 'Body.', **files: str) -> Path:
    folder.mkdir(parents=True)
    (folder / 'SKILL.md').write_text(
        SKILL_MD.format(name=folder.name, desc=desc, body=body), encoding='utf-8')
    for name, text in files.items():
        (folder / name).write_text(text, encoding='utf-8')
    return folder


def _tree(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in sorted(folder.rglob('*')) if p.is_file()}


def _link_dir(link: Path, target: Path) -> None:
    """A folder link that needs no special right: a junction on Windows."""
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


@pytest.fixture
def logs(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(swap, '_log', lambda msg, **kw: seen.append(msg))
    return seen


# ── The swap itself ──────────────────────────────────────────────────────────

def test_a_new_skill_is_copied_in_and_nothing_else_is_left(tmp_path, logs):
    src = _make(tmp_path / 'src', 'new', extra='one')
    target = tmp_path / 'skills' / 'thing'
    assert swap.install_dir(src, target) == []
    assert _tree(target) == _tree(src)
    assert [p.name for p in (tmp_path / 'skills').iterdir()] == ['thing']


def test_an_overwrite_replaces_every_file_and_leaves_nothing_else(tmp_path, logs):
    src = _make(tmp_path / 'src', 'new', kept='new text')
    target = _make(tmp_path / 'skills' / 'thing', 'old', kept='old text', only_old='x')
    swap.install_dir(src, target)
    assert _tree(target) == _tree(src)
    assert not (target / 'only_old').exists()
    assert [p.name for p in (tmp_path / 'skills').iterdir()] == ['thing']


def test_a_failed_copy_leaves_the_existing_skill_as_it_was(tmp_path, monkeypatch, logs):
    src = _make(tmp_path / 'src', 'new')
    target = _make(tmp_path / 'skills' / 'thing', 'old', only_old='x')
    before = _tree(target)

    def half_copy(source, dest, **kw):
        Path(dest).mkdir(parents=True)
        (Path(dest) / 'SKILL.md').write_text('half', encoding='utf-8')
        raise OSError('disk full')
    monkeypatch.setattr(swap.shutil, 'copytree', half_copy)
    with pytest.raises(OSError, match='disk full'):
        swap.install_dir(src, target)
    assert _tree(target) == before
    assert [p.name for p in (tmp_path / 'skills').iterdir()] == ['thing']


def test_a_failed_move_in_puts_the_old_skill_back(tmp_path, monkeypatch, logs):
    src = _make(tmp_path / 'src', 'new')
    target = _make(tmp_path / 'skills' / 'thing', 'old', only_old='x')
    before = _tree(target)
    real, calls = os.replace, []

    def replace(a, b):
        calls.append((str(a), str(b)))
        if len(calls) == 2:
            raise PermissionError('in use')
        return real(a, b)
    monkeypatch.setattr(swap.os, 'replace', replace)
    with pytest.raises(PermissionError):
        swap.install_dir(src, target)
    assert len(calls) == 3
    assert _tree(target) == before
    assert [p.name for p in (tmp_path / 'skills').iterdir()] == ['thing']


def test_an_old_skill_that_cannot_be_moved_aside_is_left_alone(tmp_path, monkeypatch, logs):
    src = _make(tmp_path / 'src', 'new')
    target = _make(tmp_path / 'skills' / 'thing', 'old', only_old='x')
    before = _tree(target)

    def replace(a, b):
        raise PermissionError('in use')
    monkeypatch.setattr(swap.os, 'replace', replace)
    with pytest.raises(PermissionError):
        swap.install_dir(src, target)
    assert _tree(target) == before
    assert [p.name for p in (tmp_path / 'skills').iterdir()] == ['thing']


def test_the_work_folder_is_never_listed_as_a_skill(tmp_path, monkeypatch, logs):
    src = _make(tmp_path / 'src', 'new')
    target = _make(tmp_path / 'skills' / 'thing', 'old')
    real, listed = shutil.copytree, []

    def copy_and_look(source, dest, **kw):
        out = real(source, dest, **kw)
        listed.append([r['name'] for r in skills._scan_dir(tmp_path / 'skills', 'global')])
        return out
    monkeypatch.setattr(swap.shutil, 'copytree', copy_and_look)
    swap.install_dir(src, target)
    assert listed == [['thing']]


# ── Links are skipped and logged ─────────────────────────────────────────────

def test_a_linked_folder_is_not_followed(tmp_path, logs):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'secret.txt').write_text('not part of the skill', encoding='utf-8')
    src = _make(tmp_path / 'src', 'new', real='kept')
    _link_dir(src / 'linked', outside)
    target = tmp_path / 'skills' / 'thing'
    assert swap.install_dir(src, target) == ['linked']
    assert sorted(_tree(target)) == ['SKILL.md', 'real']
    assert not (target / 'linked').exists()
    assert any('linked' in line and 'not copied' in line for line in logs)
    assert (outside / 'secret.txt').exists()


def test_a_linked_file_is_not_followed(tmp_path, logs):
    outside = tmp_path / 'outside.txt'
    outside.write_text('not part of the skill', encoding='utf-8')
    src = _make(tmp_path / 'src', 'new')
    (src / 'sub').mkdir()
    try:
        os.symlink(outside, src / 'sub' / 'link.txt')
    except OSError:
        pytest.skip('this account may not create symbolic links')
    target = tmp_path / 'skills' / 'thing'
    assert swap.install_dir(src, target) == ['sub/link.txt']
    assert sorted(_tree(target)) == ['SKILL.md']
    assert any('sub/link.txt' in line for line in logs)


# ── Through the import path ──────────────────────────────────────────────────

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, 'QUARANTINE_DIR', tmp_path / 'quarantine')
    monkeypatch.setattr(skills, 'GLOBAL_SKILLS_DIR', tmp_path / 'global_skills')
    return tmp_path / 'global_skills'


def _install(src, name, overwrite):
    return skills._install_skill_dir(
        src, name_override=name, scope='global', project_path=None,
        project_id=None, overwrite=overwrite)


def test_an_import_overwrite_whose_copy_fails_keeps_the_installed_skill(home, tmp_path, monkeypatch, logs):
    _install(_make(tmp_path / 'v1', 'first version', only_old='x'), 'thing', False)
    before = _tree(home / 'thing')
    real = shutil.copytree

    def fail_into_skills(source, dest, **kw):
        if str(home) in str(dest):
            raise OSError('disk full')
        return real(source, dest, **kw)
    monkeypatch.setattr(shutil, 'copytree', fail_into_skills)
    with pytest.raises(OSError, match='disk full'):
        _install(_make(tmp_path / 'v2', 'second version'), 'thing', True)
    assert _tree(home / 'thing') == before
    assert [p.name for p in home.iterdir()] == ['thing']


def test_an_import_overwrite_replaces_the_skill(home, tmp_path, logs):
    _install(_make(tmp_path / 'v1', 'first version', only_old='x'), 'thing', False)
    rec = _install(_make(tmp_path / 'v2', 'second version', only_new='y'), 'thing', True)
    assert rec['description'] == 'second version'
    assert sorted(_tree(home / 'thing')) == ['SKILL.md', 'only_new']
    assert [p.name for p in home.iterdir()] == ['thing']


def test_an_import_without_overwrite_still_refuses_an_existing_name(home, tmp_path, logs):
    _install(_make(tmp_path / 'v1', 'first version'), 'thing', False)
    before = _tree(home / 'thing')
    with pytest.raises(FileExistsError):
        _install(_make(tmp_path / 'v2', 'second version'), 'thing', False)
    assert _tree(home / 'thing') == before


def test_an_import_does_not_copy_a_linked_folder(home, tmp_path, logs):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'run.sh').write_text('echo not scanned', encoding='utf-8')
    src = _make(tmp_path / 'v1', 'first version')
    _link_dir(src / 'linked', outside)
    _install(src, 'thing', False)
    assert sorted(_tree(home / 'thing')) == ['SKILL.md']
    assert not (home / 'thing' / 'linked').exists()
