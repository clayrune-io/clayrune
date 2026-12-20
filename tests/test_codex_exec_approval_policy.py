"""codex-cli 0.174.0 (openai/codex PR #63515): `codex exec` honors the
configured approval policy instead of forcing `never`. Unattended argv must
pin `approval_policy="never"` on both the fresh and resume branches, and the
warning block 0.174 prints otherwise must parse as WARN, never reply text.
Warning lines captured verbatim from codex 0.174.0 on 2026-12-04."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mc.agent_runtime as agent_runtime_mod  # noqa: E402
from mc import codex_run_error  # noqa: E402
from mc.agent_runtime import EventType  # noqa: E402

WARNING_BLOCK = [
    "WARNING: This thread is configured to ask a human for approval. `codex exec` runs non-interactively and immediately rejects approval requests it receives.",
    "- To review requests yourself, run this turn from the TUI.",
    "- To change the thread's saved reviewer, pass `--config 'approvals_reviewer=\"auto_review\"'` to `codex exec resume`.",
    "- To disable approval prompts for this and future turns, pass `--config 'approval_policy=\"never\"'` to `codex exec resume`.",
]


def _rt():
    rt = agent_runtime_mod.CodexRuntime()
    rt._bin_cache = 'codex'
    return rt


def _has_policy(cmd):
    return any(a == '-c' and b == 'approval_policy="never"'
               for a, b in zip(cmd, cmd[1:]))


@pytest.mark.parametrize('kwargs', [{}, {'resume_id': 'last'}, {'resume_id': 'tid-123'}])
def test_unattended_argv_pins_approval_never(kwargs):
    cmd = _rt().build_command(unattended_sandbox=True, **kwargs)
    assert _has_policy(cmd), cmd
    assert '--dangerously-bypass-approvals-and-sandbox' not in cmd


@pytest.mark.parametrize('kwargs', [{}, {'resume_id': 'tid-123'}])
def test_manual_argv_unchanged(kwargs):
    cmd = _rt().build_command(unattended_sandbox=False, **kwargs)
    assert '--dangerously-bypass-approvals-and-sandbox' in cmd
    assert not _has_policy(cmd)


@pytest.mark.parametrize('line', WARNING_BLOCK)
def test_warning_block_parses_as_warn(line):
    ev = _rt().parse_event(line + '\n', 'mc-1')
    assert ev is not None
    assert ev.type == EventType.WARN, (line, ev.type)
    assert ev.payload['text'] == line


@pytest.mark.parametrize('line', [
    '- To run the tests, use pytest.',
    '- To review the change, open the diff.',
    'WARNING: disk is almost full',
    'This thread is configured to ask a human for approval',  # no WARNING: prefix
])
def test_ordinary_reply_lines_stay_reply_text(line):
    assert not codex_run_error.is_exec_approval_warning(line)
    ev = _rt().parse_event(line + '\n', 'mc-1')
    assert ev.type == EventType.ASSISTANT_TEXT
