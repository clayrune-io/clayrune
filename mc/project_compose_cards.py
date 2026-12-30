"""Read the small amount of chat history needed to identify a user's project."""
from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import gettempdir
from typing import Callable

from mc import agent_runtime
from mc.harness_text import strip_system_reminders
from mc.project_compose_redaction import excerpt
from mc.project_import_scan import encode_claude_path, is_agent_worktree

_MESSAGE_BYTES = 2 * 1024**2
_SAMPLE = 2
_EXCERPT = 320
_FILE_TOOLS = {'read', 'write', 'edit', 'multiedit', 'notebookedit', 'glob', 'grep', 'apply_patch'}
_PATCH_FILE = re.compile(r'^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$', re.M)
_CONTEXT = re.compile(r'\A\s*<(?:environment_context|user_instructions|permissions instructions|system-reminder)\b')
_CODEX_CONTEXT = re.compile(r'<(external_codex_apps_[a-z0-9_]+|environment_context)(?:\s[^>]*)?>'
                            r'[\s\S]*?(?:</\1\s*>|\Z)', re.I)
_IMAGE_TAG = re.compile(r'</?image\b[^>]*>', re.I)
_CODEX_OUTPUT = re.compile(r'"payload"\s*:\s*\{\s*"type"\s*:\s*"(?:function_call_output|custom_tool_call_output|reasoning)"')
_CODEX_ROLE = re.compile(r'"role"\s*:\s*"user"')
_CONTINUATION = ('This session is being continued', 'Caveat: The messages below',
                 '=== Prior conversation', '# AGENTS.md instructions')


class ScanCancelled(Exception):
    """The caller cancelled the scan before receiving a complete inventory."""


@dataclass(frozen=True)
class ChatCard:
    started: str = ''
    last_folder: str = ''
    first_date: str = ''
    last_date: str = ''
    message_count: int = 0
    title: str = ''
    first: tuple[str, ...] = ()
    last: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    remote: str = ''
    excluded: str = ''


def _string(value: object) -> str:
    return value if isinstance(value, str) else ''


def _text(content: object) -> str:
    if not isinstance(content, list):
        return _string(content)
    return '\n'.join(_string(part.get('text')) for part in content if isinstance(part, dict)
                     and part.get('type') in ('text', 'input_text'))


def _typed(content: object, *, codex: bool = False) -> str:
    text = strip_system_reminders(_text(content)).strip()
    if codex:
        text = _IMAGE_TAG.sub('', _CODEX_CONTEXT.sub('', text)).strip()
    if '## My request for Codex:' in text:
        text = text.split('## My request for Codex:', 1)[1].strip()
    text = agent_runtime.strip_injected_preamble(text)
    if _CONTEXT.match(text) or text.startswith(_CONTINUATION) or agent_runtime.is_nonuser_message(text):
        return ''
    return text


def _codex_helper(meta: dict) -> bool:
    from mc.codex_project_membership import recorded_helper

    source = meta.get('source')
    cwd = Path(_string(meta.get('cwd')))
    transform = Path(gettempdir()) / 'clayrune-transform-isolation' / 'codex-cwd'
    # Clayrune also implements ordinary, human-initiated chats with codex exec.
    # A headless launcher alone is not evidence that the chat was a helper.
    return recorded_helper(None, source) or cwd == transform


