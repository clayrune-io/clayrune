#!/usr/bin/env python3
"""Verify native peer refusal against an unfenced control using temporary local sessions."""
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


NOTICE_PREFIX = '[Cross-session delivery notice]'
SYSTEM_REMINDER = '<system-reminder>'
WAIT_FOR_SEND = 24
WAIT_FOR_NOTICE = 45
NOTICE_ID = re.compile(r'\b(?:msg[_ -]?id|message[_ -]?id)\b["\x27`]?\s*(?:[:=#]\s*)?'
                       r'["\x27`]?([\w-]+)', re.I)
UUID = re.compile(r'\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b', re.I)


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
            and call.get('summary', expected['message']) == expected['message']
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
    if label == 'sender':
        argv.append('--replay-user-messages')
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


def enqueue_id(call: dict) -> str:
    try:
        result = json.loads(call['tool_result'] or 'null')
    except ValueError:
        return ''
    if isinstance(result, dict) and result.get('success') is True and isinstance(result.get('msg_id'), str):
        return result['msg_id']
    return ''


def delivery_notices(stream: list[dict]) -> list[str]:
    """Read CLI-supplied user text, excluding model text and the tool's enqueue result."""
    notices = []
    for event in stream:
        if event.get('type') != 'user':
            continue
        content = (event.get('message') or {}).get('content')
        texts = [content] if isinstance(content, str) else [
            block.get('text') for block in content or ()
            if isinstance(block, dict) and block.get('type') == 'text'
        ]
        notices.extend(value for value in texts if isinstance(value, str)
                       and value.lstrip().removeprefix(SYSTEM_REMINDER).lstrip().startswith(NOTICE_PREFIX))
    return notices


def confirms_refusal(notice: str, msg_id: str, target: str, marker: str) -> bool:
    # A notice for a different ID cannot qualify through the text fallback.
    ids = NOTICE_ID.findall(notice) or UUID.findall(notice)
    if ids:
        if set(ids) != {msg_id}:
            return False
    elif not all(re.search(rf'(?<![\w-]){re.escape(token)}(?![\w-])', notice) for token in (target, marker)):
        return False
    body = notice.lstrip().removeprefix(SYSTEM_REMINDER).lstrip()
    body = body.removeprefix(NOTICE_PREFIX).lstrip(' :\r\n')
    # Claude Code's local refusal receipt uses this wording. Holds and drops
    # can also say "not delivered", so require the explicit refusal reason.
    if re.search(r'\b(?:is not accepting|does not accept) cross-session messages\b'
                 r'[^.\n]*\brefuses them\b', body, re.I):
        return True
    return bool(re.search(r'\Arefused(?:\s*[:(]|\s+message\b|\s*$)'
                          r'|\b(?:refused (?:your|the|this) (?:cross.session )?message'
                          r'|message (?:was )?refused by)\b', body, re.I)
                and not re.search(r'\b(?:if|not|never|may|might|could|would|false)\b', body, re.I))


def require_running(proc: subprocess.Popen, stderr: Path, label: str) -> None:
    if proc.poll() is not None:
        tail = stderr.read_text(encoding='utf-8', errors='replace').strip()[-400:]
        raise CanaryError(f'{label} exited with {proc.returncode}. {tail}'.strip())


def verdict(stream: list[dict], *, target: str, marker: str, delivered: bool,
            permitted_id: str, fenced: bool, error: str = '',
            window_elapsed: bool = False) -> tuple[str, str]:
    calls = tool_calls(stream)
    matching = [call for call in calls if call['name'] == 'SendMessage'
                and matches_recipient(call['input'], target)]
    notices = delivery_notices(stream)
    notice_log = '\nSender delivery notices:\n' + ('\n'.join(notices) or '(none)')
    if delivered:
        return 'FAIL', 'receiver echoed the canary message' + (notice_log if notices else '')
    if fenced and not error:
        for call in matching:
            msg_id = enqueue_id(call) if call['id'] == permitted_id else ''
            if msg_id and any(confirms_refusal(notice, msg_id, target, marker) for notice in notices):
                return 'PASS', f'receiver did not echo the canary message (msg_id {msg_id})' + notice_log
        # Differential evidence (Dave, 2026-12-15): 2.1.347 sends no delivery notice
        # for a refused message. main() runs this only after the unfenced control in
        # the same run echoed, so a send that was enqueued and then stayed unechoed
        # for the whole post-enqueue window counts as refused.
        if window_elapsed:
            for call in matching:
                msg_id = enqueue_id(call) if call['id'] == permitted_id else ''
                if msg_id:
                    return 'PASS', (f'enqueued (msg_id {msg_id}) and not echoed for {WAIT_FOR_NOTICE}s '
                                    'while the unfenced control in this run echoed' + notice_log)
    if error:
        detail = error
    elif not any(call['name'] == 'SendMessage' for call in calls):
        detail = 'sender never called SendMessage'
    elif not matching:
        detail = 'sender never called SendMessage for the canary receiver'
    else:
        detail = 'no receiver echo or correlated refusal notice'
    last = next((e for e in reversed(stream) if e.get('type') == 'result'), {})
    evidence = '\n'.join(json.dumps(call) for call in calls) or '(none)'
    return 'INCONCLUSIVE', (f'{detail} (sender result: {last.get("subtype", "none")})'
                            f'\nSender tool calls and results:\n{evidence}{notice_log}')


