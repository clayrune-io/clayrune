import importlib.util
import json
import sys
from contextlib import contextmanager
from itertools import count
from pathlib import Path
from unittest.mock import patch

import pytest

from mc import desk_peer_fence_verified as verified


@pytest.fixture
def canary(monkeypatch, tmp_path):
    tools = Path(__file__).resolve().parents[1] / 'tools'
    monkeypatch.syspath_prepend(str(tools))
    spec = importlib.util.spec_from_file_location('desk_peer_fence_canary', tools / 'desk-peer-fence-canary.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(verified, 'path', lambda: tmp_path / verified.FILENAME)
    return module


def test_sender_guard_accepts_only_one_send_to_the_throwaway_receiver(canary, tmp_path):
    path = tmp_path / 'send.json'
    expected = {'to': 'throwaway-receiver', 'message': 'canary marker'}
    path.write_text(json.dumps(expected), encoding='utf-8')
    expanded = {**expected, 'type': 'message', 'recipient': expected['to'], 'recipient_kind': 'name',
                'content': expected['message'], 'summary': 'probe'}
    event = {'tool_name': 'SendMessage', 'tool_use_id': 'tool1'}
    for changes in ({'to': 'other-session'}, {'recipient': 'other-session'}, {'content': 'changed message'},
                    {'notify_when_idle': True}, {'recipient_kind': 'id'}):
        with patch.object(canary.json, 'load', return_value={**event, 'tool_input': {**expanded, **changes}}):
            assert canary.guard(path) == 2
    with patch.object(canary.json, 'load', return_value={**event, 'tool_input': expanded}):
        assert canary.guard(path) == 0
        assert canary.guard(path) == 2
        assert path.with_suffix('.sent').read_text(encoding='utf-8') == 'tool1'


def test_only_the_matching_cli_tool_result_can_prove_refusal(canary):
    target = 'throwaway-receiver'
    observed = {'recipient': target, 'content': 'canary marker', 'summary': 'diagnostic'}
    refusal = 'Not delivered: the recipient refuses cross-session messages.'
    caller = {'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'SendMessage', 'input': observed, 'id': 'tool1'},
    ]}}
    result = {'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 'tool1', 'content': refusal},
    ]}}
    def observe(stream, **changes):
        return canary.verdict(stream, **{
            'target': target, 'delivered': False, 'permitted_id': 'tool1', 'fenced': True, **changes,
        })[0]

    assert observe([caller, result]) == 'PASS'
    assert observe([caller, result], delivered=True) == 'FAIL'
    assert observe([caller, result], target='other-session') == 'INCONCLUSIVE'
    assert observe([caller, result], permitted_id='other-call') == 'INCONCLUSIVE'
    assert observe([caller, result], fenced=False) == 'INCONCLUSIVE'
    assert observe([caller, {**result, 'type': 'assistant'}]) == 'INCONCLUSIVE'
    assert not canary.explicit_refusal('Not sent: recipient not found.')
    assert not canary.explicit_refusal('Not delivered: the recipient held this cross-session message.')


def test_inconclusive_reports_all_tool_calls_and_results(canary):
    stream = [
        {'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'id': '1', 'name': 'ListAgents', 'input': {}},
            {'type': 'tool_use', 'id': '2', 'name': 'SendMessage', 'input': {'to': 'different-receiver'}},
        ]}},
        {'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': '1', 'content': [{'type': 'text', 'text': 'No peers.'}]},
        ]}},
        {'type': 'result', 'subtype': 'success'},
    ]
    outcome, detail = canary.verdict(stream, target='receiver', delivered=False, permitted_id='', fenced=True)
    assert outcome == 'INCONCLUSIVE'
    assert detail.startswith('sender never called SendMessage for the canary receiver (sender result: success)')
    first, second = map(json.loads, detail.splitlines()[2:])
    assert first == {'id': '1', 'name': 'ListAgents', 'input': {}, 'tool_result': 'No peers.'}
    assert second == {'id': '2', 'name': 'SendMessage', 'input': {'to': 'different-receiver'}, 'tool_result': None}


