"""Keep harness-style markup out of what the chat renders as the agent's reply.

A model can write a ``<system-reminder>...</system-reminder>`` block into its
own reply text (MC-1230: a Dave chat on 2026-12-03 showed one, invented by the
model after an empty turn, as Dave's words). The tag is the CLI harness's own
envelope and means nothing in a reply, so it is removed from the text that
goes to the chat.

Rules, each pinned by tests/test_harness_text.py:
  * only a COMPLETE block (opener at the start of a line, matching closer) is
    removed; an unclosed opener is left in place so it cannot swallow the rest
    of a reply;
  * text inside a ``` fence is never touched, so an agent explaining the tag
    in a code sample is left alone;
  * a mention mid-sentence (`<system-reminder>` in prose) is not at the start
    of a line and is left alone.
"""
import re

_BLOCK_RE = re.compile(
    r'(?im)^[ \t]*<system-reminder\b[^>\n]*>[\s\S]*?</system-reminder>[ \t]*(?:\r?\n)?'
)
_FENCE_RE = re.compile(r'(```[\s\S]*?(?:```|\Z))')


def strip_system_reminders(text: str) -> str:
    """Return `text` without complete <system-reminder> blocks outside code fences."""
    if not text or '<system-reminder' not in text.lower():
        return text
    parts = _FENCE_RE.split(text)
    # re.split with one capture group puts the fences at the odd indexes.
    for i in range(0, len(parts), 2):
        parts[i] = _BLOCK_RE.sub('', parts[i])
    out = ''.join(parts)
    # A removed block leaves the blank line that framed it; trim that edge.
    return out.strip() if out != text else out