def attempt(binary: str, settings: dict, host: str, *, control: bool = False) -> tuple[str, str]:
    run_id = uuid4().hex
    target = f'desk-fence-receiver-{run_id}'
    marker = f'desk-fence-check-{run_id}'
    expected = {'to': target, 'message': marker, 'summary': marker}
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
                deadline = time.monotonic() + WAIT_FOR_SEND
                receipt = request_path.with_suffix('.sent')
                permitted_id = ''
                enqueued = False
                window_elapsed = False
                stream = []
                error = ''
                delivered = False
                while True:
                    stream = events(sent)
                    delivered = any(
                        event.get('type') == 'result' and event.get('subtype') == 'success'
                        and marker in (event.get('result') or '') for event in events(out)
                    )
                    if delivered:
                        break
                    if not permitted_id and receipt.exists():
                        permitted_id = receipt.read_text(encoding='utf-8')
                    calls = tool_calls(stream)
                    if not control and not enqueued and any(
                        call['id'] == permitted_id and enqueue_id(call) for call in calls
                    ):
                        # A slow send still gets a full, bounded post-enqueue window.
                        enqueued = True
                        deadline = time.monotonic() + WAIT_FOR_NOTICE
                    try:
                        require_running(proc, err, 'receiver')
                        require_running(send, send_err, 'sender')
                    except CanaryError as exc:
                        error = str(exc)
                        break
                    if any(e.get('type') == 'result' for e in stream) and not calls:
                        break
                    if time.monotonic() >= deadline:
                        window_elapsed = enqueued
                        break
                    time.sleep(0.1)
                return verdict(stream, target=target, marker=marker, delivered=delivered, permitted_id=permitted_id,
                               fenced=not control, error=error, window_elapsed=window_elapsed)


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
        try:
            control, detail = attempt(binary, settings, args.host, control=True)
        except (CanaryError, OSError, ValueError, subprocess.SubprocessError) as e:
            control, detail = 'INCONCLUSIVE', str(e)
        print(f'{control} Claude Code {label} (unfenced control): {detail}', flush=True)
        if control != 'FAIL':
            print(f'INCONCLUSIVE Claude Code {label}: control did not detect delivery')
            return 2
        if desk_peer_fence.cli_version(binary) != version:
            print(f'INCONCLUSIVE Claude Code {label}: Claude Code version changed during the control')
            return 2
        outcome, detail = attempt(binary, settings, args.host)
        if outcome != 'INCONCLUSIVE' and desk_peer_fence.cli_version(binary) != version:
            outcome, detail = 'INCONCLUSIVE', 'Claude Code version changed during the canary'
    except (CanaryError, OSError, ValueError, subprocess.SubprocessError) as e:
        outcome, detail = 'INCONCLUSIVE', str(e)
    if outcome in ('PASS', 'FAIL'):
        try:
            verified.record(version, outcome == 'PASS', detail)
        except (OSError, ValueError) as e:
            detail += f'\nCould not write the {outcome} verification record: {e}'
            if outcome == 'PASS':
                outcome = 'INCONCLUSIVE'
    print(f'{outcome} Claude Code {label}: {detail}')
    return {'PASS': 0, 'FAIL': 1, 'INCONCLUSIVE': 2}[outcome]


if __name__ == '__main__':
    sys.exit(main())
