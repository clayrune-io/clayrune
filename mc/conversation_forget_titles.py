"""Forget this conversation: find its ids and titles without its agent-log row.

A session-log line carries a date and a title, never a session id, so Forget
attributes lines by the title and dates of the conversation's agent-log rows.
The agent log is capped (`agent_log_max_entries`); the conversation list is
built from transcripts and still offers Forget on a chat whose rows have aged
out. With no row there was no title, and Forget removed nothing and said
nothing.

`expand` works from the ids alone:

  * more ids of the same conversation: a live checkpoint watermark that names
    one of them, the Distiller's stored signals (transcript id next to
    session id), the worktree directory an isolated agent's transcript sits
    in (`...--clayrune-agents-<session id>`), and the transcript a rollover
    handoff says it continues;
  * titles: the first user turn of each transcript, as written, with the
    harness's injected blocks stripped, and without a leading `[Now ...]`
    stamp.

Titles from a transcript are a best effort. A session's title is the task it
was started with; the transcript's first turn is that text only when nothing
was prepended. Forget reports how the lines were matched (`log_match`), and
says so when it had no row and no title matched.

Claude transcripts only: the other providers' transcripts are not found by
the Claude lookup, so their titles come from rows or not at all.
"""

import json
import re
from pathlib import Path

from mc import agent_runtime as _agent_runtime
from mc.core import _log

_NOW_STAMP = re.compile(r'^\s*\[Now [^\]]*\]\s*')
_WORKTREE_DIR = re.compile(r'--clayrune-agents-([0-9a-f]{12})$')
_MAX_ROUNDS = 8
_HEAD_BYTES = 4 * 1024 * 1024       # a first turn sits at the top of the file


def _day(value) -> str:
    return str(value or '')[:10]


def _shift(day: str, delta: int) -> str:
    from datetime import date, timedelta
    try:
        return (date.fromisoformat(day) + timedelta(days=delta)).isoformat()
    except ValueError:
        return day


def _first_user_turn(path: Path) -> tuple:
    """-> (text, day) of the first user turn that carries typed text."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as fh:
            read = 0
            for raw in fh:
                read += len(raw)
                if read > _HEAD_BYTES:
                    break
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(event, dict) or event.get('type') != 'user':
                    continue
                message = event.get('message')
                content = message.get('content') if isinstance(message, dict) else None
                if isinstance(content, list):
                    content = '\n'.join(
                        str(b.get('text') or '') for b in content
                        if isinstance(b, dict) and b.get('type') == 'text')
                if isinstance(content, str) and content.strip():
                    return content, _day(event.get('timestamp'))
    except OSError as e:
        _log(f'[forget] transcript {path.name} unreadable for its title: {e}')
    return '', ''


def _labels(text, entry_label) -> list:
    out = []
    stripped = _agent_runtime.strip_injected_preamble(text)
    for candidate in (text, stripped, _NOW_STAMP.sub('', stripped)):
        label = entry_label(candidate)
        if label and label not in out:
            out.append(label)
    return out


def _watermark_ids(texts, ids, wm_parse, wm_prefix) -> list:
    wanted, found = set(ids), []
    for text in texts or ():
        for line in str(text or '').splitlines():
            if not line.startswith(wm_prefix):
                continue
            rec = wm_parse(line)
            if not isinstance(rec, dict):
                continue
            named = [rec.get('session_id'), rec.get('claude_session_id'),
                     rec.get('provider_session_id')]
            if rec.get('transcript_path'):
                named.append(Path(str(rec['transcript_path'])).stem)
            named = [i for i in named if isinstance(i, str) and i]
            if wanted.intersection(named):
                found.extend(i for i in named if i not in wanted and i not in found)
    return found


def expand(project, ids, *, entry_label, find_transcript, memory_texts=(),
           wm_parse=None, wm_prefix='', signal_ids=None, learned=None) -> tuple:
    """-> (ids, windows): `ids` with every id learned without the agent log,
    and {label: (first_day, last_day)} from the transcripts' own first turns,
    padded a day each side like the row windows.

    `find_transcript(project_path, id)` returns the transcript file or None;
    `signal_ids(ids)` returns ids the Distiller's signals link to them.
    `learned` (a dict) receives `continued`: the ids read from a handoff
    header. Such an id names what this chat continues (an earlier transcript,
    or another engine's session); it may have no file here."""
    ids = [i for i in ids or () if i]
    windows = {}
    project_path = (project or {}).get('project_path') or ''
    seen = set()
    for _ in range(_MAX_ROUNDS):
        before = len(ids)
        if wm_parse is not None and wm_prefix:
            ids.extend(_watermark_ids(memory_texts, ids, wm_parse, wm_prefix))
        if signal_ids is not None:
            try:
                ids.extend(i for i in signal_ids(ids) if i not in ids)
            except Exception as e:
                _log(f'[forget] Distiller signals unreadable while resolving ids: {e}')
        for sid in list(ids):
            if sid in seen or not project_path:
                continue
            seen.add(sid)
            try:
                path = find_transcript(project_path, sid)
            except Exception as e:
                _log(f'[forget] transcript lookup failed for {sid[:12]}: {e}')
                path = None
            if not path:
                continue
            path = Path(path)
            m = _WORKTREE_DIR.search(path.parent.name)
            if m and m.group(1) not in ids:
                ids.append(m.group(1))
            text, day = _first_user_turn(path)
            if not text:
                continue
            lineage = _agent_runtime.handoff_lineage(text)
            if lineage and lineage[1] and lineage[1] not in ids:
                ids.append(lineage[1])      # the transcript this one continues
                if learned is not None:
                    learned.setdefault('continued', []).append(lineage[1])
            days = [d for d in (day,) if d]
            try:
                from datetime import datetime, timezone
                days.append(datetime.fromtimestamp(
                    path.stat().st_mtime, timezone.utc).date().isoformat())
            except OSError:
                pass
            if not days:
                continue
            lo, hi = _shift(min(days), -1), _shift(max(days), 1)
            for label in _labels(text, entry_label):
                had = windows.get(label)
                windows[label] = (min(lo, had[0]), max(hi, had[1])) if had else (lo, hi)
        if len(ids) == before:
            break
    return ids, windows
