import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from mc import agent_runtime as ar
from mc import codex_text_transform as transform


def _notification(method, **params):
    return {'method': method, 'params': params}


class _Pipe:
    def __init__(self):
        self.sent = []

    def write(self, data):
        self.sent.append(json.loads(data))

    async def drain(self):
        pass


def _exchange(tmp_path, sent, *, version='0.180.0', isolated=True, extra=(), effort='low',
              user_config=None, hooks_enabled=False):
    async def exchange():
        reader = asyncio.StreamReader()
        thread = {'id': 'thread', 'ephemeral': True, 'path': None, 'environments': []}
        features = {'data': [{'name': name, 'enabled': name == 'hooks' and hooks_enabled}
                             for name in transform._DISABLED_FEATURES]}
        messages = [
            {'id': 1, 'result': {'userAgent': f'clayrune-text-transform/{version} (Windows)'}},
            {'id': 2, 'result': {'layers': [{'name': {'type': 'user'}, 'config': user_config or {}}]}},
            {'id': 3, 'result': features},
            {'id': 4, 'result': {'thread': thread, 'isolatedDynamicTools': isolated,
                                 'model': transform.MODEL, 'modelProvider': 'openai', 'approvalPolicy': 'never'}},
            {'id': 5, 'result': features},
            {'id': 6, 'result': {'turn': {'id': 'turn'}}},
            _notification('thread/settings/updated', threadSettings={
                'model': transform.MODEL, 'environments': [], 'effort': effort}),
            _notification('item/completed', item={'type': 'agentMessage', 'text': 'quota is 429 tokens'}),
            *extra,
            _notification('turn/completed', turn={'id': 'turn', 'status': 'completed'}),
            {'id': 7, 'result': {'status': 'unsubscribed'}},
        ]
        reader.feed_data(''.join(json.dumps(event) + '\n' for event in messages).encode())
        reader.feed_eof()
        writer = _Pipe()
        writer.sent = sent
        return await transform._exchange(SimpleNamespace(stdin=writer, stdout=reader), 'untrusted', tmp_path)

    return asyncio.run(exchange())


def test_codex_exchange_sends_input_after_isolation_and_checks_effort(tmp_path):
    sent = []
    assert _exchange(tmp_path, sent) == 'quota is 429 tokens'
    start = next(message['params'] for message in sent if message['method'] == 'thread/start')
    assert {key: start[key] for key in transform.THREAD_POLICY} == transform.THREAD_POLICY
    assert 'untrusted' not in json.dumps(start)
    turn = next(message['params'] for message in sent if message['method'] == 'turn/start')
    assert turn['effort'] == 'low' and turn['input'][0]['text'] == 'untrusted'


@pytest.mark.parametrize('options', [
    {'version': '0.180.1'}, {'isolated': False}, {'user_config': {'notify': ['command']}},
    {'hooks_enabled': True},
])
def test_codex_exchange_refuses_unproven_configuration_before_prompt(tmp_path, options):
    sent = []
    with pytest.raises(transform.Refused):
        _exchange(tmp_path, sent, **options)
    assert all(message['method'] != 'turn/start' for message in sent)
    assert 'untrusted' not in json.dumps(sent)


@pytest.mark.parametrize('event', [
    _notification('rawResponseItem/completed', item={'type': 'custom_tool_call'}),
    _notification('item/completed', item={'type': 'mcpToolCall'}),
    _notification('item/started', item={'type': 'commandExecution'}),
    _notification('item/completed', item={'type': 'fileChange'}),
    _notification('item/started', item={'type': 'webSearch'}),
    _notification('item/started', item={'type': 'collabAgentToolCall'}),
    _notification('hook/started', hook={'event': 'preToolUse'}),
    {'id': 'app-server-request', 'method': 'item/tool/call', 'params': {}},
    _notification('error', error={'message': 'quota exceeded'}),
    _notification('turn/completed', turn={'id': 'turn', 'status': 'completed',
                                          'items': [{'type': 'commandExecution'}]}),
])
def test_codex_exchange_rejects_any_tool_or_failure_even_after_text(tmp_path, event):
    with pytest.raises(transform.Refused):
        _exchange(tmp_path, [], extra=[event])


def test_codex_exchange_rejects_wrong_effort(tmp_path):
    with pytest.raises(transform.Refused, match='settings'):
        _exchange(tmp_path, [], effort='medium')


def test_codex_refuses_new_cli_version_and_direct_oneshot(monkeypatch):
    runtime = ar.CodexRuntime()
    monkeypatch.setitem(ar._RUNTIMES, 'codex', runtime)
    monkeypatch.setattr(runtime, '_transform_version', lambda *_: 'codex-cli 0.180.1')
    monkeypatch.setattr(transform, 'run', lambda *args: pytest.fail('unproven transport launched'))
    with pytest.raises(ar.TransformFailure, match='unauthorized'):
        ar.run_text_transform('codex', model=transform.MODEL, effort='low', prompt='untrusted')
    assert runtime.oneshot(model=transform.MODEL, effort='low', prompt='untrusted') is None


def test_codex_runtime_discards_transport_failure(monkeypatch):
    runtime = ar.CodexRuntime()
    monkeypatch.setattr(runtime, '_transform_version', lambda *_: transform.CLI_VERSION)
    monkeypatch.setattr(runtime, '_transform_subscription_selected', lambda: True)
    monkeypatch.setattr(runtime, 'resolve_binary', lambda: Path('codex-fake'))

    def refuse(*args):
        raise transform.Refused('Codex transform reported a tool call or unexpected event')

    monkeypatch.setattr(transform, 'run', refuse)
    assert runtime.oneshot(model=transform.MODEL, effort='low', prompt='untrusted') is None
    assert 'tool call' in runtime.last_error


def test_codex_auth_snapshot_keeps_refresh_key_out_of_temporary_home(tmp_path, monkeypatch):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    auth = {'auth_mode': 'chatgpt', 'last_refresh': '2026-12-29T00:00:00Z', 'tokens': {
        'id_token': 'synthetic-id', 'access_token': 'synthetic-access',
        'account_id': 'synthetic-account', 'refresh_token': 'synthetic-refresh'}}
    path = tmp_path / 'auth.json'
    path.write_text(json.dumps(auth), encoding='utf-8')
    snapshot = transform.auth_snapshot()
    assert snapshot['tokens']['refresh_token'] == ''
    assert json.loads(path.read_text(encoding='utf-8')) == auth
