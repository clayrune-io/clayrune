"""Finds every place in Clayrune's own source that starts a program or opens a
network connection (dac7c0e5). Used by tests/test_run_ledger_bypass.py, which
compares the result with the reviewed list in run_ledger_call_sites.txt.

A start whose program is written out and is not a vendor CLI (`['git', ...]`) is
left out: nobody has to review it. Everything else is a site.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterator, NamedTuple

from mc import run_ledger, run_ledger_spawn_watch

ROOT = Path(__file__).resolve().parent.parent
_SPAWN_ATTRS = {'Popen', 'check_output', 'check_call', 'getoutput', 'getstatusoutput',
                'create_subprocess_exec', 'create_subprocess_shell', 'posix_spawn', 'execv', 'execve',
                'execvp', 'execvpe', 'startfile'}
_SPAWN_CALLS = {'subprocess.run', 'subprocess.call', '_subprocess.run', '_subprocess.call', 'sp.run',
                'os.system', 'os.popen', 'pty.fork', 'os.forkpty'}
_NET_ATTRS = {'urlopen', 'build_opener', 'HTTPSConnection', 'HTTPConnection', 'create_connection',
              'AsyncClient', 'websocket_connect'}
_NET_MODULES = {'requests', 'httpx', 'aiohttp', 'websockets', 'openai', 'anthropic', 'genai'}
_NET_VERBS = {'get', 'post', 'put', 'patch', 'delete', 'head', 'request', 'stream', 'Session', 'Client',
              'ClientSession', 'connect', 'OpenAI', 'Anthropic'}
VENDOR_HOSTS = ('api.anthropic.com', 'api.openai.com', 'chatgpt.com', 'generativelanguage.googleapis.com',
                'aiplatform.googleapis.com', 'higgsfield.ai', 'dashscope', 'openrouter.ai', 'api.x.ai',
                'api.mistral.ai', 'api.groq.com', 'api.deepseek.com', 'api.elevenlabs.io')


class Site(NamedTuple):
    kind: str           # spawn | net
    key: str            # path::Class.function
    line: int
    recorded: bool      # inside `run_ledger.record(...)`, a traced engine method or the chat boundary


def sources() -> list[Path]:
    return [*(p for folder in ('mc', 'steward', 'beacon') for p in sorted((ROOT / folder).rglob('*.py'))),
            ROOT / 'server.py', ROOT / 'app.py']


def _kind(call: ast.Call) -> str:
    name = ast.unparse(call.func)
    head, _, last = name.rpartition('.')
    if last in _SPAWN_ATTRS or name in _SPAWN_CALLS or name.endswith('PtyProcess.spawn'):
        return 'spawn'
    if last in _NET_ATTRS or (head.lstrip('_') in _NET_MODULES and last in _NET_VERBS):
        return 'net'
    return ''


def _harmless_literal(call: ast.Call) -> bool:
    """The program is spelled out here and no vendor CLI is in it."""
    first = call.args[0] if call.args else None
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return run_ledger_spawn_watch.identify(None, first.value) is None
    if not isinstance(first, (ast.List, ast.Tuple)) or not first.elts:
        return False
    if not (isinstance(first.elts[0], ast.Constant) and isinstance(first.elts[0].value, str)):
        return False
    program = run_ledger_spawn_watch._program(first.elts[0].value)[1]
    if program in run_ledger_spawn_watch._LAUNCHERS | run_ledger_spawn_watch._SHELLS:
        # `cmd /c <something>`: harmless only when every word is written out.
        if not all(isinstance(e, ast.Constant) for e in first.elts):
            return False
    words = [e.value if isinstance(e, ast.Constant) else '' for e in first.elts]
    return run_ledger_spawn_watch.identify(None, words) is None


def _records(node: ast.AST) -> bool:
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return any(isinstance(i.context_expr, ast.Call)
                   and ast.unparse(i.context_expr.func).endswith('run_ledger.record') for i in node.items)
    if isinstance(node, ast.Call):
        return ast.unparse(node.func).endswith('run_ledger_chat.starting')
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return any(ast.unparse(d).endswith('run_ledger_chat.boundary') for d in node.decorator_list)
    return False


def _walk(node: ast.AST, path: str, names: list[str], recorded: bool) -> Iterator[Site]:
    for child in ast.iter_child_nodes(node):
        inner, now = names, recorded or _records(child)
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            inner = names + [child.name]
            if (isinstance(node, ast.ClassDef) and path == 'mc/agent_runtime.py'
                    and node.name.endswith('Runtime') and child.name in run_ledger.TRACED_METHODS):
                now = True              # AgentRuntime.__init_subclass__ wraps it
        if isinstance(child, ast.Call):
            kind = _kind(child)
            if kind and not (kind == 'spawn' and _harmless_literal(child)):
                yield Site(kind, f"{path}::{'.'.join(names) or '<module>'}", child.lineno, now)
        yield from _walk(child, path, inner, now)


def sites_in(source: str, path: str) -> list[Site]:
    return list(_walk(ast.parse(source), path, [], False))


def all_sites() -> list[Site]:
    found = []
    for path in sources():
        found += sites_in(path.read_text(encoding='utf-8-sig'), path.relative_to(ROOT).as_posix())
    return found


def files_naming_a_vendor_host() -> set[str]:
    """Files with a vendor API host in a string that is not a docstring."""
    out = set()
    for path in sources():
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
        if any(isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in prose
               and any(h in n.value for h in VENDOR_HOSTS) for n in ast.walk(tree)):
            out.add(path.relative_to(ROOT).as_posix())
    return out
