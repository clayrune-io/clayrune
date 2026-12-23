"""The first user turn of a conversation that started from a handoff.

Codex and Qwen take Clayrune's context, the handoff and the person's message as
ONE user record. Their chat readers cut that record down to what was typed, or
leave the handoff inside the turn when Clayrune's context stands in front of it.
So the next handoff could lose everything before the previous switch, and a
rebuilt chat could show the carried text as something the person typed.
"""
import json
from pathlib import Path
from typing import Any, Iterable, Iterator

from mc import agent_runtime, handoff_turns
from mc.core import _log

_SCAN_RECORDS = 60  # the opening turn sits in the first few records


def _user_text(provider: str, record: Any) -> str:
    if not isinstance(record, dict):
        return ''
    if provider == 'codex':
        payload = record.get('payload')
        if not isinstance(payload, dict) or payload.get('role') != 'user':
            return ''
        blocks = payload.get('content')
    elif record.get('provenance') == 'real_user':
        blocks = (record.get('message') or {}).get('parts')
    else:
        return ''
    return '\n'.join(str(b['text']) for b in blocks or [] if isinstance(b, dict) and b.get('text'))


def raw_opening(provider: str, path: Any) -> str:
    """The handoff a Codex or Qwen conversation opened with, through the end of
    that turn, or ''. Starts at the handoff's own header."""
    if provider not in ('codex', 'qwen') or not path:
        return ''
    try:
        with (agent_runtime.open_codex_rollout(Path(path)) if provider == 'codex'
              else open(path, encoding='utf-8', errors='replace')) as fh:
            for _, raw in zip(range(_SCAN_RECORDS), fh):
                if 'handed off here' not in raw:
                    continue
                # The CLI's stdin was written in text mode: CRLF on Windows.
                text = _user_text(provider, json.loads(raw)).replace('\r\n', '\n')
                header = agent_runtime.HANDOFF_HEADER_RE.search(text)
                if header and agent_runtime.HANDOFF_FOOTER in text[header.end():]:
                    return agent_runtime._redact_secrets(text[header.start():])
    except Exception as e:
        _log(f'[handoff] opening turn of {provider} {path} unreadable: {e}', flush=True)
    return ''


def with_opening(provider: str, path: Any, turns: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """`turns` for `handoff_turns.earlier_history`, which looks for the previous
    handoff in the first user turn."""
    opening = raw_opening(provider, path)
    return [('user', opening), *turns] if opening else turns


def shown(turns: Iterable[tuple[str, str, Any]]) -> Iterator[tuple[str, str, Any]]:
    """Turns for display: a user turn that carries a handoff keeps only what the
    person typed after it."""
    for role, text, at in turns:
        if role == 'user' and agent_runtime.HANDOFF_FOOTER in text:
            text = handoff_turns.typed_text(text)
            if not text:
                continue
        yield role, text, at
