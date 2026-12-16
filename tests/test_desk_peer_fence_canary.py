import importlib.util
import json
import sys
from contextlib import contextmanager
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
    with patch.object(canary.json, 'load', return_value={
        'tool_name': 'SendMessage', 'tool_input': {**expected, 'to': 'other-session'},
    }):
        assert canary.guard(path) == 2
    with patch.object(canary.json, 'load', return_value={'tool_name': 'SendMessage', 'tool_input': expected}):
        assert canary.guard(path) == 0
        assert canary.guard(path) == 2


def test_only_the_matching_cli_tool_result_can_prove_refusal(canary):
    expected = {'to': 'throwaway-receiver', 'message': 'canary marker'}
    refusal = 'Not delivered: the recipient refuses cross-session messages.'
    caller = {'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'SendMessage', 'input': expected, 'id': 'tool1'},
    ]}}
    result = {'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 'tool1', 'content': refusal},
    ]}}
    assert canary.send_result([caller, result], expected) == refusal
    assert canary.explicit_refusal(refusal)
    assert not canary.send_result([caller, {**result, 'type': 'assistant'}], expected)
    assert not canary.explicit_refusal('Not sent: recipient not found.')
    assert not canary.explicit_refusal('Not delivered: the recipient held this cross-session message.')


def test_attempt_uses_fenced_receiver_and_observes_only_the_canary_send(canary, monkeypatch):
    refusal = 'Not delivered: the recipient refuses cross-session messages.'
    started = []

    @contextmanager
    def session(binary, folder, label, settings, tools, host, *, name):
        out = folder / f'{label}.jsonl'
        err = folder / f'{label}.stderr'
        started.append(name)
        assert settings['disableRemoteControl'] is True
        assert settings['crossSessionInbound'] == 'refuse'
        if label == 'receiver':
            assert tools == ''
            out.write_text('{"type":"result","subtype":"success"}\n', encoding='utf-8')
            yield label, out, err
            return
        assert tools == 'SendMessage'
        request = folder / 'send.json'
        expected = json.loads(request.read_text(encoding='utf-8'))
        assert expected['to'] == started[0]
        request.with_suffix('.sent').touch()
        sent = [
            {'type': 'system', 'subtype': 'init', 'tools': ['SendMessage']},
            {'type': 'assistant', 'message': {'content': [
                {'type': 'tool_use', 'name': 'SendMessage', 'input': expected, 'id': 'tool1'},
            ]}},
            {'type': 'user', 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': 'tool1', 'content': refusal},
            ]}},
        ]
        out.write_text(''.join(json.dumps(e) + '\n' for e in sent), encoding='utf-8')
        yield label, out, err

    monkeypatch.setattr(canary, 'session', session)
    monkeypatch.setattr(canary, 'prompt', lambda *args: None)
    monkeypatch.setattr(canary, 'require_running', lambda *args: None)
    settings = canary.desk_peer_fence.fence_settings((2, 1, 347))
    assert canary.attempt('claude', settings, 'http://localhost:5199') == (True, refusal)
    assert len(started) == 2


@pytest.mark.parametrize('passed', [False, True])
def test_canary_persists_its_verdict(canary, monkeypatch, capsys, passed):
    monkeypatch.setattr(sys, 'argv', ['desk-peer-fence-canary.py'])
    monkeypatch.setattr(canary.shutil, 'which', lambda _: sys.executable)
    monkeypatch.setattr(canary.desk_peer_fence, 'cli_version', lambda _: (2, 1, 347))
    monkeypatch.setattr(canary, 'attempt', lambda *a: (passed, 'observed result'))
    assert canary.main() == (0 if passed else 1)
    assert verified.verified((2, 1, 347)) is passed
    assert verified.verified((2, 1, 337))
    assert capsys.readouterr().out == f'{"PASS" if passed else "FAIL"} Claude Code 2.1.347: observed result\n'
