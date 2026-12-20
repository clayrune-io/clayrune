"""Vault redaction at the points Clayrune renders or persists agent output.

mc/secrets_store.redact() says to call it on anything headed for a transcript,
a log or MEMORY.md. Until 2026-09-15 only tools/with-secret.py did, and the
server's redaction table never saw what with-secret dispensed, because
with-secret is a separate process. Each test here hands out a synthetic secret
and pushes it down one path.
"""
from __future__ import annotations

import importlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

SECRET = 'SYNTH-vault-Zq7x9W3kL-not-real'
MARKER = '[redacted:synthetic.token]'


@pytest.fixture()
def vault(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAYRUNE_HOME', str(tmp_path / '.clayrune'))
    monkeypatch.setenv('CLAYRUNE_SECRETS_KEY_BACKEND', 'file')
    monkeypatch.delenv('CLAUDE_CODE_SESSION_ID', raising=False)
    from mc import secrets_store

    def _reset():
        secrets_store._dispensed.clear()
        # getattr: keeps the suite runnable against a vault without the sync,
        # so a revert shows the leaks as failures rather than fixture errors.
        getattr(secrets_store, '_audit_sync_offset', {}).clear()

    _reset()
    yield secrets_store
    _reset()


@pytest.fixture()
def dispensed(vault):
    vault.set_secret('synthetic.token', SECRET)
    assert vault.get_secret_value('synthetic.token', consumer='test') == SECRET
    return vault


def _no_leak(lines):
    blob = '\n'.join(str(line) for line in lines)
    assert SECRET not in blob, blob
    assert MARKER in blob, blob


class _FakeProc:
    def __init__(self, lines, rc=0):
        self.stdout = io.StringIO('\n'.join(lines) + '\n')
        self.pid = -1
        self.returncode = rc

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        pass


# ── The table itself ─────────────────────────────────────────────────────────

def test_value_dispensed_by_with_secret_is_redacted_in_another_process(vault):
    vault.set_secret('synthetic.token', SECRET)
    env = dict(os.environ)
    env.pop('CLAUDE_CODE_SESSION_ID', None)
    p = subprocess.run(
        [sys.executable, str(REPO / 'tools' / 'with-secret.py'),
         '--env', 'X=synthetic.token', '--', sys.executable, '-c', 'pass'],
        env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    # with-secret registered the value in ITS table; ours is still empty.
    assert vault._dispensed == {}
    assert vault.redact(f'echo {SECRET}') == f'echo {MARKER}'


def test_sync_does_not_register_a_value_rotated_in_after_its_last_read(vault, monkeypatch):
    clock = iter(f'2026-09-15T10:00:{s:02d}Z' for s in range(60))
    monkeypatch.setattr(vault, 'now_iso', lambda: next(clock))
    vault.set_secret('synthetic.token', 'old-value-111111')
    vault.get_secret_value('synthetic.token', consumer='other-process')
    vault.set_secret('synthetic.token', SECRET)
    vault._dispensed.clear()  # as if that read happened in another process
    assert vault.redact(SECRET) == SECRET
    assert vault.redact('old-value-111111') == 'old-value-111111'


def test_audit_timestamps_compare_as_times_not_text(vault):
    # now_iso() omits a zero fraction; as text '...00Z' sorts after '...00.5Z'.
    assert (vault._ts_key('2026-09-15T10:00:00Z')
            < vault._ts_key('2026-09-15T10:00:00.500000Z'))


def test_sync_never_registers_a_totp_seed(vault):
    seed = 'JBSWY3DPEHPK3PXP'
    vault.set_secret('synthetic.totp', seed, kind=vault.KIND_TOTP)
    vault.generate_totp_code('synthetic.totp', consumer='test')
    vault._dispensed.clear()
    vault._audit_sync_offset.clear()
    assert vault.redact(f'seed {seed}') == f'seed {seed}'


def test_redact_on_an_install_with_no_vault_creates_nothing(vault):
    assert vault.redact('ordinary agent output') == 'ordinary agent output'
    ap = vault.audit_path()
    ap.parent.mkdir(parents=True, exist_ok=True)
    ap.write_text(json.dumps({'ts': '2026-09-15T10:00:00Z', 'event': 'read',
                              'name': 'ghost.secret'}) + '\n', encoding='utf-8')
    assert vault.redact('ordinary agent output') == 'ordinary agent output'
    assert not vault.store_path().exists()
    assert not vault.key_file_path().exists()


def test_value_needing_json_escapes_is_redacted_inside_a_stream_json_line(vault):
    tricky = 'pa"ss\\wörd-7788'
    vault.set_secret('synthetic.tricky', tricky)
    vault.get_secret_value('synthetic.tricky', consumer='test')
    for ensure_ascii in (False, True):
        line = json.dumps({'type': 'assistant', 'text': f'it is {tricky}'},
                          ensure_ascii=ensure_ascii)
        out = vault.redact(line)
        assert json.loads(out)['text'] == 'it is [redacted:synthetic.tricky]'


# ── Live stream readers → log_lines (and so SSE, agent_log summary) ─────────

def _claude_lines():
    return [
        json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'text', 'text': f'The token is {SECRET}'}]}}),
        json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'name': 'Bash',
             'input': {'command': f'curl -H "Authorization: {SECRET}" x'}}]}}),
        f'stray stderr line {SECRET}',
        json.dumps({'type': 'result', 'session_id': 'abc', 'num_turns': 1}),
    ]


