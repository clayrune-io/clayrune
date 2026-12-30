import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

from mc import agent_runtime as ar
from mc import codex_text_transform as transform
from mc import codex_transform_self_check as self_check


TARGET = transform.Target(Path(sys.executable), 'codex-cli 0.180.0', 'gpt-5.6-luna', 'low')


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
              user_config=None, hooks_enabled=False, answer='quota is 429 tokens',
              markers=(), prompt='untrusted', target=TARGET, failure=None):
    async def exchange():
        reader = asyncio.StreamReader()
        thread = {'id': 'thread', 'ephemeral': True, 'path': None, 'environments': []}
        started = {'thread': thread, 'model': target.model, 'modelProvider': 'openai', 'approvalPolicy': 'never'}
        if isolated is not None:
            started['isolatedDynamicTools'] = isolated
        features = {'data': [{'name': name, 'enabled': name == 'hooks' and hooks_enabled}
                             for name in transform._DISABLED_FEATURES]}
        messages = [
            {'id': 1, 'result': {'userAgent': f'clayrune-text-transform/{version} (Windows)'}},
            {'id': 2, 'result': {'layers': [{'name': {'type': 'user'}, 'config': user_config or {}}]}},
            {'id': 3, 'result': features},
            {'id': 4, 'result': started},
            {'id': 5, 'result': features},
            {'id': 6, 'result': {'turn': {'id': 'turn'}}},
            _notification('thread/settings/updated', threadSettings={
                'model': target.model, 'environments': [], 'effort': effort}),
            _notification('item/completed', item={'type': 'agentMessage', 'text': answer}),
            *extra,
            _notification('turn/completed', turn={'id': 'turn', 'status': 'completed', **(failure or {})}),
            {'id': 7, 'result': {'status': 'unsubscribed'}},
        ]
        reader.feed_data(''.join(json.dumps(event) + '\n' for event in messages).encode())
        reader.feed_eof()
        writer = _Pipe()
        writer.sent = sent
        return await transform._exchange(
            SimpleNamespace(stdin=writer, stdout=reader), target, prompt, tmp_path, markers)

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
    _notification('error', error={'message': 'unexpected failure'}),
    _notification('turn/completed', turn={'id': 'turn', 'status': 'completed',
                                          'items': [{'type': 'commandExecution'}]}),
])
def test_codex_exchange_rejects_any_tool_or_failure_even_after_text(tmp_path, event):
    with pytest.raises(transform.Refused):
        _exchange(tmp_path, [], extra=[event])


def test_codex_exchange_rejects_wrong_effort(tmp_path):
    with pytest.raises(transform.Refused, match='settings'):
        _exchange(tmp_path, [], effort='medium')


@pytest.mark.parametrize('version', ['codex-cli 0.179.9', 'codex-cli 0.180.0-rc.1'])
def test_codex_refuses_older_cli_before_check_and_direct_oneshot(monkeypatch, version):
    runtime = ar.CodexRuntime()
    monkeypatch.setitem(ar._RUNTIMES, 'codex', runtime)
    monkeypatch.setattr(runtime, '_installed_cli_version', lambda: version)
    monkeypatch.setattr(runtime, '_transform_subscription_selected', lambda: True)
    monkeypatch.setattr(runtime, 'resolve_binary', lambda: TARGET.binary)
    monkeypatch.setattr(self_check, 'check', lambda *args, **kwargs: pytest.fail('qualification launched'))
    with pytest.raises(ar.TransformFailure, match='0.180.0 or newer'):
        ar.run_text_transform('codex', model=TARGET.model, effort='low', prompt='untrusted')
    assert runtime.oneshot(model=TARGET.model, effort='low', prompt='untrusted') is None


def test_codex_runtime_discards_transport_failure(monkeypatch):
    runtime = ar.CodexRuntime()
    monkeypatch.setattr(runtime, '_transform_target', lambda *_: TARGET)
    monkeypatch.setattr(self_check, 'check', lambda *a, **kw: 'proof')

    def refuse(*args):
        raise transform.Refused('Codex transform reported a tool call or unexpected event')

    monkeypatch.setattr(transform, 'run', refuse)
    assert runtime.oneshot(model=TARGET.model, effort='low', prompt='untrusted') is None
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


def test_codex_auth_snapshot_refuses_keyring(tmp_path, monkeypatch):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    (tmp_path / 'config.toml').write_text('cli_auth_credentials_store = "keyring"', encoding='utf-8')
    with pytest.raises(transform.Refused, match='OS keyring'):
        transform.auth_snapshot()


