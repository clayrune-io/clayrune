"""Setting queued skill / preference proposals aside (mc/distiller_archive.py),
and "Forget this conversation" reaching into what was set aside."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from mc import conversation_forget_artifacts, distiller_archive
from tests.test_conversation_forget import env, _forget, _undo  # noqa: F401  (env is a fixture)

DATE = '2026-12-18'
CLI = Path(__file__).resolve().parent.parent / 'tools' / 'archive-lesson-proposals.py'


def _artifact(root, scope, name, filename, *, created='2026-12-01', session='mcsess-other',
              kind=None):
    d = root / '_proposed' / scope / name
    d.mkdir(parents=True, exist_ok=True)
    kind = kind or filename.split('.')[0].lower()
    (d / filename).write_bytes((
        f'---\nkind: "{kind}"\nname: "{name}"\nevidence_session_ids: ["{session}"]\n'
        f'created_at: "{created}T00:00:00Z"\n---\n\n# {name}\n\nbody\n').encode('utf-8'))
    return d


def _tree(base):
    return {p.relative_to(base).as_posix(): p.read_bytes()
            for p in sorted(base.rglob('*')) if p.is_file()}


def _queue(root):
    """Two lessons to move and one of everything that must stay."""
    _artifact(root, 'p1', 's', 'SKILL.md', created='2026-11-01')
    _artifact(root, 'global', 'pref', 'PREFERENCE.md', created='2026-12-02')
    _artifact(root, 'p1', 'expl', 'EXPLORATION.md')
    mixed = _artifact(root, 'p1', 'mixed', 'SKILL.md')
    (mixed / 'EXPLORATION.md').write_bytes(b'x')
    _artifact(root, 'p1', 'upd', 'UPDATE.md')
    _artifact(root, 'p1', 'liar', 'PREFERENCE.md', kind='exploration')
    flat = root / '_proposed' / 'old-flat'
    flat.mkdir()
    (flat / 'SKILL.md').write_bytes(b'flat')


STAYS = ['old-flat', 'p1/liar', 'p1/mixed', 'p1/upd']


def test_dry_run_counts_and_moves_nothing(tmp_path):
    _queue(tmp_path)
    before = _tree(tmp_path)
    res = distiller_archive.archive(tmp_path, date=DATE)
    assert res['would_move']['count'] == {'preference': 1, 'skill': 1}
    assert res['would_move']['date_range'] == {'oldest': '2026-11-01', 'newest': '2026-12-02'}
    assert res['explorations'] == 1
    assert sorted(rel for rel, _ in res['left_alone']) == STAYS
    assert _tree(tmp_path) == before


def test_apply_moves_only_lessons_and_restore_puts_them_back(tmp_path):
    _queue(tmp_path)
    before = _tree(tmp_path / '_proposed')
    res = distiller_archive.archive(tmp_path, apply=True, date=DATE)
    moved = res['moved']
    dest = tmp_path / '_archive' / DATE
    assert (dest / 'p1' / 's' / 'SKILL.md').is_file()
    assert (dest / 'global' / 'pref' / 'PREFERENCE.md').is_file()
    assert not (tmp_path / '_proposed' / 'p1' / 's').exists()
    assert (tmp_path / '_proposed' / 'p1' / 'expl' / 'EXPLORATION.md').is_file()
    assert not list((tmp_path / '_archive').rglob('EXPLORATION.md'))
    manifest = json.loads((dest / 'MANIFEST.json').read_text(encoding='utf-8'))
    assert manifest['count'] == {'preference': 1, 'skill': 1}
    assert manifest['bytes'] == moved['bytes'] > 0
    assert manifest['source'] == 'data/skills/_proposed'
    assert manifest['date_range'] == moved['date_range']

    assert distiller_archive.restore(tmp_path)['would_restore']['count'] == {
        'preference': 1, 'skill': 1}
    assert not (tmp_path / '_proposed' / 'p1' / 's').exists()     # dry run
    back = distiller_archive.restore(tmp_path, apply=True)
    assert back['restored']['count'] == {'preference': 1, 'skill': 1}
    assert back['left_alone'] == []
    assert _tree(tmp_path / '_proposed') == before
    emptied = json.loads((dest / 'MANIFEST.json').read_text(encoding='utf-8'))
    assert emptied['count'] == {'preference': 0, 'skill': 0}


def test_nothing_is_overwritten(tmp_path):
    _artifact(tmp_path, 'p1', 's', 'SKILL.md')
    distiller_archive.archive(tmp_path, apply=True, date=DATE)
    again = _artifact(tmp_path, 'p1', 's', 'SKILL.md', session='mcsess-newer')
    newer = _tree(again)
    res = distiller_archive.archive(tmp_path, apply=True, date=DATE)
    assert [rel for rel, _ in res['left_alone']] == ['p1/s']
    res = distiller_archive.restore(tmp_path, apply=True)
    assert [rel for rel, _ in res['left_alone']] == [f'{DATE}/p1/s']
    assert _tree(again) == newer
    assert (tmp_path / '_archive' / DATE / 'p1' / 's' / 'SKILL.md').is_file()


def test_cli_is_a_dry_run_unless_told_otherwise(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location('archive_cli', CLI)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    _queue(tmp_path)
    before = _tree(tmp_path)
    assert cli.main(['--skills-root', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert 'DRY RUN' in out and 'would move: 1 preference, 1 skill' in out
    assert 'explorations untouched: 1' in out
    assert _tree(tmp_path) == before


def test_forget_reaches_an_archived_proposal_and_undo_returns_it_there(env):
    root = conversation_forget_artifacts.skills_root()
    _artifact(root, 'forgetp', 'mine', 'PREFERENCE.md', session='mcsess-target')
    _artifact(root, 'forgetp', 'theirs', 'SKILL.md', session='mcsess-other')
    distiller_archive.archive(root, apply=True, date=DATE)
    held = root / '_archive' / DATE / 'forgetp'
    before = _tree(held / 'mine')

    res = _forget(env)

    assert res['artifacts_moved'] == [f'_archive/{DATE}/forgetp/mine']
    assert not (held / 'mine').exists()
    assert (held / 'theirs' / 'SKILL.md').is_file()
    # Restoring the archive does not bring the forgotten one back.
    distiller_archive.restore(root, apply=True)
    assert not (root / '_proposed' / 'forgetp' / 'mine').exists()

    assert _undo(env, res['forget_id'])['artifacts_restored'] == res['artifacts_moved']
    assert _tree(held / 'mine') == before
