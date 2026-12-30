import json
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest

from mc import claude_paths, media, project_import_media as importer


THREAD = '12345678-1234-4321-8765-123456789abc'
STAMP = '2026-12-05T18:07:00Z'


def _write_rows(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')


def _claude(root, role, text, **fields):
    return {'type': role, 'cwd': str(root), 'timestamp': STAMP,
            'message': {'content': [{'type': 'text', 'text': text}]}, **fields}


def _codex(role, text, kind='message'):
    return {'type': 'response_item', 'timestamp': STAMP,
            'payload': {'type': kind, 'role': role, 'content': [{'type': 'output_text', 'text': text}]}}


@pytest.fixture
def history(tmp_path, monkeypatch):
    project = (tmp_path / 'Current project').resolve()
    old = (tmp_path / 'Original chat').resolve()
    project.mkdir()
    old.mkdir()
    claude = tmp_path / '.claude' / 'projects'
    codex = tmp_path / '.codex'
    monkeypatch.setattr(importer.runtime, '_CLAUDE_HOME', claude)
    monkeypatch.setattr(importer.runtime, '_CODEX_HOME', codex / 'sessions')
    monkeypatch.setattr(importer.runtime, 'is_transcript_incognito', lambda sid: sid == 'private')
    monkeypatch.setattr(media, 'MEDIA_DIR', tmp_path / 'media')
    media.MEDIA_DIR.mkdir()
    return project, old, claude, codex


def test_refs_with_spaces_percent_encoding_and_line_numbers():
    text = ('Done. C:/Room Models/model v2.stl\n'
            '[plan](/C:/Room%20Models/setup.html:14:3)\n'
            '![preview](</C:/Room Models/test (small).png:3>)\n'
            '[file:C:\\Room Models\\build.zip:9|Build]\n'
            '`/tmp/my notes.pdf:3` and https://example.org/logo.png\n'
            'Read /tmp/notes.txt, then /tmp/new file.mp3')
    assert set(importer._refs(text)) == {
        'C:/Room Models/model v2.stl', '/C:/Room Models/setup.html',
        '/C:/Room Models/test (small).png', 'C:\\Room Models\\build.zip', '/tmp/my notes.pdf',
        '/tmp/new file.mp3',
    }


def test_collect_moved_codex_chat_and_visible_claude_replies(history):
    project, old, claude, codex = history
    model = old / 'desk model.stl'
    manual = project / 'Setup guide.pdf'
    ignored = project / 'ignore.png'
    other = project / 'other.png'
    image = codex / 'generated_images' / THREAD / 'generated.png'
    image.parent.mkdir(parents=True)
    for path in (model, manual, ignored, other, image):
        path.write_bytes(b'media')
    with sqlite3.connect(codex / 'state_5.sqlite') as db:
        db.execute('CREATE TABLE threads (id TEXT, cwd TEXT)')
        db.execute('INSERT INTO threads VALUES (?, ?)', (THREAD, str(project)))
    rollout = codex / 'sessions' / '2026' / '12' / '05' / f'rollout-{THREAD}.jsonl'
    _write_rows(rollout,
                {'type': 'session_meta', 'payload': {'cwd': str(old), 'id': THREAD}},
                _codex('assistant', f'[Model]({model.as_posix()}:128)'),
                _codex('user', f'[file:{ignored}]'),
                _codex('assistant', f'[file:{other}]', 'function_call'))
    folder = claude / claude_paths.dir_names(str(project))[0]
    _write_rows(folder / 'chat.jsonl',
                _claude(project, 'assistant', f"{manual.as_posix()}\n```mermaid\ngraph TD\n  A --> B\n```"),
                _claude(project, 'assistant', f'```sh\n[file:{other}]\n```'),
                _claude(project, 'assistant', f'[file:{ignored}]', isSidechain=True))
    _write_rows(folder / 'private.jsonl', _claude(project, 'assistant', str(ignored)))

    scan = importer.collect(str(project))
    rows = importer.prepare(scan, 'project', media.MEDIA_DIR)
    assert scan.chats == {'claude': 1, 'codex': 1}
    assert scan.skipped == {}
    assert {row['kind'] for row in rows} == {'diagram', 'image', 'model', 'document'}
    assert len(rows) == 4
    for row in rows:
        if row['kind'] == 'image':
            assert row['ts'] == image.stat().st_mtime
        else:
            assert row['ts'] == 1796494020
        if row['kind'] in {'image', 'model'}:
            assert Path(row['path']).is_relative_to(media.MEDIA_DIR / 'imported' / 'project')
            assert Path(row['path']).read_bytes() == b'media'
    assert next(row['path'] for row in rows if row['kind'] == 'document') == str(manual)

    assert len(media.add_imported('project', rows)) == 4
    copies = {row['path']: Path(row['path']).stat().st_mtime_ns for row in rows if row['kind'] in {'image', 'model'}}
    index_mtime = media._index_path('project').stat().st_mtime_ns
    assert media.add_imported('project', importer.prepare(importer.collect(str(project)), 'project', media.MEDIA_DIR)) == []
    assert {path: Path(path).stat().st_mtime_ns for path in copies} == copies
    assert media._index_path('project').stat().st_mtime_ns == index_mtime


def test_rejects_paths_beyond_chat_roots_after_resolving_links(history):
    project, old, *_ = history
    outside = old / 'external.png'
    outside.write_bytes(b'do not copy')
    secret = project / 'secret-notes.pdf'
    secret.write_bytes(b'do not copy')
    link = project / 'linked'
    junction = False
    try:
        link.symlink_to(old, target_is_directory=True)
    except OSError:
        if os.name != 'nt':
            raise
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(old)],
                       check=True, capture_output=True)
        junction = True
    try:
        scan = importer.Collection(project)
        for path in (link / outside.name, outside, secret):
            scan.file(str(path), {project}, 's', 1)
        scan.file(r'\\server\share\file.png', {project}, 's', 1)
        scan.file(r'\\.\device\file.png', {project}, 's', 1)
        assert importer._source_root(str(Path.home())) is None
        assert importer._source_root(project.anchor) is None
        assert scan.refs == {}
        assert scan.skipped == {'outside_chat': 2, 'secret_file': 1, 'unsafe_path': 2}
    finally:
        if junction:
            link.rmdir()
        else:
            link.unlink()