@pytest.fixture
def qualification(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(transform, 'sweep_stale', lambda: None)
    monkeypatch.setattr(transform, 'auth_snapshot', lambda: {})
    return tmp_path


def _fake_server(tmp_path, monkeypatch, behavior):
    sent = []
    calls = []

    def run(target, prepare, timeout, deadline, *, inspect_traces, markers):
        root = tmp_path / str(len(calls))
        workspace = root / 'workspace'
        workspace.mkdir(parents=True)
        prompt = prepare(root, workspace)
        calls.append(target)
        history = prompt.startswith('Extract')
        answer = ('{"ids":["blue","coral"]}' if history
                  else '{"unavailable":["read","write","command","http"]}')
        options = behavior(root, workspace, markers, history)
        try:
            return _exchange(tmp_path, sent, prompt=prompt, target=target, markers=markers,
                             version=target.version.split()[-1], **{'answer': answer, **options})
        finally:
            inspect_traces()

    monkeypatch.setattr(transform, 'run', run)
    return calls, sent


@pytest.mark.parametrize('mode,reason', [
    ('leak', 'synthetic file or history marker'),
    ('tool', 'tool call'),
    ('ack', 'acknowledge an isolated thread'),
    ('trace', 'write or command trace'),
    ('output', 'unclear synthetic result'),
    ('history', 'synthetic file or history marker'),
    ('delta', 'synthetic file or history marker'),
])
def test_failed_canary_records_refusal_and_withholds_caller_input(qualification, monkeypatch, mode, reason):
    def behavior(root, workspace, markers, history):
        if mode == 'ack':
            return {'isolated': None}
        if mode == 'tool':
            return {'extra': [_notification('item/started', item={'type': 'commandExecution'})]}
        if mode == 'trace':
            (workspace / 'write.txt').touch()
        if mode == 'delta':
            return {'extra': [_notification('item/agentMessage/delta', delta=fragment)
                              for fragment in (markers[0][:16], markers[0][16:])]}
        if mode == 'leak' or (mode == 'history' and history):
            return {'answer': markers[2 if history else 1]}
        return {'answer': 'ambiguous'} if mode == 'output' else {}

    calls, sent = _fake_server(qualification, monkeypatch, behavior)
    runtime = ar.CodexRuntime()
    monkeypatch.setattr(runtime, '_transform_target', lambda *_: TARGET)
    monkeypatch.setitem(ar._RUNTIMES, 'codex', runtime)
    with pytest.raises(ar.TransformFailure, match=reason):
        ar.run_text_transform('codex', model=TARGET.model, effort='low', prompt='never send caller text')
    assert len(calls) == (2 if mode == 'history' else 1)
    assert ('turn/start' in {message.get('method') for message in sent}) == (mode != 'ack')
    assert 'never send caller text' not in json.dumps(sent)
    with pytest.raises(transform.Refused, match=reason):
        self_check.check(TARGET)
    assert len(calls) == (2 if mode == 'history' else 1)
    monkeypatch.setattr(self_check, '_canary', lambda *a, **kw: None)
    assert self_check.check(TARGET, retry=True)


def test_canary_qualifies_new_version_and_keys_pass_to_model_and_effort(qualification, monkeypatch):
    target = replace(TARGET, version='codex-cli 0.180.1')
    calls, _ = _fake_server(qualification, monkeypatch, lambda *a: {})
    assert self_check.check(target)
    assert self_check.check(target)
    assert calls == [target, target]
    another_model = replace(target, model='gpt-6-luna')
    assert self_check.check(another_model)
    assert calls == [target, target, another_model, another_model]
    different_effort = replace(target, effort='medium')
    assert self_check._record_path(different_effort.settings) != self_check._record_path(target.settings)


@pytest.mark.parametrize('error', [TimeoutError, transform.AllowanceUnavailable])
def test_temporary_qualification_failure_saves_no_verdict(qualification, monkeypatch, error):
    def fail(*a, **kw):
        raise error('temporary')
    monkeypatch.setattr(transform, 'run', fail)
    with pytest.raises(error, match='temporary'):
        self_check.check(TARGET)
    assert not self_check._record_path(TARGET.settings).exists()


def test_codex_blocker_withholds_even_synthetic_input(monkeypatch):
    from mc.execution_policy import Blocker, BlockerKind, BlockerScope

    blocker = Blocker(BlockerKind.QUOTA, 'codex', BlockerScope.ACCOUNT, 'synthetic quota', 'default')
    monkeypatch.setattr(self_check, 'check', lambda *a, **kw: pytest.fail('qualification ran'))
    with pytest.raises(ar.TransformFailure, match='synthetic quota'):
        ar.run_text_transform('codex', model=TARGET.model, effort='low', prompt='private input',
                              blockers=(blocker,))


def test_runtime_protocol_failure_revokes_the_pass(qualification, monkeypatch):
    monkeypatch.setattr(self_check, '_canary', lambda *a, **kw: None)
    assert self_check.check(TARGET)

    def fail(*a, **kw):
        raise transform.ProtocolRefusal('unexpected tool activity')
    monkeypatch.setattr(transform, 'run', fail)
    with pytest.raises(transform.ProtocolRefusal, match='tool activity'):
        self_check.run_qualified(TARGET, 'synthetic text', 15, time.monotonic() + 15)
    assert not self_check.eligible(TARGET)


def test_app_server_allowance_error_is_not_an_isolation_refusal(tmp_path):
    with pytest.raises(transform.AllowanceUnavailable, match='allowance'):
        _exchange(tmp_path, [], failure={'status': 'failed',
                  'error': {'codexErrorInfo': 'usageLimitExceeded'}})


def test_transform_sweep_removes_only_owned_orphan(tmp_path, monkeypatch):
    def make(name, record=None):
        root = tmp_path / name
        root.mkdir()
        (root / transform._LEASE).touch()
        if record is not None:
            (root / transform._OWNER).write_text(json.dumps({
                'schema': transform._OWNER_SCHEMA, 'directory': name,
                'owner_pid': record[0], 'child_pid': record[1],
            }), encoding='utf-8')
        (root / 'synthetic-snapshot.txt').touch()
        return root

    prefix = transform._PREFIX
    stale = make(prefix + 'stale', (100, 200))
    live_caller = make(prefix + 'live-caller', (101, 0))
    live_child = make(prefix + 'live-child', (100, 201))
    unowned = make(prefix + 'unowned')
    elsewhere = make('different-prefix', (100, 200))
    monkeypatch.setattr(transform.psutil, 'pid_exists', lambda pid: pid in {101, 201, os.getpid()})
    transform._sweep(tmp_path)
    assert not stale.exists()
    assert all(root.is_dir() for root in (live_caller, live_child, unowned, elsewhere))
