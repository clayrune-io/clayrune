"""Claude Code's own notices (`system/informational`) as chat lines: one plain
line for a notice or warning, tagged or not. Live and from a transcript.

Shapes copied from runs of Claude Code 2.1.352 and 2.1.353; the texts are ours.
"""
import json

import pytest

from tests.test_background_task_wake import _Proc, ar  # noqa: F401

NOTICE = 'Opus 5.5\'s safeguards stopped the response above \u00b7 continuing once with that noted'
READERS = pytest.mark.parametrize('reader', ['_read_agent_stream', '_read_agent_stream_b'])


def _info(content=NOTICE, level='notice', **extra):
    return {'type': 'system', 'subtype': 'informational', 'content': content,
            'level': level, 'uuid': 'u-info', 'session_id': 'cc-sid', **extra}


HOOK = _info('A hook did not answer.', 'warning', tag='hook_no_verdict',
             hook_no_verdict={'hook_event': 'PreToolUse', 'tool_use_id': 't1', 'timed_out': True})
SETTINGS = _info('Some settings did not load or were skipped.', 'warning',
                 tag='settings_not_in_effect')


def _read(ar, reader, events):
    s = {'project_id': 'p-info', 'session_id': 's-info', 'status': 'running',
         'mode': 'B' if reader.endswith('_b') else 'A', 'provider': 'claude',
         'log_lines': [], 'task': 't', 'trigger_type': '',
         'last_output_time': 0.0, 'last_status_change_time': 0.0}
    proc = _Proc([json.dumps(e) for e in events], s, [])
    proc.returncode = 0
    s['proc'] = proc
    getattr(ar, reader)(proc, s)
    return [x for x in s['log_lines'] if not x.startswith('[exited') and not x.startswith('[process')]


@READERS
@pytest.mark.parametrize('level, want', [('notice', f'[{NOTICE}]'), ('warning', f'[Warning: {NOTICE}]')])
def test_live_notice_and_warning_get_one_line(ar, reader, level, want):
    assert _read(ar, reader, [_info(level=level)]) == [want]


@READERS
def test_live_lower_levels_empty_text_and_helpers_stay_out(ar, reader):
    none = _info()
    none.pop('level')
    assert _read(ar, reader, [_info(level='info'), _info(level='suggestion'), none,
                              _info(content=''), _info(content=None),
                              _info(parent_tool_use_id='toolu_1')]) == []


@READERS
def test_live_tagged_messages_are_shown_once(ar, reader):
    lines = _read(ar, reader, [HOOK, SETTINGS])
    assert lines == ['[Warning: A hook did not answer.]',
                     '[Warning: Some settings did not load or were skipped.]']


@READERS
def test_live_hook_messages_stay_out_but_warnings_and_lookalikes_show(ar, reader):
    says = 'UserPromptSubmit says: Load these tools now:\nUserPromptSubmit says: a,b'
    assert _read(ar, reader, [_info(says), _info('PreToolUse:Bash says: hello')]) == []
    assert _read(ar, reader, [_info('Stop says: it broke', 'warning'),
                              _info('The model says: hello')]) == [
        '[Warning: Stop says: it broke]', '[The model says: hello]']


def test_the_line_is_a_status_line_not_reply_text():
    from mc import cli_notice, reply_line_kind
    line = cli_notice.plain_line(_info('see [docs](x)\n\nand [this'))
    assert line == '[see (docs)(x) and (this]'
    assert reply_line_kind.is_status_line(line)


def test_reloaded_chat_has_each_message_once(ar, tmp_path, monkeypatch):
    recs = [
        {'type': 'user', 'uuid': 'a', 'message': {'role': 'user', 'content': 'Please check.'}},
        _info(), HOOK, SETTINGS, _info('low', 'info'), _info('helper', isSidechain=True),
        {'type': 'assistant', 'uuid': 'b', 'message': {'role': 'assistant', 'content': [
            {'type': 'text', 'text': 'The word "informational" in an answer.'}]}}]
    f = tmp_path / 'c.jsonl'
    f.write_text('\n'.join(json.dumps(dict(r, timestamp='2026-01-01T10:00:00.000Z'))
                           for r in recs), encoding='utf-8')
    monkeypatch.setattr(ar, '_find_transcript_file', lambda *a, **k: f)
    lines, ts = ar._transcript_buffer_lines_and_ts('x', 'c', 'Ron')
    assert len(lines) == len(ts) == 5, lines
    assert lines[0].strip() == '> Ron: Please check.'
    assert lines[1] == f'[{NOTICE}]'
    assert lines[2] == '[Warning: A hook did not answer.]'
    assert lines[3].startswith('[Warning: Some settings did not load')
    assert lines[4] == 'The word "informational" in an answer.'