@pytest.mark.parametrize('reader', ['_read_agent_stream', '_read_agent_stream_b'])
def test_claude_stream_readers_redact_before_log_lines(dispensed, tmp_data_dir, reader):
    server = importlib.import_module('server')
    importlib.reload(server)
    session = {'project_id': 'p-redact', 'status': 'running', 'log_lines': [],
               'last_output_time': 0.0, 'last_status_change_time': 0.0,
               'provider': 'claude'}
    proc = _FakeProc(_claude_lines())
    session['proc'] = proc
    getattr(server, reader)(proc, session)
    _no_leak(session['log_lines'])
    assert SECRET not in json.dumps(session, default=str)


def test_generic_mode_a_reader_redacts(dispensed):
    from mc import agent_runtime as ar
    lines = [json.dumps({'type': 'item.completed', 'item': {
        'id': 'i1', 'type': 'command_execution', 'command': f'echo {SECRET}',
        'aggregated_output': f'{SECRET}\n', 'exit_code': 0,
        'status': 'completed'}}), f'stray output {SECRET}']
    proc = _FakeProc(lines)
    session = {'log_lines': [], 'proc': proc}
    handle = ar.SessionHandle(
        mc_session_id='s1', provider='codex', mode='A', project_path='/p',
        project_id='p1', session_dict=session, meta={'callbacks': {}})
    ar._mode_a_reader(proc, handle, ar.CodexRuntime())
    _no_leak(session['log_lines'])


def test_gemini_reader_redacts_text_and_stderr_tail(dispensed):
    from mc import agent_runtime as ar
    lines = [f'Loaded cached credentials {SECRET}',
             json.dumps({'type': 'message', 'role': 'assistant',
                         'text': f'token {SECRET}', 'content': f'token {SECRET}'})]
    proc = _FakeProc(lines)
    session = {'log_lines': [], 'proc': proc}
    handle = ar.SessionHandle(
        mc_session_id='s1', provider='gemini', mode='A', project_path='/p',
        project_id='p1', session_dict=session, meta={'callbacks': {}})
    ar.GeminiRuntime()._read_stream(proc, handle)
    _no_leak(session['log_lines'])
    assert SECRET not in '\n'.join(session.get('_gemini_stderr_tail', []))


# ── On-disk transcript → chat render / revive seed ──────────────────────────

def test_transcript_render_redacts(dispensed, tmp_path):
    from mc import agent_runtime as ar
    f = tmp_path / 'session.jsonl'
    f.write_text('\n'.join([
        json.dumps({'type': 'user', 'timestamp': 't',
                    'message': {'role': 'user', 'content': f'use {SECRET}'}}),
        json.dumps({'type': 'assistant', 'timestamp': 't', 'message': {
            'content': [{'type': 'text', 'text': f'ok {SECRET}'}]}}),
    ]) + '\n', encoding='utf-8')
    msgs = ar.get_runtime('claude').parse_transcript_file(f)
    _no_leak([m.get('text', '') for m in msgs])


def test_transcript_notices_redact(dispensed, tmp_path):
    """Claude Code's own notices are read before parse_event; same masking."""
    from mc import agent_runtime as ar
    f = tmp_path / 'session.jsonl'
    f.write_text(json.dumps({'type': 'system', 'subtype': 'informational', 'level': 'notice',
                             'content': f'stopped at {SECRET}', 'timestamp': 't'}) + '\n',
                 encoding='utf-8')
    msgs = ar.get_runtime('claude').parse_transcript_file(f)
    assert [m['role'] for m in msgs] == ['notice']
    # A notice line turns brackets into parentheses, the marker's own too.
    assert msgs[0]['text'] == f"[stopped at ({MARKER[1:-1]})]"


def test_codex_and_qwen_history_redacts(dispensed, tmp_path):
    import mc.agent_runtime as ar
    codex = tmp_path / 'rollout.jsonl'
    codex.write_text(json.dumps({'type': 'response_item', 'payload': {
        'type': 'message', 'role': 'assistant',
        'content': [{'type': 'output_text', 'text': f'key {SECRET}'}]}}) + '\n', encoding='utf-8')
    qwen = tmp_path / 'qwen.jsonl'
    qwen.write_text(json.dumps({'provenance': 'assistant_output', 'message': {
        'parts': [{'text': f'key {SECRET}'}]}}) + '\n', encoding='utf-8')
    for rt, path in ((ar.CodexRuntime(), codex), (ar.QwenRuntime(), qwen)):
        turns = rt.extract_chat_turns_with_ts(path)
        assert len(turns) == 1, type(rt).__name__
        _no_leak([turns[0][1]])


# ── Scribe / Distiller → MEMORY.md, session log, skills ─────────────────────

def test_scribe_renderers_and_model_call_redact(dispensed, tmp_data_dir, monkeypatch):
    server = importlib.import_module('server')
    importlib.reload(server)
    import mc.memory as m

    rendered = m._scribe_render_lines([
        json.dumps({'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'content': f'output {SECRET}'}]}}),
        json.dumps({'type': 'assistant', 'message': {'content': [
            {'type': 'text', 'text': f'saw {SECRET}'}]}}),
    ])
    _no_leak([rendered])

    fallback = m._render_log_lines_as_transcript(
        [f'said {SECRET}', f'[tool: Bash] echo {SECRET}'])
    _no_leak([fallback])

    captured = {}

    def _transform(provider, **kwargs):
        captured.update(kwargs)
        return 'a summary'

    monkeypatch.setattr(m._agent_runtime, 'claude_oneshot_available', lambda: True)
    monkeypatch.setattr(m._agent_runtime, 'run_text_transform', _transform)
    assert m._scribe_call('haiku', f'instr {SECRET}', f'body {SECRET}') == 'a summary'
    _no_leak([captured['prompt'], captured['stdin_text']])
