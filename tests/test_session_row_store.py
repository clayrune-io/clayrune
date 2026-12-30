"""List rows kept across a restart (MC-1263): a warm start reads no transcript,
and a stored row never outlives the chat it came from."""
import json
import os

import pytest

from mc import agent_runtime as art
from mc import incognito_registry, session_row_store


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    """A project with transcripts, and a `restart()` that empties memory."""
    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(art, '_CLAUDE_HOME', tmp_path / 'claude' / 'projects')
    monkeypatch.setattr(art, '_SESSION_ROW_CACHE', {})
    project = str(tmp_path / 'proj')

    class Rig:
        runtime = art.ClaudeRuntime()
        store_path = tmp_path / 'home' / 'session_row_cache.json'
        directory = art._CLAUDE_HOME / str(runtime._encode_project_path(project))
        opened: list = []

        def write(self, sid, *texts, mtime=1_700_000_000):
            self.directory.mkdir(parents=True, exist_ok=True)
            f = self.directory / f'{sid}.jsonl'
            f.write_text(''.join(json.dumps(
                {'type': 'user', 'message': {'role': 'user', 'content': t}}) + '\n'
                for t in texts), encoding='utf-8')
            os.utime(f, (mtime, mtime))
            return f

        def restart(self):
            art._SESSION_ROW_CACHE.clear()
            art._SESSION_ROW_STORE._loaded_from = None
            art._SESSION_ROW_STORE._written = set()
            art._SESSION_ROW_STORE._dirty = False
            self.opened.clear()

        def rows(self, **kw):
            kw.setdefault('include_off_record', True)
            return {r['session_id']: r['last_user']
                    for r in self.runtime.list_sessions(project, limit=20, **kw)}

        def flush(self):
            return art._SESSION_ROW_STORE.flush()

        def stored(self):
            return self.store_path.read_text(encoding='utf-8') if self.store_path.exists() else ''

    r = Rig()
    real_row = r.runtime.parse_event

    def counting(line):
        r.opened.append(line)
        return real_row(line)

    monkeypatch.setattr(r.runtime, 'parse_event', counting)
    r.restart()
    yield r
    r.restart()


def test_a_restart_reads_no_unchanged_transcript(rig):
    rig.write('a', 'alpha question')
    rig.write('b', 'beta question')
    cold = rig.rows()
    assert len(rig.opened) == 2
    assert rig.flush() is True
    assert rig.flush() is False  # nothing new

    rig.restart()
    assert rig.rows() == cold
    assert rig.opened == []


def test_an_edited_transcript_is_read_again(rig):
    rig.write('a', 'first')
    rig.rows()
    rig.flush()
    rig.restart()
    rig.write('a', 'first', 'second', mtime=1_700_000_100)
    assert rig.rows() == {'a': 'second'}


def test_a_deleted_transcript_is_gone_from_the_list_and_the_file(rig):
    gone = rig.write('a', 'deleted words')
    rig.write('b', 'kept words')
    rig.rows()
    rig.flush()
    rig.restart()
    gone.unlink()
    assert rig.rows() == {'b': 'kept words'}
    assert rig.flush() is True
    assert 'deleted words' not in rig.stored() and 'kept words' in rig.stored()


def test_an_off_record_chat_is_never_written(rig):
    rig.write('a', 'secret words')
    rig.write('b', 'plain words')
    art.mark_transcript_incognito('a')
    assert rig.rows() == {'a': 'secret words', 'b': 'plain words'}  # the human list
    rig.flush()
    assert 'secret words' not in rig.stored() and 'plain words' in rig.stored()
    rig.restart()
    assert rig.rows(include_off_record=False) == {'b': 'plain words'}


