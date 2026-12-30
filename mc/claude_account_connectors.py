"""Read Claude's native connector inventory and preserve its transport in strict launches."""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from queue import Queue
from typing import Any, Mapping
from urllib.parse import quote, urlsplit

from mc.core import _log
from mc.provider_env_scope import claude_child_env

DISABLED_FIELD = 'disabled_claude_account_connectors'
_MAX_WAIT = 12
_FRESH_FOR = 120
_RETRY_AFTER = 15


@dataclass(frozen=True)
class Connector:
    name: str
    state: str
    connector_id: str
    url: str

    def launch_config(self) -> dict[str, str]:
        return {'type': 'claudeai-proxy', 'id': self.connector_id, 'url': self.url}


def _parse_status(servers: list[dict[str, Any]]) -> tuple[Connector, ...]:
    records = []
    for server in servers:
        if not isinstance(server, dict):
            continue
        name, config = server.get('name'), server.get('config')
        if not isinstance(name, str) or not name.startswith('claude.ai '):
            continue
        if not isinstance(config, dict) or config.get('type') != 'claudeai-proxy':
            continue
        connector_id, url = config.get('id'), config.get('url')
        if not isinstance(connector_id, str) or not connector_id or not isinstance(url, str):
            continue
        try:
            parsed = urlsplit(url)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None:
                continue
        except ValueError:
            continue
        status = server.get('status')
        states = {'connected': 'connected', 'needs-auth': 'needs_sign_in', 'pending': 'checking'}
        state = states.get(status, 'unavailable') if isinstance(status, str) else 'unavailable'
        records.append(Connector(name, state, connector_id, url))
    return tuple(sorted(records, key=lambda record: record.name.casefold()))


def _probe(binary: str) -> tuple[Connector, ...]:
    # Stream control requests ask the CLI for status without sending a model
    # message, calling a connector tool, persisting a chat, or starting sign-in.
    # The account inventory needs the user settings source. A fresh directory
    # excludes project hooks/config. Use Claude's policy to filter stdio before
    # startup and keep local server definitions out of the resulting catalogue.
    from mc import mcp

    denied = [{'serverName': name} for name in mcp._read_global_servers()]
    command = [binary, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json',
               '--verbose', '--no-chrome', '--no-session-persistence', '--tools', '',
               '--setting-sources', 'user', '--settings', json.dumps({
                   'allowedMcpServers': [{'serverUrl': 'https://*/*'}], 'deniedMcpServers': denied,
               })]
    with tempfile.TemporaryDirectory(prefix='clayrune-connectors-') as cwd, subprocess.Popen(
        command, cwd=cwd, env=claude_child_env(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding='utf-8', errors='replace',
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    ) as process:
        assert process.stdin is not None and process.stdout is not None
        stdin, stdout = process.stdin, process.stdout
        responses: Queue[str | None] = Queue()

        def read_responses() -> None:
            try:
                for line in stdout:
                    responses.put(line)
            finally:
                responses.put(None)

        reader = threading.Thread(target=read_responses, daemon=True)
        reader.start()
        deadline = time.monotonic() + _MAX_WAIT

        def request(subtype: str) -> dict[str, Any]:
            stdin.write(json.dumps({'type': 'control_request', 'request_id': subtype,
                                    'request': {'subtype': subtype}}) + '\n')
            stdin.flush()
            while time.monotonic() < deadline:
                line = responses.get(timeout=max(0, deadline - time.monotonic()))
                if line is None:
                    break
                message = json.loads(line)
                response = message.get('response', {})
                if message.get('type') == 'control_response' and response.get('request_id') == subtype:
                    if response.get('subtype') == 'success' and isinstance(response.get('response'), dict):
                        return response['response']
                    break
            raise RuntimeError(f'Claude did not return {subtype} metadata')

        try:
            request('initialize')
            while True:
                servers = request('mcp_status').get('mcpServers')
                if not isinstance(servers, list):
                    raise ValueError('invalid Claude MCP status response')
                records = _parse_status(servers)
                if all(record.state != 'checking' for record in records) or time.monotonic() + 1 >= deadline:
                    return records
                time.sleep(0.25)
        finally:
            stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            reader.join(timeout=1)


_lock = threading.Lock()
_records: tuple[Connector, ...] = ()
_state = 'loading'
_expires = 0.0
_refreshing = False


def _refresh(binary: str) -> None:
    global _records, _state, _expires, _refreshing
    try:
        if not binary:
            from mc.agent_runtime import ClaudeRuntime
            binary = ClaudeRuntime().resolve_binary_str()
        records = _probe(binary)
        state, ttl = 'ready', _FRESH_FOR
    except Exception as exc:
        # Every failure must clear _refreshing, or the inventory never refreshes
        # again. Launches keep the last good inventory through a failed check.
        _log(f'[claude-connectors] inventory unavailable ({type(exc).__name__}: {exc})', flush=True)
        records, state, ttl = _records, 'unavailable', _RETRY_AFTER
    with _lock:
        _records, _state, _expires, _refreshing = records, state, time.monotonic() + ttl, False


def catalogue(binary: str = '') -> tuple[str, tuple[Connector, ...]]:
    """Return an in-process snapshot, scheduling at most one background refresh."""
    global _refreshing
    with _lock:
        if not _refreshing and time.monotonic() >= _expires:
            _refreshing = True
            threading.Thread(target=_refresh, args=(binary,), daemon=True).start()
        return _state, _records


def has_local_selection(project: Mapping[str, Any]) -> bool:
    return isinstance(project.get('enabled_mcp_servers'), list)


def disabled_names(project: Mapping[str, Any]) -> set[str]:
    values = project.get(DISABLED_FIELD)
    return {name for name in values if isinstance(name, str)} if isinstance(values, list) else set()


def discovery_hint(project_id: str, engine: str, port: int) -> str:
    instruction = 'Before saying you cannot open or read something, check your tools (ToolSearch if available) and '
    path = f'GET http://localhost:{port}/api/project/{quote(project_id, safe="")}/connectors?engine={quote(engine, safe="")}'
    message = instruction + path + '. Check availability for your session.'
    if len(message.encode('utf-8')) < 300:
        return message
    return instruction + 'GET /api/project/<your-project-id>/connectors?engine=<your-engine>.'


def launch_args(cmd: list[str], trigger_type: str | None, project: Mapping[str, Any], *,
                incognito: bool = False, task: str | None = None) -> list[str]:
    from mc.distiller import is_unattended_session

    if (is_unattended_session(task, trigger_type) or incognito or project.get('_is_incognito_project')
            or not has_local_selection(project) or '--strict-mcp-config' not in cmd):
        return cmd
    position = cmd.index('--mcp-config') + 1
    payload = json.loads(cmd[position])
    servers = payload['mcpServers']
    disabled = disabled_names(project)
    _, records = catalogue(cmd[0])
    additions = {record.name: record.launch_config() for record in records
                 if record.name not in disabled and record.name not in servers}
    if not additions:
        return cmd
    servers.update(additions)
    result = list(cmd)
    result[position] = json.dumps(payload, ensure_ascii=True, separators=(',', ':'))
    return result