@pytest.mark.parametrize('outcome', ['PASS', 'FAIL', 'INCONCLUSIVE'])
def test_attempt_observes_fenced_and_unfenced_receivers(canary, monkeypatch, outcome):
    refusal = 'Not delivered: the recipient refuses cross-session messages.'
    started = []
    control = outcome == 'FAIL'

    @contextmanager
    def session(binary, folder, label, settings, tools, host, *, name):
        out = folder / f'{label}.jsonl'
        err = folder / f'{label}.stderr'
        started.append(name)
        assert settings['disableRemoteControl'] is True
        if label == 'receiver':
            assert tools == ''
            if control:
                assert 'crossSessionInbound' not in settings
            else:
                assert settings['crossSessionInbound'] == 'refuse'
            out.write_text('{"type":"result","subtype":"success"}\n', encoding='utf-8')
            yield label, out, err
            return
        assert tools == 'SendMessage'
        request = folder / 'send.json'
        expected = json.loads(request.read_text(encoding='utf-8'))
        assert expected['to'] == started[0]
        sent = [{'type': 'system', 'subtype': 'init', 'tools': ['SendMessage']}]
        if outcome != 'INCONCLUSIVE':
            request.with_suffix('.sent').write_text('tool1', encoding='utf-8')
            sent.extend([
                {'type': 'assistant', 'message': {'content': [
                    {'type': 'tool_use', 'name': 'SendMessage', 'input': expected, 'id': 'tool1'},
                ]}},
                {'type': 'user', 'message': {'content': [
                    {'type': 'tool_result', 'tool_use_id': 'tool1', 'content': 'Delivered.' if control else refusal},
                ]}},
            ])
        sent.append({'type': 'result', 'subtype': 'success'})
        if control:
            with (folder / 'receiver.jsonl').open('a', encoding='utf-8') as receiver_out:
                receiver_out.write(json.dumps({'type': 'result', 'subtype': 'success',
                                               'result': expected['message']}) + '\n')
        out.write_text(''.join(json.dumps(e) + '\n' for e in sent), encoding='utf-8')
        yield label, out, err

    monkeypatch.setattr(canary, 'session', session)
    monkeypatch.setattr(canary, 'prompt', lambda *args: None)
    monkeypatch.setattr(canary, 'require_running', lambda *args: None)
    monkeypatch.setattr(canary.time, 'monotonic', count(step=4).__next__)
    monkeypatch.setattr(canary.time, 'sleep', lambda *args: None)
    settings = canary.desk_peer_fence.fence_settings((2, 1, 347))
    observed, detail = canary.attempt('claude', settings, 'http://localhost:5199', control=control)
    assert observed == outcome
    if outcome == 'INCONCLUSIVE':
        assert detail.startswith('sender never called SendMessage')
    assert len(started) == 2


@pytest.mark.parametrize(('outcome', 'control', 'code', 'writes'), [
    ('PASS', False, 0, True),
    ('FAIL', False, 1, True),
    ('FAIL', True, 1, False),
    ('INCONCLUSIVE', False, 2, False),
])
def test_canary_persists_only_conclusive_fenced_verdicts(canary, monkeypatch, capsys, outcome, control, code, writes):
    monkeypatch.setattr(sys, 'argv', ['desk-peer-fence-canary.py'] + (['--control'] if control else []))
    monkeypatch.setattr(canary.shutil, 'which', lambda _: sys.executable)
    monkeypatch.setattr(canary.desk_peer_fence, 'cli_version', lambda _: (2, 1, 347))
    monkeypatch.setattr(canary, 'attempt', lambda *a, **kw: (outcome, 'observed result'))
    assert canary.main() == code
    assert verified.path().exists() is writes
    assert verified.verified((2, 1, 347)) is (outcome == 'PASS')
    assert verified.verified((2, 1, 337))
    label = ' (unfenced control)' if control else ''
    assert capsys.readouterr().out == f'{outcome} Claude Code 2.1.347{label}: observed result\n'
