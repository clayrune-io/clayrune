"""Clayrune's own Claude text calls report their tokens (dac7c0e5)."""
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mc import agent_runtime as ar
from mc import claude_text_result as ctr
from mc import run_ledger

USAGE = {'input_tokens': 2, 'cache_creation_input_tokens': 642,
         'cache_read_input_tokens': 2438, 'output_tokens': 6}


def _reply(**over):
    return json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False,
                       'result': 'é a\nb', 'usage': USAGE, 'total_cost_usd': 0.0002,
                       'credential_expires_at': '2027-01-07', **over}) + '\n'


def test_answer_and_usage():
    got = ctr.parse(_reply())
    assert (got.text, got.usage, got.cost_usd, got.error) == ('é a\nb', USAGE, 0.0002, '')


def test_answer_after_a_stray_line():
    assert ctr.parse('a warning\n' + _reply()).text == 'é a\nb'


@pytest.mark.parametrize('raw', ['plain answer', '{"headline": "x"}', '{broken', '', None,
                                 '{"type": "other", "result": "x"}'])
def test_anything_else_is_the_answer_itself(raw):
    got = ctr.parse(raw)
    assert (got.text, got.usage, got.error) == (raw or '', None, '')


@pytest.mark.parametrize('over,said', [
    ({'is_error': True, 'result': 'Not logged in'}, 'Not logged in'),
    ({'result': None, 'subtype': 'error_max_turns'}, 'error_max_turns'),
    ({'result': None, 'is_error': True, 'errors': ['usage limit']}, 'usage limit'),
])
def test_errors_keep_the_cli_words_and_the_usage(over, said):
    got = ctr.parse(_reply(**over))
    assert (got.error, got.usage) == (said, USAGE)


def _oneshot(stdout, returncode=0, seen=None):
    def run(cmd, **kw):
        if seen is not None:
            seen.append(cmd)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr='')
    rt = ar.ClaudeRuntime()
    with patch('mc.transform_process_deadline.run', side_effect=run):
        return rt, rt.oneshot(prompt='x', model='haiku')


def test_oneshot_asks_for_json_and_returns_only_the_answer():
    seen = []
    _, result = _oneshot(_reply(), seen=seen)
    assert seen[0][seen[0].index('--output-format') + 1] == 'json'
    assert (result.text, result.usage) == ('é a\nb', USAGE)


def test_oneshot_failure_says_the_cli_words_not_the_json():
    rt, result = _oneshot(_reply(is_error=True, result='Not logged in'), returncode=1)
    assert result is None
    assert rt.last_error == 'rc=1: Not logged in'


@pytest.fixture
def ended(monkeypatch, tmp_path):
    rows = []
    monkeypatch.setattr(run_ledger, 'enabled', lambda: True)
    monkeypatch.setattr(run_ledger, '_watching', lambda: False)
    monkeypatch.setattr('mc.run_ledger_spawn_watch.install', lambda: None)
    monkeypatch.setattr(run_ledger, '_write',
                        lambda op, *a: rows.append(a[1]) if op == 'end' else None)
    return rows


@pytest.mark.parametrize('stdout,rc,status', [
    (_reply(), 0, 'ok'), (_reply(is_error=True, result='limit'), 1, 'failed')])
def test_the_ledger_row_gets_the_tokens(ended, stdout, rc, status):
    _oneshot(stdout, rc)
    assert [(r['status'], r['tokens_in'], r['tokens_out']) for r in ended] == [(status, 3082, 6)]


def test_a_streamed_answer_reports_its_tokens(ended):
    class Fake:
        name = 'claude'

        def stream_text(self):
            yield 'a'
            yield 'b'
            return USAGE
    run_ledger.trace_engine(Fake)
    assert list(Fake().stream_text()) == ['a', 'b']
    assert (ended[0]['tokens_in'], ended[0]['tokens_out']) == (3082, 6)
