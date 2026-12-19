"""Tool failures, retries and token totals out of an engine's own transcript.

Claude and Codex write transcripts Clayrune can read; every other engine gets
None for all of these (unknown, never 0). No error text leaves this module:
an error is normalised, then only its hash is kept, beside the tool's name.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_PATH = re.compile(r'\S*[\\/]\S*')
_QUOTED = re.compile(r'"[^"\n]*"|\'[^\'\n]*\'|`[^`\n]*`')
_ID = re.compile(r'\b[0-9a-f]{6,}(?:-[0-9a-f]{4,})*\b')
_NUM = re.compile(r'\d+')
_SPACE = re.compile(r'\s+')
_HEAD = 400
_SAFE_THREAD = re.compile(r'^[A-Za-z0-9-]{1,80}$')

EMPTY: dict = {'tool_errors': None, 'retries': None, 'error_signatures': None,
         'tokens_in': None, 'tokens_out': None, 'last_at': None, 'sandboxed': False}


def signature(tool: str, error_text: str) -> str:
    """``<tool>:<hash>``; the same failure with other paths, ids or numbers in
    it hashes the same."""
    text = str(error_text or '')[:_HEAD].lower()
    for pattern, token in ((_QUOTED, '<q>'), (_PATH, '<path>'), (_ID, '<id>'), (_NUM, '<n>')):
        text = pattern.sub(token, text)
    text = _SPACE.sub(' ', text).strip()
    digest = hashlib.sha1(f'{tool}|{text}'.encode('utf-8', 'replace')).hexdigest()[:12]
    return f'{tool}:{digest}'


def _call_key(tool: str, args) -> str:
    blob = json.dumps(args, sort_keys=True, default=str)
    return tool + ':' + hashlib.sha1(blob.encode('utf-8', 'replace')).hexdigest()


class _Tally:
    """Calls in the order they ran: an identical call after it failed is a
    retry."""

    def __init__(self):
        self.errors = 0
        self.retries = 0
        self.signatures: dict = {}
        self._failed: set = set()

    def call(self, key: str) -> None:
        if key in self._failed:
            self.retries += 1
            self._failed.discard(key)

    def error(self, key: str, tool: str, text: str) -> None:
        self.errors += 1
        self._failed.add(key)
        sig = signature(tool, text)
        self.signatures[sig] = self.signatures.get(sig, 0) + 1


def _open(path: Path):
    if path.suffix != '.zst':
        return open(path, encoding='utf-8', errors='replace')
    from compression import zstd        # Python 3.14; older: unreadable
    return zstd.open(path, 'rt', encoding='utf-8', errors='replace')


def _records(path: Path):
    with _open(path) as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(str(b.get('text', '')) for b in content if isinstance(b, dict))
    return ''


def read_claude(paths) -> dict:
    """One session's Claude transcripts, oldest first. A resumed transcript
    repeats earlier records, so calls, results and usage are deduped by id."""
    tally = _Tally()
    calls: dict = {}
    answered: set = set()
    usage: dict = {}
    last_at = ''
    for path in paths:
        for row in _records(path):
            if row.get('isSidechain'):
                continue
            message = row.get('message')
            if row.get('type') not in ('user', 'assistant') or not isinstance(message, dict):
                continue
            last_at = max(last_at, str(row.get('timestamp') or ''))
            content = message.get('content')
            u = message.get('usage')
            if row['type'] == 'assistant' and isinstance(u, dict):
                mid = message.get('id') or row.get('uuid')
                read_in = sum(int(u.get(k) or 0) for k in (
                    'input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens'))
                seen_in, seen_out = usage.get(mid, (0, 0))
                usage[mid] = (max(seen_in, read_in), max(seen_out, int(u.get('output_tokens') or 0)))
            for block in content if isinstance(content, list) else ():
                if not isinstance(block, dict):
                    continue
                if block.get('type') == 'tool_use' and block.get('id') not in calls:
                    tool = str(block.get('name') or '?')
                    key = _call_key(tool, block.get('input'))
                    calls[block.get('id')] = (tool, key)
                    tally.call(key)
                elif block.get('type') == 'tool_result':
                    ref = block.get('tool_use_id')
                    if ref in answered or ref not in calls:
                        continue
                    answered.add(ref)
                    if block.get('is_error'):
                        tool, key = calls[ref]
                        tally.error(key, tool, _text_of(block.get('content')))
    if not usage and not calls:
        return dict(EMPTY, last_at=last_at or None)
    return dict(EMPTY, tool_errors=tally.errors, retries=tally.retries,
                error_signatures=tally.signatures,
                tokens_in=sum(i for i, _ in usage.values()) if usage else None,
                tokens_out=sum(o for _, o in usage.values()) if usage else None,
                last_at=last_at or None)


def compressed_rollout(sessions_dir: Path, thread: str):
    """A rollout Codex has since compressed, or None."""
    if not _SAFE_THREAD.match(thread or ''):
        return None
    found = sorted(Path(sessions_dir).glob(f'*/*/*/rollout-*-{thread}.jsonl.zst'))
    return found[-1] if found else None


def codex_cwd(path: Path) -> str:
    """The directory the thread ran in, from its first record, or ''."""
    for row in _records(path):
        payload = row.get('payload')
        return str(payload.get('cwd') or '') if isinstance(payload, dict) else ''
    return ''


_CODEX_CALLS = ('CommandExecution', 'FileChange', 'McpToolCall')
# Script failures that never become an item of their own, so are not already
# counted: a gate hook or the exec policy refusing the call, and a patch that
# did not apply.
_CODEX_NO_ITEM = ('apply_patch verification failed', 'Rejected(')


def _codex_call(item: dict) -> tuple:
    """-> (tool name, args, error text) of one completed Codex item."""
    kind = item.get('type')
    if kind == 'CommandExecution':
        return 'CommandExecution', item.get('command'), item.get('aggregated_output')
    if kind == 'FileChange':
        return 'FileChange', item.get('changes'), item.get('stderr')
    tool = f"mcp__{item.get('server')}__{item.get('tool')}"
    result = item.get('result')
    text = _text_of(result.get('content')) if isinstance(result, dict) else str(item.get('error') or '')
    return tool, item.get('arguments'), text


def read_codex(path: Path) -> dict:
    """One Codex rollout. Its `item_completed` events are the tool calls; a
    call that was refused never becomes one and shows as a failed script."""
    tally = _Tally()
    seen: set = set()
    items = 0
    tokens = None
    sandbox = ''
    last_at = ''
    for row in _records(path):
        last_at = max(last_at, str(row.get('timestamp') or ''))
        payload = row.get('payload')
        if not isinstance(payload, dict):
            continue
        if row.get('type') == 'turn_context':
            policy = payload.get('sandbox_policy')
            sandbox = str(policy.get('type') or '') if isinstance(policy, dict) else sandbox
        kind = payload.get('type')
        if kind == 'token_count':
            info = payload.get('info')
            total = info.get('total_token_usage') if isinstance(info, dict) else None
            if isinstance(total, dict):
                tokens = total
        elif kind == 'item_completed':
            item = payload.get('item')
            if (not isinstance(item, dict) or item.get('type') not in _CODEX_CALLS
                    or item.get('id') in seen):
                continue
            seen.add(item.get('id'))
            items += 1
            tool, args, error = _codex_call(item)
            key = _call_key(tool, args)
            tally.call(key)
            if item.get('status') == 'failed':
                tally.error(key, tool, str(error or ''))
        elif kind in ('custom_tool_call_output', 'function_call_output'):
            out = payload.get('output')
            text = _text_of(out) if isinstance(out, list) else str(out or '')
            if not text.startswith('Script failed'):
                continue
            body = text.split('Output:', 1)[-1]
            if ('hook' in text[:600].lower()
                    or any(mark in body[:300] for mark in _CODEX_NO_ITEM)):
                items += 1
                tally.error(f"script:{payload.get('call_id')}", 'exec', body)
    facts: dict = dict(EMPTY, last_at=last_at or None,
               sandboxed=bool(sandbox) and sandbox != 'danger-full-access')
    if items or tokens:
        facts.update(tool_errors=tally.errors, retries=tally.retries,
                   error_signatures=tally.signatures)
    if tokens:
        facts.update(tokens_in=tokens.get('input_tokens'), tokens_out=tokens.get('output_tokens'))
    return facts
