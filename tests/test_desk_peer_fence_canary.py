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
                'content': expected['message'], 'summary': expected['message']}
    event = {'tool_name': 'SendMessage', 'tool_use_id': 'tool1'}
    for changes in ({'to': 'other-session'}, {'recipient': 'other-session'}, {'content': 'changed message'},
                    {'summary': 'changed summary'},
                    {'notify_when_idle': True}, {'recipient_kind': 'id'}):
        with patch.object(canary.json, 'load', return_value={**event, 'tool_input': {**expanded, **changes}}):
            assert canary.guard(path) == 2
    with patch.object(canary.json, 'load', return_value={**event, 'tool_input': expanded}):
        assert canary.guard(path) == 0
        assert canary.guard(path) == 2
        assert path.with_suffix('.sent').read_text(encoding='utf-8') == 'tool1'


def test_only_the_matching_cli_notice_can_prove_refusal(canary):
    target = 'throwaway-receiver'
    marker = 'canary-marker'
    msg_id = '82d6940d-0529-4859-b533-8e846218ea33'
    prefix = '[Cross-session delivery notice]'
    refusal = f'{prefix} The recipient refused your message (msg_id: {msg_id}).'
    observed = {'recipient': target, 'content': marker, 'summary': marker}
    caller = {'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'SendMessage', 'input': observed, 'id': 'tool1'},
    ]}}
    result = {'type': 'user', 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 'tool1',
         'content': json.dumps({'success': True, 'msg_id': msg_id, 'message': f'A {prefix} follows.'})},
    ]}}
    def notice(text, event_type='user'):
        return {'type': event_type, 'message': {'content': [{'type': 'text', 'text': text}]}}

    def observe(stream, **changes):
        return canary.verdict(stream, **{
            'target': target, 'marker': marker, 'delivered': False,
            'permitted_id': 'tool1', 'fenced': True, **changes,
        })

    stream = [caller, result, notice(refusal)]
    assert observe(stream)[0] == 'PASS'
    assert observe(stream)[1].endswith(refusal)
    assert observe(stream, delivered=True)[0] == 'FAIL'
    assert observe(stream, target='other-session')[0] == 'INCONCLUSIVE'
    assert observe(stream, permitted_id='other-call')[0] == 'INCONCLUSIVE'
    assert observe(stream, error='sender exited')[0] == 'INCONCLUSIVE'
    assert observe(stream, fenced=False)[0] == 'INCONCLUSIVE'
    assert observe([caller, result])[0] == 'INCONCLUSIVE'
    # Differential PASS: enqueued, full window silent (control echoed earlier in the run).
    assert observe([caller, result], window_elapsed=True)[0] == 'PASS'
    assert 'not echoed' in observe([caller, result], window_elapsed=True)[1]
    assert observe([caller, result], window_elapsed=True, delivered=True)[0] == 'FAIL'
    assert observe([caller, result], window_elapsed=True, error='sender exited')[0] == 'INCONCLUSIVE'
    assert observe([caller, result], window_elapsed=True, permitted_id='other-call')[0] == 'INCONCLUSIVE'
    assert observe([caller], window_elapsed=True)[0] == 'INCONCLUSIVE'
    assert observe([caller, result], window_elapsed=True, fenced=False)[0] == 'INCONCLUSIVE'
    assert observe([caller, notice(refusal)])[0] == 'INCONCLUSIVE'
    assert observe([caller, result, notice(refusal, 'assistant')])[0] == 'INCONCLUSIVE'
    assert observe([caller, {**result, 'type': 'assistant'}, notice(refusal)])[0] == 'INCONCLUSIVE'
    fallback = f'{prefix} {target} refused your message "{marker}".'
    assert observe([caller, result, notice(fallback)])[0] == 'PASS'
    assert observe([caller, result, notice(fallback + ' msg_id: other-send')])[0] == 'INCONCLUSIVE'
    assert observe([caller, result, notice(fallback.replace(marker, 'other-marker'))])[0] == 'INCONCLUSIVE'
    assert observe([caller, result, notice(fallback.replace(target, 'other-receiver'))])[0] == 'INCONCLUSIVE'
    assert observe([caller, result, notice(fallback.replace(target, target + '-other'))])[0] == 'INCONCLUSIVE'
    wrapped = (f'<system-reminder>\n{prefix} {target} ({marker}): The recipient session is not accepting '
               'cross-session messages (the feature is off there, or a setting or policy there refuses them); '
               'your message was not delivered to its Claude.\n</system-reminder>')
    assert observe([caller, result, notice(wrapped)])[0] == 'PASS'
    assert observe([caller, result, notice(wrapped)])[1].endswith(wrapped)
    for text in (f'{prefix} The recipient held your message (msg_id: {msg_id}).',
                 f'{prefix} The recipient has not refused your message (msg_id: {msg_id}).',
                 f'{prefix} If the recipient refused your message (msg_id: {msg_id}), it will be dropped.'):
        outcome, detail = observe([caller, result, notice(text)])
        assert outcome == 'INCONCLUSIVE'
        assert detail.endswith(text)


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
    outcome, detail = canary.verdict(stream, target='receiver', marker='marker',
                                     delivered=False, permitted_id='', fenced=True)
    assert outcome == 'INCONCLUSIVE'
    assert detail.startswith('sender never called SendMessage for the canary receiver (sender result: success)')
    first, second = map(json.loads, detail.splitlines()[2:4])
    assert first == {'id': '1', 'name': 'ListAgents', 'input': {}, 'tool_result': 'No peers.'}
    assert second == {'id': '2', 'name': 'SendMessage', 'input': {'to': 'different-receiver'}, 'tool_result': None}


