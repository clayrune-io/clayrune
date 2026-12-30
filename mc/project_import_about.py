"""One short line that says what a folder's latest chat was about.

A folder called `i-x20-2` or `temp` tells the user nothing, so the import list
shows this next to it (MC-1319).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable

_LIMIT = 90
_REQUEST_RE = re.compile(r'^## My request for Codex:\s*', re.MULTILINE)
# Wrappers a tool or Clayrune puts around the words the user typed.
_BRACKETED_RE = re.compile(r'\A\s*\[[^\]\n]{0,4000}\]\s*')
_TAGGED_RE = re.compile(r'<([a-z][\w-]*)>.*?(?:</\1>|\Z)', re.DOTALL)
_NOT_TYPED = ('# Files mentioned by the user', '=== Prior conversation', '# AGENTS.md instructions',
              'Caveat: The messages below', 'This session is being continued')


def title_text(text: object, *, recorded: bool = False) -> str:
    """Read one line of title text through provider and editor wrappers."""
    if not isinstance(text, str):
        return ''
    if request := _REQUEST_RE.search(text):
        text = text[request.end():]
    text = _TAGGED_RE.sub(' ', text.lstrip('\ufeff'))
    if recorded and not text.lstrip().startswith(('[Now ', *_NOT_TYPED)):
        return ' '.join(text.split())
    while bracketed := _BRACKETED_RE.match(text):
        text = text[bracketed.end():]
    text = text.partition('\n[Attachment:')[0].strip()
    if text.startswith(_NOT_TYPED):
        return ''
    return ' '.join(text.split()).lstrip('# ')


def clip_title(line: str) -> str:
    if len(line) <= _LIMIT:
        return line
    return line[:_LIMIT].rsplit(' ', 1)[0].rstrip(' .,;:') + '\u2026'


def short_title(text: object) -> str:
    """The first words the user typed, on one line. '' when there are none."""
    return clip_title(title_text(text))


def _typed(record: object) -> str:
    if not isinstance(record, dict) or record.get('type') != 'user' or record.get('isMeta'):
        return ''
    message = record.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if isinstance(content, list):
        content = '\n'.join(part['text'] for part in content
                            if isinstance(part, dict) and isinstance(part.get('text'), str))
    return short_title(content)


def claude_chat_title(transcripts_newest_first: Iterable[Path], head_bytes: int) -> str:
    """The opening message of the newest transcript that has one in its first `head_bytes`."""
    for transcript in transcripts_newest_first:
        try:
            with open(transcript, 'rb') as fh:
                lines = fh.read(head_bytes).splitlines()
        except OSError:
            continue
        for line in lines:
            if b'"user"' not in line:
                continue
            try:
                title = _typed(json.loads(line))
            except ValueError:  # includes the line cut off at head_bytes
                continue
            if title:
                return title
    return ''