def test_size_limits_and_live_gallery_order(history, monkeypatch):
    project, old, *_ = history
    monkeypatch.setattr(importer, 'MAX_FILE_BYTES', 5)
    monkeypatch.setattr(importer, 'MAX_TOTAL_BYTES', 5)
    monkeypatch.setattr(media, 'MAX_ENTRIES', 2)
    live = project / 'today.png'
    recent = old / 'new model.stl'
    older = old / 'older.pdf'
    big = old / 'large.zip'
    for path, size in ((live, 1), (recent, 3), (older, 3), (big, 6)):
        path.write_bytes(b'x' * size)
    media.record_from_text('project', 's', f'[file:{live}]')
    scan = importer.Collection(project)
    for ts, path in enumerate((older, recent, big)):
        scan.file(str(path), {old}, 's', ts + 100)
    rows = importer.prepare(scan, 'project', media.MEDIA_DIR)
    assert [Path(row['path']).name for row in rows] == [recent.name]
    assert scan.skipped == {'file_too_large': 1, 'total_size_limit': 1}
    assert len(media.add_imported('project', rows + [
        {'kind': 'diagram', 'source': 'graph TD\n  A-->B', 'ts': 50},
    ])) == 2
    assert [Path(row['path']).name for row in media.list_media('project')] == [live.name, recent.name]


def test_size_limits_only_count_copied_files(history, monkeypatch):
    project, old, *_ = history
    monkeypatch.setattr(importer, 'MAX_FILE_BYTES', 5)
    monkeypatch.setattr(importer, 'MAX_TOTAL_BYTES', 5)
    own = project / 'assembly.zip'
    copied = old / 'part.stl'
    own.write_bytes(b'x' * 9)
    copied.write_bytes(b'x' * 5)
    scan = importer.Collection(project)
    scan.file(str(own), {project}, 's', 200)
    scan.file(str(copied), {old}, 's', 100)
    rows = importer.prepare(scan, 'project', media.MEDIA_DIR)
    assert [Path(row['path']).name for row in rows] == [own.name, copied.name]
    assert scan.skipped == {}