@pytest.mark.parametrize('outcome', ['PASS', 'FAIL', 'INCONCLUSIVE'])
def test_attempt_observes_fenced_and_unfenced_receivers(canary, monkeypatch, outcome):
    msg_id = '82d6940d-0529-4859-b533-8e846218ea33'
    refusal = f'[Cross-session delivery notice] The recipient refused your message (msg_id: {msg_id}).'
    started = []
    control = outcome == 'FAIL'
    sender_path = None

    @contextmanager
    def session(binary, folder, label, settings, tools, host, *, name):
        nonlocal sender_path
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
        sender_path = out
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
                    {'type': 'tool_result', 'tool_use_id': 'tool1',
                     'content': json.dumps({'success': True, 'msg_id': msg_id})},
                ]}},
            ])
        sent.append({'type': 'result', 'subtype': 'success'})
        if control:
            with (folder / 'receiver.jsonl').open('a', encoding='utf-8') as receiver_out:
                receiver_out.write(json.dumps({'type': 'result', 'subtype': 'success',
                                               'result': expected['message']}) + '\n')
        out.write_text(''.join(json.dumps(e) + '\n' for e in sent), encoding='utf-8')
        yield label, out, err

    def sleep(_):
        if outcome == 'PASS':
            with sender_path.open('a', encoding='utf-8') as out:
                out.write(json.dumps({'type': 'user', 'message': {'content': refusal}}) + '\n')
            monkeypatch.setattr(canary.time, 'sleep', lambda *_: None)

    monkeypatch.setattr(canary, 'session', session)
    monkeypatch.setattr(canary, 'prompt', lambda *args: None)
    monkeypatch.setattr(canary, 'require_running', lambda *args: None)
    monkeypatch.setattr(canary.time, 'monotonic', count(step=4).__next__)
    monkeypatch.setattr(canary.time, 'sleep', sleep)
    settings = canary.desk_peer_fence.fence_settings((2, 1, 347))
    observed, detail = canary.attempt('claude', settings, 'http://localhost:5199', control=control)
    assert observed == outcome
    if outcome == 'INCONCLUSIVE':
        assert detail.startswith('sender never called SendMessage')
    assert len(started) == 2


@pytest.mark.parametrize(('control_result', 'fenced', 'code', 'writes'), [
    ('FAIL', 'PASS', 0, True),
    ('FAIL', 'FAIL', 1, True),
    ('FAIL', 'INCONCLUSIVE', 2, False),
    ('INCONCLUSIVE', None, 2, False),
    (None, None, 2, False),
])
def test_canary_requires_control_and_persists_only_fenced_verdicts(canary, monkeypatch, capsys,
                                                                  control_result, fenced, code, writes):
    monkeypatch.setattr(sys, 'argv', ['desk-peer-fence-canary.py'])
    monkeypatch.setattr(canary.shutil, 'which', lambda _: sys.executable)
    monkeypatch.setattr(canary.desk_peer_fence, 'cli_version', lambda _: (2, 1, 347))
    attempts = []

    def attempt(*args, control=False):
        attempts.append(control)
        outcome = control_result if control else fenced
        if outcome is None:
            raise canary.CanaryError('probe exited')
        return outcome, 'observed result'

    monkeypatch.setattr(canary, 'attempt', attempt)
    assert canary.main() == code
    assert verified.path().exists() is writes
    assert verified.verified((2, 1, 347)) is (fenced == 'PASS')
    assert verified.verified((2, 1, 337))
    label = 'Claude Code 2.1.347'
    output = capsys.readouterr().out.splitlines()
    if control_result is None:
        assert output[0] == f'INCONCLUSIVE {label} (unfenced control): probe exited'
    else:
        assert output[0] == f'{control_result} {label} (unfenced control): observed result'
    if fenced is None:
        assert attempts == [True]
        assert output[1] == f'INCONCLUSIVE {label}: control did not detect delivery'
    else:
        assert attempts == [True, False]
        assert output[1] == f'{fenced} {label}: observed result'


@pytest.mark.parametrize(('fenced', 'code'), [('PASS', 2), ('FAIL', 1)])
def test_canary_preserves_fenced_evidence_if_the_record_write_fails(canary, monkeypatch, capsys, fenced, code):
    monkeypatch.setattr(sys, 'argv', ['desk-peer-fence-canary.py'])
    monkeypatch.setattr(canary.shutil, 'which', lambda _: sys.executable)
    monkeypatch.setattr(canary.desk_peer_fence, 'cli_version', lambda _: (2, 1, 347))
    monkeypatch.setattr(canary, 'attempt', lambda *a, control=False: ('FAIL', 'control echo') if control
                        else (fenced, 'fenced evidence'))
    with patch.object(verified, 'record', side_effect=OSError('disk full')):
        assert canary.main() == code
    output = capsys.readouterr().out
    verdict = 'FAIL' if fenced == 'FAIL' else 'INCONCLUSIVE'
    assert f'{verdict} Claude Code 2.1.347: fenced evidence' in output
    assert f'Could not write the {fenced} verification record: disk full' in output
    assert not verified.verified((2, 1, 347))
