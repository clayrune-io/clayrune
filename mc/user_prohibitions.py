"""A user's "don't" survives a context rollover.

A rollover replays the newest turns up to a character budget
(`agent_routes._build_handoff_context`) and drops the older ones, so a "don't
push until I've seen it" typed in the middle of a long chat was gone and nobody
was told. This keeps such lines and puts them back into the handoff.

WHERE THE LINES COME FROM. Never the transcript: every engine's transcript
records a relayed agent message, a usage-reset nudge, a pasted email and the
person's own words all as a `user` turn, and a pasted "never do X" must not
become a standing order. They are taken when Clayrune accepts the message, and
only when all of this holds:

* the request came from a browser (`Origin`) and the OS says its process is not
  one of Clayrune's agents (`caller_attribution`; "could not tell" is a no);
* the composer vouched for how the text got there (`typed` in the body, written
  by static/js/typed-provenance.js). No `typed` means unknown, and unknown
  carries nothing: an API client, an old tab, a restored draft, a form answer;
* nothing pasted into that message contains such a word itself. If it does, the
  whole message is skipped, because an edited paste cannot be told from typing.

That makes it the same for every engine. Pasted text inside a typed line is
shown as `[pasted text]`, never quoted.

Lines live on the session (`KEY`) and on its agent_log row (`ROW_KEY`), so they
last across repeated rollovers and a restart. When the room runs out, lines that
give an order stay and everyday ones ("I don't see the button") go first. An incognito or off-the-record
chat keeps them in memory only.
"""
from __future__ import annotations

from functools import wraps
import re
from typing import Any, Callable, Iterable

from mc.core import _log, now_iso

KEY = '_user_prohibitions'
ROW_KEY = 'user_prohibitions'
MAX_LINES = 40
MAX_LINE_CHARS = 300
MAX_TOTAL_CHARS = 1500

HEAD = ('--- Earlier in this chat the user typed these (newest first). '
        'A newer message from the user wins over any line here ---')
END = '--- End of earlier user lines ---'
_SECTION_RE = re.compile(re.escape(HEAD) + r'\n.*?\n' + re.escape(END) + r'\n*', re.DOTALL)
# Not here on purpose: "can't", "cannot", "stop", "ignore" are mostly not orders.
_WORD_RE = re.compile(
    r"\b(?:do\s+not|don['\u2019\u02bc]?t|never|must\s+not|should\s+not|shouldn['\u2019\u02bc]?t"
    r"|no\s+need\s+to|(?:did\s+not|didn['\u2019\u02bc]?t)\s+ask)\b", re.IGNORECASE)
# Everyday uses of the word that order nothing ("I don't see the button"). Each
# is cut out before looking for the word again; see `is_order`.
_DONT = r"(?:do\s+not|don['\u2019\u02bc]?t)"
_NOT_AN_ORDER_RE = re.compile(
    rf"\b(?:why\s+{_DONT}\s+(?:we|you|i|they)"
    rf"|(?:i|we)\s+(?:(?:really|still|just|also)\s+)?{_DONT}\s+"
    r"(?:see|know|understand|get|remember|recall|have|care|mind)"
    rf"|if\s+you\s+{_DONT}\s+mind|{_DONT}\s+(?:worry|you\s+think)"
    r"|(?:i|we)(?:['\u2019\u02bc]ve|\s+have)\s+never|never\s*mind)\b", re.IGNORECASE)
# With one of these in the line, "I don't see ..." may still be a way of saying
# no ("I don't see why you should push", "I don't have the numbers yet").
_DOUBT_RE = re.compile(
    r"\b(?:should|must|need|want|reason|point|until|unless|before|yet|why\s+(?:you|we))\b",
    re.IGNORECASE)
_ATTACHMENT_RE = re.compile(r'^\[(?:Screenshot|Attachment): .*\]$')
_FENCE_RE = re.compile(r'^\s*(?:```|~~~)')
_MIN_PASTE = 4   # a shorter pasted fragment matches ordinary typing


def _squash(text: str) -> str:
    return ' '.join(text.split())


def typed_lines(message: Any, typed: Any) -> list[str]:
    """The prohibition lines of `message` the person typed, in order. `typed` is
    the composer's statement, `{'pasted': [text, ...]}`; anything else is
    "unknown" and yields nothing."""
    pasted = typed.get('pasted') if isinstance(typed, dict) else None
    if not isinstance(message, str) or not isinstance(pasted, list) or not all(
            isinstance(p, str) for p in pasted):
        return []
    if any(_WORD_RE.search(p) for p in pasted):
        return []
    fragments = sorted({_squash(line) for p in pasted for line in p.splitlines()
                        if len(_squash(line)) >= _MIN_PASTE}, key=len, reverse=True)
    out, fenced = [], False
    for raw in message.splitlines():
        if _FENCE_RE.match(raw):
            fenced = not fenced
            continue
        line = _squash(raw)
        if fenced or line.startswith('>') or _ATTACHMENT_RE.match(line):
            continue
        for fragment in fragments:
            line = line.replace(fragment, '[pasted text]')
        if _WORD_RE.search(line):
            out.append(line if len(line) <= MAX_LINE_CHARS
                       else line[:MAX_LINE_CHARS - 3] + '...')
    return out


def is_order(text: str) -> bool:
    """Whether a kept line may tell the agent not to do something. Only a line
    whose every such word is a known everyday phrase is not; doubt is an order."""
    rest = _NOT_AN_ORDER_RE.sub(' ', text)
    return bool(_WORD_RE.search(rest) or _DOUBT_RE.search(rest))


