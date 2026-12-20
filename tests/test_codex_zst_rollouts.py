"""Compressed Codex rollouts (`rollout-*.jsonl.zst`) read the same as plain ones.

codex-cli compresses rollouts in place (openai/codex#54008, merged 2026-10-14).
Measured 2026-10-24 on codex-cli 0.164.0: 1024 of 1082 rollouts on Ron's box
were `.jsonl.zst`, and Clayrune, which globbed only `*.jsonl`, listed 17 of 254
Codex conversations for the mission-control project. Each test below writes the
same rollout twice, plain and compressed, and checks every reader returns the
same answer for both.
"""
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import agent_runtime as ar  # noqa: E402

THREAD = '019a0000-1111-7222-8333-444455556666'


def _zstd_compress(data: bytes) -> bytes:
    try:
        from compression import zstd  # type: ignore[import-not-found]
        return zstd.compress(data)
    except ImportError:
        import zstandard  # type: ignore[import-not-found]
        return zstandard.ZstdCompressor().compress(data)


def _rollout_lines(cwd: str):
    def msg(role, text):
        return {'type': 'response_item', 'payload': {
            'type': 'message', 'role': role,
            'content': [{'type': 'input_text' if role == 'user' else 'output_text',
                         'text': text}]}}

    def tokens(last, total):
        return {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
            'last_token_usage': {'input_tokens': last},
            'total_token_usage': {'input_tokens': total}}}}

    return [
        {'type': 'session_meta', 'payload': {'id': THREAD, 'cwd': cwd}},
        msg('user', 'first question about the build'),
        msg('assistant', 'Here is the answer.'),
        tokens(1200, 1200),
        msg('user', 'second question'),
        msg('assistant', 'Second answer.'),
        tokens(2500, 3700),
    ]


def _write(home: Path, cwd: str, *, compressed: bool) -> Path:
    day = home / '2026' / '10' / '10'
    day.mkdir(parents=True, exist_ok=True)
    body = ''.join(json.dumps(r) + '\n' for r in _rollout_lines(cwd)).encode('utf-8')
    name = f'rollout-2026-10-10T10-00-00-{THREAD}.jsonl'
    if compressed:
        f = day / (name + '.zst')
        f.write_bytes(_zstd_compress(body))
    else:
        f = day / name
        f.write_bytes(body)
    return f


@pytest.fixture()
def codex_home(tmp_path, monkeypatch):
    home = tmp_path / 'codex_sessions'
    home.mkdir()
    monkeypatch.setattr(ar, '_CODEX_HOME', home)
    ar._CODEX_META_CACHE.clear()
    ar._CODEX_ROW_CACHE.clear()
    yield home
    ar._CODEX_META_CACHE.clear()
    ar._CODEX_ROW_CACHE.clear()


def _results(home: Path, project: Path, *, compressed: bool):
    """Every reader's answer for one rollout, written plain or compressed."""
    for f in list(home.rglob('rollout-*')):
        f.unlink()
    ar._CODEX_META_CACHE.clear()
    ar._CODEX_ROW_CACHE.clear()
    f = _write(home, str(project), compressed=compressed)
    rt = ar.CodexRuntime()
    rows = rt.list_sessions(str(project), limit=10)
    # mtime and size describe the file on disk, which differs by design.
    rows = [{k: v for k, v in r.items() if k not in ('mtime', 'size')} for r in rows]
    path = rt.transcript_path(str(project), THREAD)
    return {
        'file': f,
        'rows': rows,
        'path': path,
        'ctx': ar.codex_turn_context_tokens(path, {'input_tokens': 3700}, delay=0),
        'ctx_fallback': ar.codex_turn_context_tokens(path, None, delay=0),
        'scribe': rt.render_transcript_for_scribe(path) if path else None,
    }


def test_every_reader_agrees_for_plain_and_compressed(codex_home, tmp_path):
    project = tmp_path / 'project'
    project.mkdir()
    plain = _results(codex_home, project, compressed=False)
    zst = _results(codex_home, project, compressed=True)

    assert plain['rows'] and plain['rows'][0]['turns'] == 2
    assert zst['rows'] == plain['rows']
    assert plain['path'] == plain['file']
    assert zst['path'] == zst['file'] and zst['path'].name.endswith('.jsonl.zst')
    assert plain['ctx'] == 2500 and zst['ctx'] == 2500
    assert zst['ctx_fallback'] == plain['ctx_fallback'] == 2500
    assert plain['scribe'] and 'first question about the build' in plain['scribe']
    assert zst['scribe'] == plain['scribe']


def test_plain_file_wins_when_both_forms_exist(codex_home, tmp_path):
    """Mid-compression both files can exist for one thread: count it once and
    read the plain one."""
    project = tmp_path / 'project'
    project.mkdir()
    zst = _write(codex_home, str(project), compressed=True)
    plain = _write(codex_home, str(project), compressed=False)
    assert zst.exists() and plain.exists()

    assert sorted(ar._codex_rollout_files()) == [plain]
    rt = ar.CodexRuntime()
    assert len(rt.list_sessions(str(project), limit=10)) == 1
    assert rt.transcript_path(str(project), THREAD) == plain


def test_rollout_tail_reads_decompressed_bytes(codex_home, tmp_path):
    plain = _write(codex_home, str(tmp_path), compressed=False)
    want = plain.read_bytes()
    plain.unlink()
    zst = _write(codex_home, str(tmp_path), compressed=True)
    assert ar.read_codex_rollout_bytes(zst) == want
    assert ar.read_codex_rollout_tail(zst, 40) == want[-40:]
    assert ar.read_codex_rollout_tail(zst, 10 ** 9) == want


def test_usage_gauge_picks_newest_rollout_of_either_kind(codex_home, monkeypatch):
    """The newest rollout is compressed: the gauge must still read it."""
    import os
    import server  # noqa: F401  (registers blueprints)
    from mc.blueprints import system_routes as sr

    def gauge_line(pct):
        return json.dumps({'type': 'event_msg', 'payload': {
            'type': 'token_count', 'info': {'total_token_usage': {'total_tokens': 1}},
            'rate_limits': {'primary': {'used_percent': pct, 'window_minutes': 10080,
                                        'resets_at': 4102444800},
                            'secondary': None}}}) + '\n'

    day = codex_home / '2026' / '10' / '24'
    day.mkdir(parents=True)
    old = day / 'rollout-2026-10-24T01-00-00-aaaa.jsonl'
    old.write_text(gauge_line(10.0), encoding='utf-8')
    new = day / 'rollout-2026-10-24T02-00-00-bbbb.jsonl.zst'
    new.write_bytes(_zstd_compress(gauge_line(63.0).encode('utf-8')))
    os.utime(old, (1_000_000_000, 1_000_000_000))

    sr._codex_usage_cache['ts'] = 0.0
    sr._codex_usage_cache['data'] = None
    try:
        result = sr._fetch_codex_weekly_usage()
    finally:
        sr._codex_usage_cache['ts'] = 0.0
        sr._codex_usage_cache['data'] = None
    assert result is not None and result['utilization'] == 63.0