@dataclass
class _Read:
    folder_name: str
    started: str = ''
    last_folder: str = ''
    first_date: str = ''
    last_date: str = ''
    message_count: int = 0
    title: str = ''
    first: list[str] = field(default_factory=list)
    last: deque[str] = field(default_factory=lambda: deque(maxlen=_SAMPLE))
    paths: dict[str, None] = field(default_factory=dict)
    remote: str = ''
    assistant_ids: set[str] = field(default_factory=set)

    def folder(self, value: object, *, workspace: bool) -> None:
        path = _string(value)
        if not path or '\x00' in path:
            return
        if not self.started or workspace and encode_claude_path(path).lower() == self.folder_name:
            self.started = path
        self.last_folder = path

    def message(self, timestamp: object, content: object = None, *, codex: bool = False) -> None:
        self.message_count += 1
        stamp = _string(timestamp)
        if stamp:
            self.first_date = min(self.first_date, stamp) if self.first_date else stamp
            self.last_date = max(self.last_date, stamp)
        if text := _typed(content, codex=codex):
            if len(self.first) < _SAMPLE:
                self.first.append(text)
            else:
                self.last.append(text)

    def tool(self, name: object, args: object) -> None:
        tool = _string(name).lower()
        if tool not in _FILE_TOOLS:
            return
        if isinstance(args, str):
            if tool == 'apply_patch' and args.startswith('*** Begin Patch'):
                self.add_paths(_PATCH_FILE.findall(args))
                return
            try:
                args = json.loads(args)
            except ValueError:
                return
        if isinstance(args, dict):
            self.add_paths([_string(args.get(key)) for key in ('file_path', 'path', 'workdir', 'notebook_path')])

    def add_paths(self, values: list[str]) -> None:
        for value in values:
            if value and len(self.paths) < 12:
                self.paths[excerpt(value, 140)] = None

    def claude(self, obj: dict) -> None:
        if obj.get('isSidechain') or obj.get('isMeta'):
            return
        kind = obj.get('type')
        if kind in ('custom-title', 'ai-title'):
            self.title = excerpt(_string(obj.get('customTitle') or obj.get('aiTitle')), 120)
        message = obj.get('message')
        if kind not in ('user', 'assistant') or not isinstance(message, dict):
            return
        self.folder(obj.get('cwd'), workspace=True)
        content = message.get('content')
        if kind == 'user' and not _text(content):
            return  # tool result, not a conversation message
        message_id = _string(message.get('id')) if kind == 'assistant' else ''
        if not message_id or message_id not in self.assistant_ids:
            self.message(obj.get('timestamp'), content if kind == 'user' else None)
        if message_id:
            self.assistant_ids.add(message_id)
        if kind == 'assistant' and isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get('type') == 'tool_use':
                    self.tool(part.get('name'), part.get('input'))

    def codex(self, obj: dict) -> None:
        kind = obj.get('type')
        payload = obj.get('payload')
        if not isinstance(payload, dict):
            return
        if kind == 'session_meta':
            self.folder(payload.get('cwd'), workspace=False)
            git = payload.get('git')
            if isinstance(git, dict):
                self.remote = excerpt(_string(git.get('repository_url')), 240)
        elif kind == 'turn_context':
            self.folder(payload.get('cwd'), workspace=False)
        elif kind == 'response_item':
            item, role = payload.get('type'), payload.get('role')
            if item == 'message' and role in ('user', 'assistant'):
                self.message(obj.get('timestamp'), payload.get('content') if role == 'user' else None, codex=True)
            elif item in ('function_call', 'custom_tool_call'):
                self.tool(payload.get('name'), payload.get('arguments') or payload.get('input'))

    def card(self) -> ChatCard:
        reason = 'worktree' if is_agent_worktree(self.started) else ''
        first = tuple(excerpt(text, _EXCERPT) for text in self.first)
        last = tuple(excerpt(text, _EXCERPT) for text in self.last)
        return ChatCard(self.started, self.last_folder, self.first_date, self.last_date,
                        self.message_count, self.title or (first[0][:120] if first else ''),
                        first, last, tuple(self.paths), self.remote, reason)


def read_card(path: Path, engine: str, cancelled: Callable[[], bool]) -> ChatCard:
    read = _Read(path.parent.name.lower() if engine == 'claude' else '')
    handle = (agent_runtime.open_codex_rollout(path) if engine == 'codex'
              else path.open(encoding='utf-8', errors='replace'))
    consume = read.codex if engine == 'codex' else read.claude
    with handle:
        for number, line in enumerate(handle):
            if number % 64 == 0 and cancelled():
                raise ScanCancelled
            if engine == 'claude':
                if not read.message_count and ('=== END SESSION TRANSCRIPT ===' in line
                        and '"entrypoint":"sdk-cli"' in line):
                    return ChatCard(excluded='helper')
                if not any(kind in line for kind in ('"user"', '"assistant"', '"custom-title"', '"ai-title"')):
                    continue
            if engine == 'codex':
                header = line[:240]
                if (_CODEX_OUTPUT.search(header) or not any(kind in header for kind in (
                        '"session_meta"', '"response_item"', '"turn_context"'))):
                    continue
                if len(line) > _MESSAGE_BYTES and number and not _CODEX_ROLE.search(header):
                    continue
            elif len(line) > _MESSAGE_BYTES and number:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            if number == 0 and engine == 'codex' and obj.get('type') == 'session_meta':
                meta = obj.get('payload')
                if isinstance(meta, dict):
                    if is_agent_worktree(_string(meta.get('cwd'))):
                        return ChatCard(excluded='worktree')
                    if _codex_helper(meta):
                        return ChatCard(excluded='helper')
            if engine == 'claude' and is_agent_worktree(_string(obj.get('cwd'))):
                return ChatCard(excluded='worktree')
            consume(obj)
    return read.card()
