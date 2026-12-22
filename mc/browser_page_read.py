"""Read a page only once it is there.

A pane starts on a blank document and stays on it until the site answers, and a
page that is still being parsed has part of its text. Both used to be handed out
as a finished read: ok, the address that was asked for, no text or half of it.
So address, state and text are taken in ONE expression, which makes them one
document's, and a document that is not ready is asked again for up to WAIT_S.
Some pages never finish: a script host that does not answer, a log that keeps
writing. When the time is up, the text that is there is handed out and marked.
"""
from __future__ import annotations

from time import monotonic, sleep
from typing import Any, Callable

WAIT_S = 8.0
POLL_S = 0.2
STILL_LOADING = ('page_still_loading', 'the page is still loading, so nothing was read; '
                                       'read it again in a moment', 504)
PART_NOTE = (f'The page was still loading after {WAIT_S:.0f} seconds; this is the part '
             'of it that was there by then.')


def expression(read_js: str, part: bool = False) -> str:
    """`read_js` plus the document's own address and state. While the document
    loads the answer has no text, unless `part` asks for what is there."""
    stop = '' if part else " if (ready === 'loading') return {url, ready};"
    return ('(() => {const url = location.href, ready = document.readyState;' + stop
            + ' return Object.assign((' + read_js.strip().rstrip(';') + '), {url, ready});})()')


def _blank(url: Any) -> bool:
    return str(url or '').startswith('about:blank')


def _has_text(value: dict) -> bool:
    return any((run.get('text') or '').strip() and not run.get('hidden')
               for run in value.get('runs') or [])


def read(evaluate: Callable[[str], tuple[bool, Any]], read_js: str,
         wanted: Callable[[], str]) -> tuple[bool, Any]:
    """(True, the read result with `url`), (False, reason), or (True, None) when the
    page was not ready in time and had no text yet. A result whose `ready` is still
    'loading' is the part that was there. `wanted()` is the address the tab should
    show: only when that one is blank too is a blank document an answer."""
    deadline, last = monotonic() + WAIT_S, False
    while True:
        ok, value = evaluate(expression(read_js, part=last))
        if ok and isinstance(value, dict):
            url = value.setdefault('url', wanted())
            there = value.get('ready') != 'loading' or (last and _has_text(value))
            if there and (not _blank(url) or _blank(wanted())):
                return True, value
        elif not ok and value != 'no_page_target':     # a new pane has no tab yet
            return False, value
        if last:
            return (True, None) if ok else (False, value)
        last = monotonic() >= deadline     # then one more question, for what is there
        if not last:
            sleep(POLL_S)
