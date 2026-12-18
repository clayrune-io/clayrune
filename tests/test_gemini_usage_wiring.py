"""W4 item 4: usage/token figures for Gemini.

`GeminiRuntime.parse_event`'s TURN_END branch always read real token counts
off the `result` event's `stats` object (live-confirmed shape:
`{"total_tokens":N,"input_tokens":N,"output_tokens":N,...}`, same fixture
family as tests/fixtures/gemini_live_stream_2026-09-18.jsonl) — but
`_read_stream` never stored that payload anywhere, so `session['usage']`
stayed unset and `capabilities().emits_usage` was `False`: an honest
description of this bug, not of the CLI. Live-verified after the fix (real
`GeminiRuntime().dispatch()`): `session['usage']` populated with
`total_tokens`/`input_tokens`/`output_tokens` matching the CLI's own report.
"""
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc.agent_runtime import GeminiRuntime, SessionHandle  # noqa: E402


class _FakeProc:
    def __init__(self, lines, rc=0, pid=424242):
        self.stdout = iter(lines)
        self._rc = rc
        self.pid = pid

    def wait(self):
        return self._rc

    def poll(self):
        return self._rc


def _drive(lines, **session_fields):
    proc = _FakeProc(lines, rc=0)
    session = {'log_lines': [], 'proc': proc, **session_fields}
    handle = SessionHandle(
        mc_session_id='sid-1', provider='gemini', mode='A',
        project_path='/p', project_id='proj1', session_dict=session,
        meta={'callbacks': {}},
    )
    GeminiRuntime()._read_stream(proc, handle)
    return session


def test_gemini_reader_signals_inbox_after_turn_without_exit_callback(tmp_path, monkeypatch):
    from mc import delegation_pull
    from mc.delegation_delivery import DeliveryStore
    from mc.delegation_wake import UNSETTLED_STDIN_BLOCK

    store = DeliveryStore(tmp_path / 'delivery.sqlite3')
    turns = delegation_pull.TurnEnds()
    monkeypatch.setattr(delegation_pull, '_turn_ends', turns)
    event = 'job:exit'
    payload = {'message': '[background job finished] Job output'}
    store.enqueue(event, 'proj1', 'sid-1', payload)
    store.accept(event, 'proj1', 'sid-1', payload)
    claim = store.claim_inbox()
    store.finish_inbox(event, claim['fence_token'], UNSETTLED_STDIN_BLOCK, state='blocked')

    session = _drive([
        json.dumps({'type': 'init', 'session_id': 'native-gemini'}),
        json.dumps({'type': 'message', 'role': 'assistant', 'content': 'Turn finished.'}),
        json.dumps({'type': 'result', 'status': 'success'}),
    ], session_id='sid-1', project_id='proj1', provider='gemini', status='running')
    ended = turns.wait(0)
    assert session['status'] == 'completed'
    assert ended is not None
    assert ended.claim(store, {'sid-1': session})['event_id'] == event


def test_gemini_chat_scan_skips_a_file_removed_during_read(tmp_path, monkeypatch):
    from mc.agent_runtime import gemini_chat_files

    chat_dir = tmp_path / '.gemini' / 'tmp' / 'project' / 'chats'
    chat_dir.mkdir(parents=True)
    native = 'abcd1234-sid'
    stale = chat_dir / 'session-1-abcd1234.jsonl'
    remaining = chat_dir / 'session-2-abcd1234.jsonl'
    for file in (stale, remaining):
        file.write_text(json.dumps({'sessionId': native}) + '\n', encoding='utf-8')

    stat = Path.stat

    def fail_if_stale(path, *args, **kwargs):
        if path == stale:
            raise FileNotFoundError(path)
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'stat', fail_if_stale)
    assert gemini_chat_files(native, home=str(tmp_path)) == [remaining]


class TestGeminiUsageWiring:
    def test_turn_end_stores_usage_on_the_session(self):
        stats = {'total_tokens': 34302, 'input_tokens': 34295, 'output_tokens': 7}
        lines = [
            json.dumps({'type': 'init', 'session_id': 's1'}) + '\n',
            json.dumps({'type': 'message', 'role': 'assistant',
                       'content': 'hi', 'delta': True}) + '\n',
            json.dumps({'type': 'result', 'status': 'success', 'stats': stats}) + '\n',
        ]
        session = _drive(lines)
        assert session.get('usage') == stats

    def test_capabilities_emits_usage_is_true(self):
        caps = GeminiRuntime().capabilities()
        assert caps.emits_usage is True
        # Unaffected by this fix — the CLI genuinely never emits either.
        assert caps.emits_cost is False
        assert caps.emits_num_turns is False

    def test_no_result_event_leaves_usage_unset_not_zeroed(self):
        """'unknown stays unknown' — a turn that errors before any `result`
        event must not report a fabricated zero-usage figure."""
        lines = [
            json.dumps({'type': 'init', 'session_id': 's1'}) + '\n',
            json.dumps({'type': 'message', 'role': 'assistant',
                       'content': 'partial', 'delta': True}) + '\n',
        ]
        session = _drive(lines)
        assert 'usage' not in session
