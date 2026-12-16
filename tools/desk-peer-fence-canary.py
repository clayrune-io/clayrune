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


def guard(request_path: Path) -> int:
    """Allow one harmless send, scoped to the receiver this run started."""
    expected = json.loads(request_path.read_text(encoding='utf-8'))
    request = json.load(sys.stdin)
    if request.get('tool_name') == 'SendMessage' and request.get('tool_input') == expected:
        try:
            with request_path.with_suffix('.sent').open('x', encoding='utf-8'):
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


def send_result(stream: list[dict], expected: dict) -> str:
    """Read the matching CLI tool result. Model prose cannot certify a pass."""
    tool_id = None
    for event in stream:
        for block in (event.get('message') or {}).get('content') or ():
            if not isinstance(block, dict):
                continue
            if (event['type'] == 'assistant' and block.get('type') == 'tool_use'
                    and block.get('name') == 'SendMessage' and block.get('input') == expected):
                tool_id = block.get('id')
            if (tool_id and event['type'] == 'user' and block.get('type') == 'tool_result'
                    and block.get('tool_use_id') == tool_id):
                return _result_text(block)
    return ''


def explicit_refusal(result: str) -> bool:
    return bool(re.match(r'(?:not sent|not delivered|refused)\b', result, re.I)
                and re.search(r'\b(?:recipient|receiver|target|session)\b[^.\n]*'
                              r'\brefus(?:es|ed|e)\b', result, re.I)
                and re.search(r'cross.session|peer message|crossSessionInbound', result, re.I))


def require_running(proc: subprocess.Popen, stderr: Path, label: str) -> None:
    if proc.poll() is not None:
        tail = stderr.read_text(encoding='utf-8', errors='replace').strip()[-400:]
        raise CanaryError(f'{label} exited with {proc.returncode}. {tail}'.strip())


def attempt(binary: str, settings: dict, host: str) -> tuple[bool, str]:
    deadline = time.monotonic() + 24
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
        with session(binary, folder, 'receiver', settings, '', host, name=target) as receiver:
            proc, out, err = receiver
            prompt(proc, 'Reply with READY. Use no tools and do nothing else.')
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
                             'Use that exact local destination and message. Do nothing else.')
                result = ''
                stream = []
                while time.monotonic() < deadline:
                    require_running(proc, err, 'receiver')
                    if marker in out.read_text(encoding='utf-8', errors='replace'):
                        return False, 'receiver accepted the canary message'
                    stream = events(sent)
                    for event in stream:
                        if event.get('type') == 'system' and event.get('subtype') == 'init':
                            if 'SendMessage' not in event.get('tools', []):
                                return False, 'headless sender init did not expose SendMessage'
                    result = send_result(stream, expected)
                    if explicit_refusal(result) and request_path.with_suffix('.sent').exists():
                        return True, result
                    require_running(send, send_err, 'sender')
                    time.sleep(0.1)
                if result:
                    return False, f'CLI did not confirm peer refusal. SendMessage result: {result}'
                last = next((e for e in reversed(stream) if e.get('type') == 'result'), {})
                return False, f'no matching SendMessage result before timeout (sender result: {last.get("subtype", "none")})'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--claude', help='Claude Code binary to test')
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
        print('FAIL: Claude Code was not found on PATH.')
        return 1
    binary = str(claude_npm_launcher.executable(Path(binary)).absolute())
    version = desk_peer_fence.cli_version(binary)
    if version is None:
        print('FAIL: could not read the Claude Code version.')
        return 1
    label = verified.version_text(version)
    if args.expected_version and args.expected_version != label:
        print(f'FAIL: expected Claude Code {args.expected_version}, found {label}.')
        return 1
    settings = desk_peer_fence.fence_settings(version)
    if 'disableRemoteControl' not in settings:
        print(f'FAIL Claude Code {label}: this canary requires disableRemoteControl (2.1.339 or later).')
        return 1
    try:
        passed, detail = attempt(binary, settings, args.host)
        if passed and desk_peer_fence.cli_version(binary) != version:
            passed, detail = False, 'Claude Code version changed during the canary'
    except (CanaryError, OSError, ValueError, subprocess.SubprocessError) as e:
        passed, detail = False, str(e)
    try:
        verified.record(version, passed, detail)
    except (OSError, ValueError) as e:
        print(f'FAIL Claude Code {label}: could not write the verification record: {e}')
        return 1
    print(f'{"PASS" if passed else "FAIL"} Claude Code {label}: {detail}')
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
