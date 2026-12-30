"""Freeze Claude activity keys without parsing every full transcript up front."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Iterator

from mc import agent_runtime as runtime
from mc.transcript_inventory import claude_files

_CLAUDE = runtime.ClaudeRuntime()


def _user_text(event) -> str:
    content = event.payload.get('content')
    if isinstance(content, list):
        return ' '.join(str(block.get('text', '')).strip() for block in content
                        if isinstance(block, dict) and block.get('type') == 'text').strip()
    return str(content or '').strip()


def _user(event) -> bool:
    return event.type == runtime.EventType.USER_MESSAGE and event.payload.get('role') == 'user'


@lru_cache(maxsize=16384)
def _handoff(path: Path, activity: float, size: int) -> dict | None:
    cached = runtime._SESSION_ROW_CACHE.get(str(path))
    if cached and cached[:2] == (activity, size):
        return cached[2].get('handoff')
    try:
        with path.open(encoding='utf-8', errors='replace') as transcript:
            for line in transcript:
                event = _CLAUDE.parse_event(line)
                if event is not None and _user(event) and (text := _user_text(event)):
                    handoff = runtime.handoff_lineage(text)
                    if handoff:
                        provider, native_id, body = handoff
                        return {'provider': provider, 'native_id': native_id,
                                'body_tail': runtime.lineage_tail(body)}
                    return None
    except FileNotFoundError:
        # The transcript was removed between the inventory and this read.
        return None
    return None


def _last_lines(path: Path) -> Iterator[str]:
    with path.open('rb') as transcript:
        position = transcript.seek(0, 2)
        fragments = []
        while position:
            size = min(position, 8192)
            position -= size
            transcript.seek(position)
            parts = transcript.read(size).split(b'\n')
            if len(parts) == 1:
                fragments.append(parts[0])
                continue
            yield b''.join((parts[-1], *reversed(fragments))).decode('utf-8', errors='replace')
            for line in reversed(parts[1:-1]):
                yield line.decode('utf-8', errors='replace')
            fragments = [parts[0]]
        if fragments:
            yield b''.join(reversed(fragments)).decode('utf-8', errors='replace')


@lru_cache(maxsize=16384)
def _tail(path: Path, activity: float, size: int) -> str:
    cached = runtime._SESSION_ROW_CACHE.get(str(path))
    if cached and cached[:2] == (activity, size):
        return cached[2].get('last_turn_tail', '')
    try:
        for line in _last_lines(path):
            event = _CLAUDE.parse_event(line)
            if event is None:
                continue
            if event.type in (runtime.EventType.ASSISTANT_TEXT, runtime.EventType.TOOL_USE,
                              runtime.EventType.THINKING):
                for block in reversed(event.payload.get('blocks', [])):
                    if block.get('type') == 'text' and (text := str(block.get('text', '')).strip()):
                        return runtime.lineage_tail('Assistant: ' + text[:5000])
            elif (_user(event) and not runtime._cli_own_turns.is_own_turn(event.raw)
                  and not runtime.is_stop_hook_feedback(event.raw or {})
                  and (text := _user_text(event))):
                return runtime.lineage_tail('User: ' + text[:5000])
    except FileNotFoundError:
        return ''
    return ''


class ClaudeHistory:
    def __init__(self, project_path: str) -> None:
        encodings = tuple(_CLAUDE._encoded_dir_candidates(project_path))
        self.files = {path.stem: (path, activity, size)
                      for path, activity, size in claude_files(runtime._CLAUDE_HOME, encodings)}

    def lineage_rows(self) -> list[dict]:
        rows = [{'session_id': native_id, 'mtime': file[1], 'handoff': _handoff(*file)}
                for native_id, file in self.files.items()]
        legacy = [row['mtime'] for row in rows if row['handoff']
                  and row['handoff']['provider'] == 'claude' and not row['handoff']['native_id']
                  and row['handoff']['body_tail']]
        if legacy:
            newest_legacy = max(legacy)
            for row in rows:
                if row['mtime'] <= newest_legacy:
                    row['last_turn_tail'] = _tail(*self.files[row['session_id']])
        return rows

    def read(self, native_id: str) -> dict | None:
        file = self.files.get(native_id)
        if file is None:
            return None
        path, activity, _ = file
        try:
            current = path.stat()
        except FileNotFoundError:
            return None
        row = _CLAUDE._session_row(path, current.st_mtime, current.st_size)
        return {**row, 'mtime': activity}
