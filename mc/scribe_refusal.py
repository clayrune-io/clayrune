"""Does a Scribe reply open by refusing? (MC-1179 pass 03, S2.1)

The Scribe asks a model for a summary of a session. A model that was handed
no transcript answers with a refusal ("I don't see a transcript, please paste
it") and that reply must not be stored as if it were the summary. The markers
used to be tested as substrings of the whole reply, so a true summary of a
session ABOUT a permission problem ("... agents don't have access to the
billing project ...") was thrown away with the refusals.

A refusal says so at once. The markers are therefore tested against the first
sentence only. Pure functions, no I/O, never raise.
"""
from __future__ import annotations

import re
from typing import Iterable

# A sentence ends at . ! or ? followed by white space or the end of the text,
# or at a line break. "v2.0" and "file.py" do not end one.
_SENTENCE_END = re.compile(r'[.!?](?=\s|$)|\n')


def first_sentence(text: object) -> str:
    """The first sentence of `text`, its closing mark included. The whole text
    when it has no sentence end; '' for empty or non-text input."""
    if not isinstance(text, str):
        return ''
    stripped = text.strip()
    match = _SENTENCE_END.search(stripped)
    return stripped[:match.end()].strip() if match else stripped


def opens_with_refusal(text: object, markers: Iterable[str]) -> bool:
    """True when the first sentence of `text` holds one of `markers`.

    `markers` are lower-case phrases. Text after the first sentence is not
    looked at, so a summary that mentions an access problem later is kept.
    """
    head = first_sentence(text).lower()
    return bool(head) and any(marker in head for marker in markers)
