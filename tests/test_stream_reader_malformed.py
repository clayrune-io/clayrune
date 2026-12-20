"""Regression: malformed stream-json must not crash `_read_agent_stream*`.

A user on Windows hit `[stream error: 'str' object has no attribute 'get']`
mid-session. Root cause: the inline readers in server.py lacked the
isinstance guards that agent_runtime.py's parse_event already has, so a
non-dict JSON envelope (or a string-valued `message`/`content`/`input`
field) crashed at the first `.get()` call and killed the reader thread.

Each case below is a single stdout line that previously tripped the crash.
The fix routes non-dict envelopes through the existing JSONDecodeError
branch and skips malformed sub-structures defensively.
"""
from __future__ import annotations

import importlib
import io
import json

import pytest


class _FakeProc:
    """Minimum surface the readers touch: stdout iter, pid, wait()."""

    def __init__(self, lines):
        self.stdout = io.StringIO('\n'.join(lines) + '\n')
        self.pid = -1  # _unregister_process is a no-op for unknown pids
        self._rc = 0

    def wait(self):
        return self._rc

    def kill(self):
        pass


def _new_session(project_id: str) -> dict:
    return {
        'project_id': project_id,
        'status': 'running',
        'log_lines': [],
        'last_output_time': 0.0,
        'last_status_change_time': 0.0,
        'provider': 'claude',
    }


def _crashed(session: dict) -> bool:
    return any(
        isinstance(ln, str) and "[stream error:" in ln
        for ln in session['log_lines']
    )


MALFORMED_LINES = [
    # 1. bare JSON string — json.loads returns a str
    '"some quoted error blob"',
    # 2. bare JSON number / null / bool / list
    '123',
    'null',
    'true',
    '[1, 2, 3]',
    # 3. assistant with string-valued `message` field
    '{"type": "assistant", "message": "oops not a dict"}',
    # 4. assistant.message.content is a string instead of a list of blocks
    '{"type": "assistant", "message": {"content": "hello"}}',
    # 5. content list with non-dict entries (just strings)
    '{"type": "assistant", "message": {"content": ["plain", "strings"]}}',
    # 6. tool_use with non-dict input
    '{"type": "assistant", "message": {"content": ['
    '{"type": "tool_use", "name": "Bash", "input": "not a dict"}]}}',
]

WELL_FORMED_LINES = [
    '{"type": "assistant", "message": {"content": ['
    '{"type": "text", "text": "hello world"}]}}',
    '{"type": "result", "session_id": "abc", "num_turns": 1}',
]


def test_mode_a_reader_survives_malformed_envelopes(tmp_data_dir):
    server = importlib.import_module("server")
    importlib.reload(server)

    session = _new_session('p-mode-a')
    proc = _FakeProc(MALFORMED_LINES + WELL_FORMED_LINES)
    session['proc'] = proc

    server._read_agent_stream(proc, session)

    assert not _crashed(session), (
        "reader emitted [stream error: ...]; log_lines: "
        + repr(session['log_lines'])
    )
    # Well-formed text block was still captured.
    assert any('hello world' in ln for ln in session['log_lines'])


def test_mode_b_reader_survives_malformed_envelopes(tmp_data_dir):
    server = importlib.import_module("server")
    importlib.reload(server)

    session = _new_session('p-mode-b')
    proc = _FakeProc(MALFORMED_LINES + WELL_FORMED_LINES)
    session['proc'] = proc

    server._read_agent_stream_b(proc, session)

    assert not _crashed(session), (
        "reader emitted [stream error: ...]; log_lines: "
        + repr(session['log_lines'])
    )
    assert any('hello world' in ln for ln in session['log_lines'])


_SIGNIN_WARNINGS = [
    ("Warning: this sign-in may have ended between 2026-12-30 and 2027-01-01. "
     "If requests are refused, run claude auth login, or use claude setup-token "
     "for unattended jobs."),
    ("Warning: this sign-in can end at any time from now until 2026-12-06. "
     "Renewing it does not move that date. Run claude auth login now, "
     "or use claude setup-token for unattended jobs."),
    ("Warning: this sign-in ends between 2026-12-30 and 2027-01-01 (in 9 day(s) "
     "at the earliest). Renewing it does not move those dates. Run claude auth "
     "login now, or use claude setup-token for unattended jobs."),
]


@pytest.mark.parametrize("warning", _SIGNIN_WARNINGS)
@pytest.mark.parametrize("reader", ["_read_agent_stream", "_read_agent_stream_b"])
def test_signin_warning_before_init_is_diagnostic(reader, warning, tmp_data_dir, monkeypatch):
    from mc import agent_runtime, claude_signin_advisory
    server = importlib.reload(importlib.import_module("server"))
    diagnostics = []
    monkeypatch.setattr(claude_signin_advisory, "_log", diagnostics.append)
    init = json.dumps({"type": "system", "subtype": "init", "session_id": "abc"})
    session = _new_session("p-signin-advisory")
    # Only init carries the ID, so a later result cannot mask a skipped init.
    result = json.dumps({"type": "result", "num_turns": 1})
    proc = _FakeProc([warning, init, WELL_FORMED_LINES[0], result])
    session['proc'] = proc
    getattr(server, reader)(proc, session)
    assert diagnostics == [f"[claude warning] {warning}"]
    assert session['claude_session_id'] == "abc"
    assert session['num_turns'] == 1
    assert all(warning not in line for line in session['log_lines'])
    assert agent_runtime._collect_trailing_reply_text(session['log_lines']) == "hello world"
