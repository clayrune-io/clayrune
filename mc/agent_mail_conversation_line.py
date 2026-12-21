"""The ``Conversation:`` context line at the top of an agent email.

``session['task']`` is the chat's FIRST message, so a long-lived chat showed a
months-old topic, and a raw ``[:300]`` cut left half an attachment marker
("[Screenshot: C") in the mail. The chat's label in the dashboard is its LATEST
user message, so this reads the same thing from the live buffer: the newest
``UserTurnLine`` in ``session['log_lines']`` that a person typed, then the
task's first line, then the session id. Attachment markers are stripped, whitespace collapsed, and the
cut lands on a word boundary.

"A person typed" is decided structurally where MC knows it: an inbox wake (a
child's report, a finished job) appends a ``MachineTurnLine`` (agent_followup),
and a scheduled run carries the ``[scheduled run]`` label. Neither survives a
restart or a revive-path delivery, and a question-form answer or a CLI Stop-hook
re-ask is an ordinary user line, so ``_MACHINE_PREFIXES`` is the FALLBACK for
those, matched on the cleaned text.

Pure text: no I/O, never raises. Called only while an outbound intent's body is
first built; the sealed body is what every retry returns, so a label that
changes between calls cannot reach ``request_digest`` (which covers only the
request and question snapshot).
"""
from __future__ import annotations

import re
from typing import Any

from mc.triggered_turns import SCHEDULED_LABEL, MachineTurnLine, UserTurnLine

MAX_CHARS = 120
_MIN_USEFUL = 8  # "ok" / "yes" say nothing about the conversation

# Composer markers carrying an upload path, plus any bare absolute path into
# uploads that survived outside a marker.
_MARKER_RE = re.compile(
    r'\[(?:Screenshot|Attachment|Attached|Image|Pasted|file|browser|browser-attach)\b[^\]]*(?:\]|\Z)',
    re.IGNORECASE)
_UPLOAD_PATH_RE = re.compile(r'(?:[A-Za-z]:)?[\\/][^\s\]]*[\\/]uploads[\\/][^\s\]]*', re.IGNORECASE)
_USER_LINE_RE = re.compile(r'\A>\s*(?:\[queued\]\s*)?(?P<label>[^:\n]{1,60}):\s?')

# Fallback only: turns MC or the CLI composes that reach the buffer as plain
# user lines. Compared case-insensitively against the cleaned text.
_MACHINE_PREFIXES = (
    '[dispatched agent finished]',
    '[dispatched agent is waiting for a usage limit]',
    '[background job finished]',
    '[background job interrupted by a restart]',
    'stop hook feedback:',
    'i answered your askuserquestion',
    '=== still waiting on',
)


def _clean(text: str) -> str:
    try:
        from mc.agent_runtime import strip_injected_preamble
        text = strip_injected_preamble(text)
    except Exception:
        pass  # preamble stripping is cosmetic; the markers below are the contract
    text = _MARKER_RE.sub(' ', text)
    text = _UPLOAD_PATH_RE.sub(' ', text)
    return ' '.join(text.split())


def _first_line(text: Any) -> str:
    for line in str(text or '').splitlines():
        cleaned = _clean(line)
        if cleaned:
            return cleaned
    return ''


def _latest_user_turn(session: dict[str, Any]) -> str:
    lines = session.get('log_lines') or []
    for line in reversed(list(lines)):
        if not isinstance(line, UserTurnLine) or isinstance(line, MachineTurnLine):
            continue
        m = _USER_LINE_RE.match(str(line).strip())
        if m and m.group('label').strip() == SCHEDULED_LABEL:
            continue
        cleaned = _clean(str(line).strip()[m.end():] if m else str(line))
        if len(cleaned) >= _MIN_USEFUL and not cleaned.lower().startswith(_MACHINE_PREFIXES):
            return cleaned
    return ''


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = text[:limit + 1]
    space = head.rfind(' ')
    # No space in the first ~half means one giant token: hard cut beats a stub.
    head = head[:space] if space >= limit // 2 else text[:limit]
    return head.rstrip(' ,;:.-') + '…'


def conversation_label(session: dict[str, Any], session_id: str, limit: int = MAX_CHARS) -> str:
    try:
        label = _latest_user_turn(session) or _first_line(session.get('task'))
    except Exception:
        label = ''
    return _cut(label, limit) if label else str(session_id)