def _orders_first(items: list[dict]) -> list[dict]:
    """The order in which lines get a place: orders, then the rest, newest first
    in each. `items` is oldest first."""
    return sorted(reversed(items), key=lambda item: not is_order(item['text']))


def merge(*groups: Any) -> list[dict]:
    """One list, oldest first, each text once at its newest time. Over the cap,
    the lines that order nothing go first, then the oldest."""
    newest: dict[str, str] = {}
    for group in groups:
        for item in group if isinstance(group, list) else ():
            if isinstance(item, dict) and isinstance(item.get('text'), str) and item['text']:
                at = str(item.get('at') or '')
                newest[item['text']] = max(at, newest.get(item['text'], ''))
    items = [{'at': at, 'text': text} for text, at in
             sorted(newest.items(), key=lambda kv: kv[1])]
    if len(items) <= MAX_LINES:
        return items
    kept = {item['text'] for item in _orders_first(items)[:MAX_LINES]}
    return [item for item in items if item['text'] in kept]


def _owns(record: dict, session_id: str, native_ids: set) -> bool:
    return bool((session_id and record.get('session_id') == session_id)
                or record.get('claude_session_id') in native_ids
                or record.get('provider_session_id') in native_ids
                or native_ids.intersection(record.get('claude_session_ids') or ()))


def collect(api: Any, project_id: str, session_id: str = '', *native_ids: Any) -> list[dict]:
    """Every line kept for one chat, from its live session and its log rows.
    Never raises: a handoff must not fail over this."""
    ids = {n for n in native_ids if n}
    if not project_id or not (session_id or ids):
        return []
    try:
        live = [s.get(KEY) for s in list(api.agent_sessions.values())
                if s.get('project_id') == project_id and _owns(s, session_id, ids)]
        rows = [r.get(ROW_KEY) for r in api._load_agent_log(project_id)
                if r.get(ROW_KEY) and _owns(r, session_id, ids)]
        return merge(*rows, *live)
    except Exception as e:
        _log(f'[user-prohibitions] {project_id}/{session_id}: read failed: {e}')
        return []


def _shown(item: dict) -> str:
    return f"- [{item['at'][:16]}] {item['text']}"


def section(items: list[dict], quoted: Iterable[str]) -> str:
    """Prompt text for the lines no message in `quoted` already shows, or ''.
    Orders get the room first, the other lines what is left."""
    seen = _squash('\n'.join(quoted))
    items = merge(items)
    chosen, room = set(), MAX_TOTAL_CHARS
    for item in _orders_first(items):
        line = _shown(item)
        if item['text'].removesuffix('...') in seen or len(line) > room:
            continue
        chosen.add(item['text'])
        room -= len(line) + 1
    lines = [_shown(item) for item in reversed(items) if item['text'] in chosen]
    return '\n'.join([HEAD, *lines, END]) if lines else ''


def strip_section(text: str) -> str:
    """`text` without the section, for a reader that replays an old handoff."""
    return _SECTION_RE.sub('', text)


def carry_to_row(entry: dict, session: dict, previous: Any = None) -> None:
    """Put the session's lines, and the replaced row's, on a new agent_log row."""
    from mc import off_record
    kept = merge((previous or {}).get(ROW_KEY), session.get(KEY))
    if kept and not session.get('incognito') and not off_record.is_off_record(session):
        entry[ROW_KEY] = kept


def _from_person(request: Any, api: Any) -> bool:
    from mc import caller_attribution
    return bool(request.headers.get('Origin')) and caller_attribution.request_attribution(
        request, api.agent_sessions, api.tracked_processes
    ).status == caller_attribution.UNATTRIBUTED


def record(api: Any, project_id: str, session_id: str, lines: list[str]) -> None:
    """Keep `lines` on the chat `session_id`, live and in its log row."""
    from mc import off_record
    fresh = [{'at': now_iso(), 'text': line} for line in lines]
    with api.get_manager(project_id).lock:
        session = api.agent_sessions.get(session_id)
        if session is None or session.get('project_id') != project_id:
            return
        session[KEY] = merge(session.get(KEY), fresh)
        private = bool(session.get('incognito')) or off_record.is_off_record(session)
    if private:
        return

    def save(rows):
        for row in rows:
            if row.get('session_id') == session_id:
                row[ROW_KEY] = merge(row.get(ROW_KEY), fresh)
                break
    if any(r.get('session_id') == session_id for r in api._load_agent_log(project_id)):
        api._update_agent_log(project_id, save)


def track(field: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Route decorator: after Clayrune accepted the message in body `field`,
    keep the prohibition lines a person typed in it. Never fails the send."""
    def wrap(handler: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(handler)
        def run(project_id: str, *args: Any, **kwargs: Any) -> Any:
            from flask import make_response, request
            data = request.get_json(silent=True)
            # Read first: the handler rewrites the parsed body in place.
            lines = (typed_lines(data.get(field), data.get('typed'))
                     if isinstance(data, dict) else [])
            response = handler(project_id, *args, **kwargs)
            if not lines:
                return response
            try:
                from mc.blueprints import agent_routes as api
                response = make_response(response)
                body = response.get_json(silent=True)
                if (isinstance(body, dict) and body.get('ok') and body.get('session_id')
                        and _from_person(request, api)):
                    record(api, project_id, body['session_id'], lines)
            except Exception as e:
                _log(f'[user-prohibitions] {project_id}: not kept ({type(e).__name__}: {e})')
            return response
        return run
    return wrap
