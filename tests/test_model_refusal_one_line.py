"""One chat line for one stopped message, when no second model takes over.

After `model_refusal_no_fallback` Claude Code also writes an assistant message
of its own ("API Error: ... safeguards flagged this message ..."), and both
repeat on every retry. Shapes from runs of Claude Code 2.1.352/353 against a
stand-in API; the texts are ours.
"""
import json
import time

import pytest

from tests.test_background_task_wake import ar  # noqa: F401
from mc import model_refusal
from tests.test_model_refusal_fallback import FROM, READERS, STREAM, _read, _StreamProc

STOP = ("[Claude's safeguard stopped Opus 5.5 (category: cyber). No other model "
        "took over. Rephrase the message, or choose another model.]")
COPY = "API Error: Opus 5.5's safeguards flagged this message (https://x.test).\n\nTry again."


def _text(text, uid, model=FROM, **extra):
    return {'type': 'assistant', 'uuid': uid, 'parent_tool_use_id': None, 'session_id': 'cc',
            'message': {'role': 'assistant', 'model': model,
                        'content': [{'type': 'text', 'text': text}]}, **extra}


def _stop(n, asked='u-ask'):
    return {'type': 'system', 'subtype': 'model_refusal_no_fallback', 'original_model': FROM,
            'api_refusal_category': 'cyber', 'refused_user_message_uuid': asked,
            'content': '', 'uuid': f'stop-{n}', 'session_id': 'cc'}


def _copy(n):
    return _text(COPY, f'copy-{n}', '<synthetic>', is_api_error_message=True,
                 refused_message_id=f'msg_{n}', error='invalid_request')


def _live(ar, reader, events):
    return _read(ar, reader, [STREAM[0], *(json.dumps(e) for e in events)])


def _told(s):
    return [x for x in s['log_lines'] if 'safeguard' in x or 'no reply' in x]


@READERS
def test_live_retries_give_one_line(ar, reader):
    s = _live(ar, reader, [_stop(1), _copy(1), _text('Second try.', 'a2'), _stop(2), _copy(2)])
    assert _told(s) == [STOP]
    assert 'Second try.' in s['log_lines']


@READERS
def test_live_a_turn_with_only_a_stop_is_not_called_empty(ar, reader):
    s = _live(ar, reader, [_stop(1), _copy(1), {'type': 'result', 'subtype': 'success',
                                                'is_error': True, 'num_turns': 2, 'result': COPY}])
    assert _told(s) == [STOP]
    assert model_refusal.stopped_reply(s) == STOP


# A `-r` of a chat that is gone: this one record, no init before it (2.1.353).
GONE = {'type': 'result', 'subtype': 'error_during_execution', 'is_error': True, 'num_turns': 0,
        'session_id': 'cc', 'errors': ['No conversation found with session ID: cc']}


def _second_process(ar, reader, s, events, rc, **extra):
    s.update(status='running', _resume_id='cc', _dispatch_time=time.time(), **extra)
    for k in ('_completion_logged', '_notify_session_sent'):
        s.pop(k, None)
    proc = _StreamProc([json.dumps(e) for e in events], s, [])
    proc.returncode = rc
    s['proc'] = proc
    getattr(ar, reader)(proc, s)


@READERS
def test_live_a_dead_resume_after_a_stopped_turn_is_still_a_dead_resume(ar, reader, monkeypatch):
    restarts, replies = [], []
    monkeypatch.setattr(ar, '_auto_recover_failed_resume', lambda *a, **k: restarts.append(1))
    end = {'type': 'result', 'subtype': 'success', 'is_error': True, 'num_turns': 2, 'result': COPY}
    s = _live(ar, reader, [_stop(1), _copy(1), end])
    assert restarts == [] and model_refusal.stopped_reply(s) == STOP
    real = ar._log_agent_completion
    monkeypatch.setattr(ar, '_log_agent_completion',
                        lambda x: (replies.append(model_refusal.stopped_reply(x)), real(x))[1])
    _second_process(ar, reader, s, [GONE], 1)
    assert restarts == [1]
    assert s['status'] == 'error'
    assert replies and set(replies) == {''}     # the old stop is not this run's reply


@READERS
def test_live_an_adopted_process_keeps_its_stop(ar, reader):
    """Clayrune restarted between the stop and the end of the turn."""
    s = _live(ar, reader, [_stop(1), _copy(1)])
    end = {'type': 'result', 'subtype': 'success', 'is_error': True, 'num_turns': 2, 'result': COPY}
    _second_process(ar, reader, s, [end], 0, _adopt_skip_drain=True)
    assert model_refusal.stopped_reply(s) == STOP
    assert '_adopt_skip_drain' not in s         # spent: the next process is a new one


@READERS
def test_live_next_message_gets_its_own_line(ar, reader):
    end = {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': ''}
    s = _live(ar, reader, [_stop(1), _copy(1), end, json.loads(STREAM[0]),
                           _stop(2, 'u-ask-2'), _copy(2)])
    assert _told(s) == [STOP, STOP]


@READERS
def test_live_copy_without_the_event_stays(ar, reader):
    """Nothing else tells the user about it then."""
    assert COPY in _live(ar, reader, [_copy(1)])['log_lines']


@READERS
def test_live_other_api_errors_stay(ar, reader):
    other = _text('API Error: 529 Overloaded', 'x', '<synthetic>', is_api_error_message=True)
    assert 'API Error: 529 Overloaded' in _live(ar, reader, [_stop(1), _copy(1), other])['log_lines']


@READERS
def test_spawner_gets_the_stop_not_the_text_before_it(ar, reader):
    s = _live(ar, reader, [_text('Half an answer.', 'a1'), _stop(1), _copy(1)])
    assert ar._last_reply_text(s) == STOP
    s = _live(ar, reader, [_stop(1), _copy(1), _text('It worked.', 'a2')])
    assert ar._last_reply_text(s) == 'It worked.'


def _transcript(tmp_path, recs):
    """The transcript uses camelCase for the same fields."""
    names = {'original_model': 'originalModel', 'api_refusal_category': 'apiRefusalCategory',
             'refused_user_message_uuid': 'refusedUserMessageUuid',
             'is_api_error_message': 'isApiErrorMessage', 'refused_message_id': 'refusedMessageId'}
    path = tmp_path / 'cc.jsonl'
    path.write_text('\n'.join(json.dumps({names.get(k, k): v for k, v in r.items()})
                              for r in recs), encoding='utf-8')
    return path


def _user(text):
    return {'type': 'user', 'uuid': text, 'message': {'role': 'user', 'content': text}}


def test_reloaded_chat_has_one_line_per_stopped_message(ar, tmp_path, monkeypatch):
    path = _transcript(tmp_path, [
        _user('one'), _stop(1), _copy(1), _text('Second try.', 'a2'), _stop(2), _copy(2),
        _user('two'), _stop(3, 'u-2'), _copy(3),
        _user('three'), _copy(4)])
    monkeypatch.setattr(ar, '_find_transcript_file', lambda *a, **k: path)
    lines, ts = ar._transcript_buffer_lines_and_ts('x', 'cc', 'Ron')
    assert len(ts) == len(lines)
    assert [x.strip() for x in lines] == [
        '> Ron: one', STOP, 'Second try.', '> Ron: two', STOP, '> Ron: three', COPY]