def test_marking_a_chat_removes_it_from_the_file_at_once(rig):
    """Forget marks the conversation; it does not wait for the next flush."""
    rig.write('a', 'forget these words')
    rig.write('b', 'plain words')
    rig.rows()
    rig.flush()
    assert 'forget these words' in rig.stored()
    art.mark_transcript_incognito('a')
    assert 'forget these words' not in rig.stored() and 'plain words' in rig.stored()


def test_a_repeated_mark_does_not_reread_the_file(rig, monkeypatch):
    rig.write('a', 'words')
    rig.rows()
    rig.flush()
    art.mark_transcript_incognito('a')
    reads = []
    monkeypatch.setattr(art._SESSION_ROW_STORE, '_read', lambda path: reads.append(path) or {})
    art.mark_transcript_incognito('a')
    assert reads == []


def test_a_restore_that_adds_marks_removes_them_too(rig):
    rig.write('a', 'restored mark words')
    rig.rows()
    rig.flush()
    incognito_registry.merge(art._incognito_registry_path(), {'a': '2026-01-01'})
    assert 'restored mark words' not in rig.stored()


def test_a_mark_made_while_the_server_was_down_wins_at_load(rig):
    rig.write('a', 'marked offline words')
    rig.rows()
    rig.flush()
    art._incognito_registry_path().write_text('{"a": "2026-01-01"}', encoding='utf-8')
    rig.restart()
    assert rig.rows(include_off_record=False) == {}
    assert 'marked offline words' not in rig.stored()


def test_an_unreadable_registry_leaves_nothing_on_disk(rig):
    rig.write('a', 'some words')
    rig.rows()
    rig.flush()
    rig.write('a', 'some words', 'more', mtime=1_700_000_100)
    rig.rows()
    art._incognito_registry_path().write_text('{not json', encoding='utf-8')
    assert rig.flush() is False
    assert not rig.store_path.exists()


@pytest.mark.parametrize('content', [
    '{not json', '[]', '{"format": 99, "rows": {}}',
    '{"format": 1, "parser": "other code", "rows": {}}',
    '{"format": 1}',
])
def test_a_corrupt_or_old_file_is_ignored_and_rebuilt(rig, content):
    rig.write('a', 'real words')
    rig.store_path.parent.mkdir(parents=True, exist_ok=True)
    rig.store_path.write_text(content, encoding='utf-8')
    assert rig.rows() == {'a': 'real words'}
    assert len(rig.opened) == 1
    assert rig.flush() is True
    rig.restart()
    assert rig.rows() == {'a': 'real words'} and rig.opened == []


def test_rows_from_other_parser_code_are_not_used(rig, monkeypatch):
    rig.write('a', 'words')
    rig.rows()
    rig.flush()
    rig.restart()
    monkeypatch.setattr(art, '_ROW_PARSER', 'changed')
    rig.rows()
    assert len(rig.opened) == 1


@pytest.mark.parametrize('current,previous', session_row_store._CLAUDE_PARSER_COMPATIBILITY.items())
def test_codex_import_update_loads_rows_from_the_previous_claude_parser(rig, monkeypatch, current, previous):
    rig.write('a', 'existing words')
    rig.rows()
    rig.flush()
    stored = json.loads(rig.store_path.read_text(encoding='utf-8'))
    stored['parser'] = previous
    rig.store_path.write_text(json.dumps(stored), encoding='utf-8')
    rig.restart()
    monkeypatch.setattr(session_row_store, 'parser_fingerprint', lambda module: current)
    monkeypatch.setattr(art, '_ROW_PARSER', session_row_store.claude_parser_fingerprint(art))
    assert rig.rows() == {'a': 'existing words'} and rig.opened == []


def test_the_parser_fingerprint_follows_the_source(tmp_path):
    source = tmp_path / 'm.py'
    source.write_text('A = 1', encoding='utf-8')
    module = type('M', (), {'__file__': str(source)})
    before = session_row_store.parser_fingerprint(module)
    source.write_text('A = 2', encoding='utf-8')
    assert session_row_store.parser_fingerprint(module) != before
