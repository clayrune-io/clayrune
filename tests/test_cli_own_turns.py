"""User-role turns Claude Code wrote itself (`isMeta: true`) are not the user's
words: not after a reload, not in a handoff, not as a chat label.

Record shapes copied from transcripts of Claude Code 2.1.337 to 2.1.353; every
text is made up.
"""
import json
import os

import pytest

from tests.test_background_task_wake import ar  # noqa: F401

SID = '11111111-2222-4333-8444-555555555555'


def _user(text, as_list=False, **extra):
    content = [{'type': 'text', 'text': text}] if as_list else text
    return {'type': 'user', 'message': {'role': 'user', 'content': content}, **extra}


def _meta(text, as_list=False, **extra):
    return _user(text, as_list, isMeta=True, **extra)


def _answer(text):
    return {'type': 'assistant', 'message': {'role': 'assistant', 'content': [
        {'type': 'text', 'text': text}]}}


SILENT = [
    _meta('[Image: original 3000x2000, displayed at 2400x1600. Multiply by 1.25.]', True),
    _meta('Base directory for this skill: C:\\skills\\x\n\n# A skill\n' + 'words ' * 900, True,
          sourceToolUseID='toolu_1'),
    _meta('Your response above was cut off mid-stream. Resume directly.'),
    _meta('Your response above was stopped by a safety classifier.'),
    _meta('Continue from where you left off.'),
    _meta('<local-command-caveat>The command below was run directly.</local-command-caveat>'),
]
WAKE = _meta('Check [smoke] results for the final report', wakeupSource='loop_wakeup',
             turnOrigin='scheduled', promptSource='system')
PEER = _meta('Another Claude session sent a message:\n<cross-session-message from="x">\nHello.\n'
             '</cross-session-message>\n\nThis came from another Claude session.',
             origin={'kind': 'peer', 'name': 'x', 'body': 'Hello.'}, turnOrigin='peer')
STOP = _meta('Stop hook feedback:\nBREVITY RULE VIOLATED: too long.')


@pytest.fixture
def chat(ar, tmp_path, monkeypatch):
    def write(*recs):
        f = tmp_path / f'{SID}.jsonl'
        f.write_text('\n'.join(
            json.dumps(dict(r, uuid=f'u{i}', timestamp=f'2026-01-01T10:00:{i:02d}.000Z'))
            for i, r in enumerate(recs)), encoding='utf-8')
        monkeypatch.setattr(ar, '_find_transcript_file', lambda *a, **k: f)
        from mc import agent_runtime
        monkeypatch.setattr(agent_runtime.get_runtime('claude'), 'transcript_path',
                            lambda *a, **k: f)
        return f
    return write


def _shown(ar):
    lines, ts = ar._transcript_buffer_lines_and_ts('x', SID, 'Ron')
    assert len(lines) == len(ts)
    return [x.strip() for x in lines]


@pytest.mark.parametrize('rec', SILENT, ids=['image', 'skill', 'cut-off', 'stopped',
                                             'continue', 'command-note'])
def test_own_turn_is_neither_shown_nor_handed_over(ar, chat, rec):
    chat(_user('Please look.'), _answer('Looking.'), rec, _answer('Done.'))
    assert _shown(ar) == ['> Ron: Please look.', 'Looking.', 'Done.']
    context, meta = ar._build_handoff_context('x', 'claude', SID)
    assert meta['total_turns'] == 3
    assert context.count('User: ') == 1 and 'User: Please look.' in context


def test_a_turn_that_started_work_leaves_a_neutral_line(ar, chat):
    from mc import reply_line_kind
    chat(_user('Go.'), _answer('Waiting.'), WAKE, _answer('It passed.'), PEER, _answer('Hi.'))
    lines = _shown(ar)
    assert lines == ['> Ron: Go.', 'Waiting.',
                     '[The agent woke itself up: Check (smoke) results for the final report]',
                     'It passed.', '[Message from another Claude session: Hello.]', 'Hi.']
    assert all(reply_line_kind.is_status_line(x) for x in (lines[2], lines[4]))
    context, _ = ar._build_handoff_context('x', 'claude', SID)
    assert context.count('User: ') == 1


def test_what_must_stay(ar, chat):
    """Real turns, also ones that quote such a text; the Stop-hook marker; a
    reminder block that shares a turn with real words."""
    chat(_user('Your response above was cut off, why?'), _answer('Draft.'), STOP, _answer('Short.'),
         _meta('<system-reminder>\nnote\n</system-reminder>'),
         _user('<system-reminder>\nnote\n</system-reminder>\nAnd this?'), _answer('Yes.'))
    assert _shown(ar) == ['> Ron: Your response above was cut off, why?', 'Draft.',
                          '[stop-hook-redo:length]', 'Short.', '> Ron: And this?', 'Yes.']


def test_chat_label_and_lineage_tail_skip_own_turns(ar, chat):
    from mc import agent_runtime
    f = chat(SILENT[0], _user('The real question'), _answer('Reply.'), SILENT[2])
    st = os.stat(f)
    row = agent_runtime.ClaudeRuntime()._session_row(f, st.st_mtime, st.st_size)
    assert row['first_user'] == row['last_user'] == 'The real question'
    # Must match what _build_handoff_context put last, or a rolled chat is not linked.
    context, _ = ar._build_handoff_context('x', 'claude', SID)
    assert 'Assistant: Reply.\n\n=== End' in context
    assert row['last_turn_tail'] == agent_runtime.lineage_tail('Assistant: Reply.')
