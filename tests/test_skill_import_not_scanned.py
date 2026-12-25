"""ML37 (rest): the import scan says which files it did not read.

A compiled program file (.exe .dll .so .dylib .bin) and a file over the size
cap are copied on import without being read. The scan now reports each one as
a `not_scanned` finding. That finding is shown to the person importing and
never decides the verdict: an import is not refused for it alone, and nothing
that is refused without it is allowed because of it.
"""
import shutil
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mc.skill_import_guard as guard  # noqa: E402
from mc import skills  # noqa: E402

FIXTURES = PROJECT_ROOT / 'tests' / 'fixtures' / 'malicious_skills'
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rIHDR' + bytes(range(64))
COMPILED = b'\x7fELF\x02\x01\x01' + bytes(range(200))


@pytest.fixture(autouse=True)
def _private_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, 'QUARANTINE_DIR', tmp_path / 'quarantine')
    monkeypatch.setattr(skills, 'GLOBAL_SKILLS_DIR', tmp_path / 'global_skills')


def _skill(tmp_path, extra_files: dict[str, bytes], fixture: str = 'benign-skill'):
    src = tmp_path / 'src'
    shutil.copytree(FIXTURES / fixture, src)
    for name, data in extra_files.items():
        (src / name).write_bytes(data)
    return src


def _notes(findings):
    return [f for f in findings if f.category == 'not_scanned']


def _install(src, name, **kw):
    return skills._install_skill_dir(
        src, name_override=name, scope='global', project_path=None,
        project_id=None, overwrite=False, **kw)


# ── What the scan reports ────────────────────────────────────────────────────

@pytest.mark.parametrize('ext', ['.exe', '.dll', '.so', '.dylib', '.bin'])
def test_a_compiled_program_file_is_reported_as_not_scanned(tmp_path, ext):
    src = _skill(tmp_path, {'tool' + ext: COMPILED})
    findings = guard.scan_skill_dir(src)
    assert [(f.category, f.severity, f.file) for f in findings] == [
        ('not_scanned', 'caution', 'tool' + ext)]


def test_the_extension_is_matched_whatever_its_case(tmp_path):
    src = _skill(tmp_path, {'TOOL.BIN': COMPILED})
    assert len(_notes(guard.scan_skill_dir(src))) == 1


@pytest.mark.parametrize('name', ['logo.png', 'photo.jpg', 'icon.ico', 'anim.gif', 'pic.webp'])
def test_an_image_stays_silent(tmp_path, name):
    src = _skill(tmp_path, {name: PNG})
    assert guard.scan_skill_dir(src) == []


def test_a_file_over_the_size_cap_is_reported_as_not_scanned(tmp_path):
    src = _skill(tmp_path, {'data.txt': b'a' * 2_000_001})
    findings = guard.scan_skill_dir(src)
    assert [(f.category, f.severity, f.file) for f in findings] == [
        ('not_scanned', 'caution', 'data.txt')]


def test_a_file_at_the_size_cap_is_read_and_not_reported(tmp_path):
    src = _skill(tmp_path, {'data.txt': b'a' * 2_000_000})
    assert guard.scan_skill_dir(src) == []


def test_a_script_over_the_size_cap_still_blocks_and_is_reported_once(tmp_path):
    # Padding a script past the cap was already a blocking finding. It must
    # not be downgraded to the note.
    src = _skill(tmp_path, {'big.sh': b'#' * 2_000_001})
    findings = guard.scan_skill_dir(src)
    assert [(f.category, f.file) for f in findings] == [('encoded_blob', 'big.sh')]
    assert guard.evaluate(findings, tier='community')['allow'] is False


def test_a_packed_file_named_bin_still_blocks(tmp_path):
    src = _skill(tmp_path, {'tool.bin': b'PK\x03\x04' + bytes(100)})
    findings = guard.scan_skill_dir(src)
    assert [(f.category, f.file) for f in findings] == [('encoded_blob', 'tool.bin')]
    assert guard.evaluate(findings, tier='community')['allow'] is False


def test_each_file_gets_its_own_note(tmp_path):
    src = _skill(tmp_path, {'a.bin': COMPILED, 'b.dll': COMPILED, 'c.png': PNG})
    assert sorted(f.file for f in _notes(guard.scan_skill_dir(src))) == ['a.bin', 'b.dll']


# ── The note never decides the verdict ───────────────────────────────────────

NOTE = guard.Finding('not_scanned', 'caution', 'tool.bin', 0, '', 'not read')
CAUTION = guard.Finding('network_call', 'caution', 'f', 1, '', '')
WARNING = guard.Finding('persistence', 'warning', 'f', 1, '', '')


@pytest.mark.parametrize('tier', ['community', 'trusted'])
def test_the_note_alone_is_allowed_and_still_returned(tier):
    v = guard.evaluate([NOTE], tier=tier)
    assert v['allow'] is True
    assert [f['category'] for f in v['findings']] == ['not_scanned']
    assert 'forced' not in v


def test_the_note_alone_with_force_is_not_recorded_as_forced():
    v = guard.evaluate([NOTE], tier='community', force=True)
    assert v['allow'] is True and 'forced' not in v


def test_the_note_does_not_let_through_what_was_refused():
    assert guard.evaluate([CAUTION], tier='community')['allow'] is False
    v = guard.evaluate([NOTE, CAUTION], tier='community')
    assert v['allow'] is False
    assert len(v['findings']) == 2
    assert guard.evaluate([NOTE, WARNING], tier='trusted')['allow'] is False
    assert guard.evaluate([NOTE, CAUTION], tier='trusted')['allow'] is True


def test_only_a_caution_in_the_category_is_non_blocking():
    # The category alone is not a pass: a finding filed under it at a higher
    # severity blocks like any other.
    loud = guard.Finding('not_scanned', 'warning', 'tool.bin', 0, '', '')
    assert guard.evaluate([loud], tier='community')['allow'] is False
    assert guard.evaluate([loud], tier='trusted')['allow'] is False


# ── A real import ────────────────────────────────────────────────────────────

def test_an_import_with_a_bin_is_installed_and_shows_the_note(tmp_path):
    src = _skill(tmp_path, {'tool.bin': COMPILED})
    rec = _install(src, 'with-bin')
    assert (tmp_path / 'global_skills' / 'with-bin' / 'tool.bin').exists()
    assert [(f['category'], f['file']) for f in rec['scan_findings']] == [
        ('not_scanned', 'tool.bin')]
    assert not (tmp_path / 'quarantine').exists()


def test_an_import_with_a_png_is_installed_with_nothing_to_show(tmp_path):
    src = _skill(tmp_path, {'logo.png': PNG})
    rec = _install(src, 'with-png')
    assert (tmp_path / 'global_skills' / 'with-png' / 'logo.png').exists()
    assert not rec.get('scan_findings')
    assert not (tmp_path / 'quarantine').exists()


def test_a_refused_folder_stays_refused_with_a_bin_in_it(tmp_path):
    src = _skill(tmp_path, {'tool.bin': COMPILED}, fixture='destructive-skill')
    with pytest.raises(guard.SkillQuarantined) as exc:
        _install(src, 'bad-with-bin')
    assert not (tmp_path / 'global_skills' / 'bad-with-bin').exists()
    assert 'not_scanned' in {f['category'] for f in exc.value.verdict['findings']}
