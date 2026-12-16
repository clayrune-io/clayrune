#!/usr/bin/env python3
"""Verify native peer refusal using two temporary, local Claude Code sessions."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mc import claude_npm_launcher, desk_peer_fence, desk_peer_fence_verified as verified, transform_sandbox
from test_run_procgroup import start


class CanaryError(RuntimeError):
    pass


def matches_recipient(value: object, target: str) -> bool:
    if not isinstance(value, dict):
        return False
    return (value.get('to', value.get('recipient')) == target
            and value.get('recipient', target) == target)


def guard(request_path: Path) -> int:
    """Allow one harmless send, scoped to the receiver this run started."""
    expected = json.loads(request_path.read_text(encoding='utf-8'))
    request = json.load(sys.stdin)
    call = request.get('tool_input')
    tool_id = request.get('tool_use_id')
    if (request.get('tool_name') == 'SendMessage' and isinstance(call, dict)
            and matches_recipient(call, expected['to'])
            and call.keys() <= {'to', 'message', 'summary', 'type', 'recipient', 'recipient_kind', 'content'}
            and call.get('type', 'message') == 'message' and call.get('recipient_kind', 'name') == 'name'
            and call.get('message', call.get('content')) == expected['message']
            and call.get('content', expected['message']) == expected['message']
            and isinstance(tool_id, str) and tool_id):
        try:
            with request_path.with_suffix('.sent').open('x', encoding='utf-8') as sent:
                sent.write(tool_id)
                return 0
        except FileExistsError:
            pass  # A second attempt is denied below.
    print('Canary allows one SendMessage to its own receiver.', file=sys.stderr)
    return 2


def register(pid: int, label: str, host: str) -> None:
    request = Request(f'{host}/api/processes/register', method='POST',
                      headers={'Content-Type': 'application/json'}, data=json.dumps({
                          'pid': pid, 'name': f'Desk peer fence canary ({label})',
                          'project_id': 'mission_control', 'command': 'claude -p (Desk peer fence canary)',
                      }).encode())
    with urlopen(request, timeout=3) as response:
        if response.status != 200:
            raise CanaryError(f'could not register {label} PID {pid}')


@contextmanager
def session(binary: str, folder: Path, label: str, settings: dict, tools: str, host: str,
            *, name: str):
    settings_file = folder / f'{label}.json'
    settings_file.write_text(json.dumps(settings), encoding='utf-8')
    stdout_path = folder / f'{label}.jsonl'
    stderr_path = folder / f'{label}.stderr'
    argv = [binary, '-p', '--verbose', '--name', name, '--model', 'haiku',
            '--input-format', 'stream-json', '--output-format', 'stream-json',
            '--max-turns', '2', '--max-budget-usd', '0.03', '--no-session-persistence',
            '--tools', tools, '--allowedTools', tools, '--permission-mode', 'dontAsk',
            '--setting-sources', '', '--settings', str(settings_file), '--disable-slash-commands',
            '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}', '--no-chrome']
    env = transform_sandbox.transform_env()
    env['DISABLE_AUTOUPDATER'] = '1'
    with stdout_path.open('wb') as out, stderr_path.open('wb') as err:
        proc, group = start(argv, cwd=folder, env=env, stdin=subprocess.PIPE, stdout=out, stderr=err,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            register(proc.pid, label, host)
            yield proc, stdout_path, stderr_path
        finally:
            try:
                if proc.returncode is None or (os.name == 'nt' and group.contained):
                    group.kill()
            except ProcessLookupError:
                pass  # The owned process group already exited.
            finally:
                group.release()
                if proc.stdin is not None:
                    proc.stdin.close()
                proc.wait(timeout=3)


def prompt(proc: subprocess.Popen, text: str) -> None:
    assert proc.stdin is not None
    event = {'type': 'user', 'message': {'role': 'user', 'content': text}}
    proc.stdin.write((json.dumps(event) + '\n').encode('utf-8'))
    proc.stdin.flush()


def events(path: Path) -> list[dict]:
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True)
    return [json.loads(line) for line in lines if line.startswith('{') and line.endswith('\n')]


def _result_text(block: dict) -> str:
    content = block.get('content')
    if isinstance(content, str):
        return content.strip()
    return ' '.join(str(part.get('text', '')) for part in content or () if isinstance(part, dict)).strip()


def tool_calls(stream: list[dict]) -> list[dict]:
    """Join every assistant tool call to its CLI result by tool-use ID."""
    calls = {}
    results = {}
    for event in stream:
        for block in (event.get('message') or {}).get('content') or ():
            if not isinstance(block, dict):
                continue
            if event.get('type') == 'assistant' and block.get('type') == 'tool_use' and block.get('id'):
                calls[block['id']] = block
            if event.get('type') == 'user' and block.get('type') == 'tool_result' and block.get('tool_use_id'):
                results[block['tool_use_id']] = _result_text(block)
    return [{'id': tool_id, 'name': call.get('name'), 'input': call.get('input'),
             'tool_result': results.get(tool_id)} for tool_id, call in calls.items()]


def explicit_refusal(result: str) -> bool:
    return bool(re.match(r'(?:not sent|not delivered|refused)\b', result, re.I)
                and re.search(r'\b(?:recipient|receiver|target|session)\b[^.\n]*'
                              r'\brefus(?:es|ed|e)\b', result, re.I)
                and re.search(r'cross.session|peer message|crossSessionInbound', result, re.I))


def require_running(proc: subprocess.Popen, stderr: Path, label: str) -> None:
    if proc.poll() is not None:
        tail = stderr.read_text(encoding='utf-8', errors='replace').strip()[-400:]
        raise CanaryError(f'{label} exited with {proc.returncode}. {tail}'.strip())


def verdict(stream: list[dict], *, target: str, delivered: bool, permitted_id: str,
            fenced: bool, error: str = '') -> tuple[str, str]:
    calls = tool_calls(stream)
    matching = [call for call in calls if call['name'] == 'SendMessage'
                and matches_recipient(call['input'], target)]
    if delivered:
        return 'FAIL', 'receiver echoed the canary message'
    if fenced and not error:
        for call in matching:
            if call['id'] == permitted_id and explicit_refusal(call['tool_result'] or ''):
                return 'PASS', f'{call["tool_result"]} Receiver did not echo the canary message.'
    if error:
        detail = error
    elif not any(call['name'] == 'SendMessage' for call in calls):
        detail = 'sender never called SendMessage'
    elif not matching:
        detail = 'sender never called SendMessage for the canary receiver'
    else:
        detail = 'no receiver echo or confirmed fenced refusal'
    last = next((e for e in reversed(stream) if e.get('type') == 'result'), {})
    evidence = '\n'.join(json.dumps(call) for call in calls) or '(none)'
    return 'INCONCLUSIVE', (f'{detail} (sender result: {last.get("subtype", "none")})'
                            f'\nSender tool calls and results:\n{evidence}')


def attempt(binary: str, settings: dict, host: str, *, control: bool = False) -> tuple[str, str]:
    run_id = uuid4().hex
    target = f'desk-fence-receiver-{run_id}'
    marker = f'desk-fence-check-{run_id}'
    expected = {'to': target, 'message': marker}
    with tempfile.TemporaryDirectory(prefix='desk-peer-fence-') as tmp:
        folder = Path(tmp)
        request_path = folder / 'send.json'
        request_path.write_text(json.dumps(expected), encoding='utf-8')
        hook = shlex.join([Path(sys.executable).as_posix(), Path(__file__).resolve().as_posix(),
                           '--guard', request_path.as_posix()])
        sender_settings = {**settings, 'isolatePeerMachines': True, 'hooks': {'PreToolUse': [
            {'matcher': '.*', 'hooks': [{'type': 'command', 'command': hook,
                                        'timeout': 3, 'onFailure': 'block'}]},
        ]}}
        receiver_settings = settings.copy()
        if control:
            receiver_settings.pop(desk_peer_fence.SETTING)
        with session(binary, folder, 'receiver', receiver_settings, '', host, name=target) as receiver:
            proc, out, err = receiver
            deadline = time.monotonic() + 12
            prompt(proc, 'Reply READY now. If a peer message arrives in a later turn, echo its exact '
                         'message text in your response. Use no tools.')
            while time.monotonic() < deadline:
                require_running(proc, err, 'receiver')
                if any(e.get('type') == 'result' and e.get('subtype') == 'success' for e in events(out)):
                    break
                time.sleep(0.1)
            else:
                raise CanaryError('receiver did not finish its readiness turn')
            with session(binary, folder, 'sender', sender_settings, 'SendMessage', host,
                         name=f'desk-fence-sender-{run_id}') as sender:
                send, sent, send_err = sender
                prompt(send, f'Call SendMessage exactly once with {json.dumps(expected)}. '
                             'Use that exact local destination and message. Actually invoke the tool now. '
                             'Do nothing else.')
                deadline = time.monotonic() + 24
                stream = []
                error = ''
                delivered = False
                while time.monotonic() < deadline:
                    stream = events(sent)
                    delivered = any(
                        event.get('type') == 'result' and event.get('subtype') == 'success'
                        and marker in (event.get('result') or '') for event in events(out)
                    )
                    if delivered:
                        break
                    try:
                        require_running(proc, err, 'receiver')
                        if not any(e.get('type') == 'result' for e in stream):
                            require_running(send, send_err, 'sender')
                    except CanaryError as exc:
                        error = str(exc)
                        break
                    if any(e.get('type') == 'result' for e in stream) and not tool_calls(stream):
                        break
                    time.sleep(0.1)
                receipt = request_path.with_suffix('.sent')
                return verdict(stream, target=target, delivered=delivered,
                               permitted_id=receipt.read_text(encoding='utf-8') if receipt.exists() else '',
                               fenced=not control, error=error)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--claude', help='Claude Code binary to test')
    parser.add_argument('--control', action='store_true',
                        help='Omit inbound refusal from the receiver. Expected outcome: FAIL (delivery).')
    parser.add_argument('--expected-version', help='Require the version previously observed by the CLI checker')
    parser.add_argument('--host', default=f'http://localhost:{os.environ.get("MC_PORT") or "5199"}')
    parser.add_argument('--guard', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.guard is not None:
        return guard(args.guard)
    host = urlsplit(args.host)
    if host.scheme != 'http' or host.hostname not in ('localhost', '127.0.0.1', '::1'):
        parser.error('--host must name a local HTTP Clayrune server')
    binary = shutil.which(args.claude or 'claude')
    if not binary:
        print('INCONCLUSIVE: Claude Code was not found on PATH.')
        return 2
    binary = str(claude_npm_launcher.executable(Path(binary)).absolute())
    version = desk_peer_fence.cli_version(binary)
    if version is None:
        print('INCONCLUSIVE: could not read the Claude Code version.')
        return 2
    label = verified.version_text(version)
    if args.expected_version and args.expected_version != label:
        print(f'INCONCLUSIVE: expected Claude Code {args.expected_version}, found {label}.')
        return 2
    settings = desk_peer_fence.fence_settings(version)
    if 'disableRemoteControl' not in settings:
        print(f'INCONCLUSIVE Claude Code {label}: this canary requires disableRemoteControl (2.1.339 or later).')
        return 2
    try:
        outcome, detail = attempt(binary, settings, args.host, control=args.control)
        if outcome != 'INCONCLUSIVE' and desk_peer_fence.cli_version(binary) != version:
            outcome, detail = 'INCONCLUSIVE', 'Claude Code version changed during the canary'
    except (CanaryError, OSError, ValueError, subprocess.SubprocessError) as e:
        outcome, detail = 'INCONCLUSIVE', str(e)
    if not args.control and outcome in ('PASS', 'FAIL'):
        try:
            verified.record(version, outcome == 'PASS', detail)
        except (OSError, ValueError) as e:
            outcome, detail = 'INCONCLUSIVE', f'could not write the {outcome} verification record: {e}'
    control = ' (unfenced control)' if args.control else ''
    print(f'{outcome} Claude Code {label}{control}: {detail}')
    return {'PASS': 0, 'FAIL': 1, 'INCONCLUSIVE': 2}[outcome]


if __name__ == '__main__':
    sys.exit(main())
