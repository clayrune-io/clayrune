"""Forget this conversation: who else could have written a line with its title.

A session-log line carries a date and a title and no session id. A Forget of
a conversation that still has its agent-log rows removes the lines those rows
title, and that is the one place a title selects a removal. It is allowed
only when no other conversation of that title touches those days, and only
when that can be shown (Dave, 2026-12-01, fourth review):

  * a rival is looked for in every place a conversation leaves a trace: the
    other agent-log rows (the caller's), the other LIVE sessions (a chat in
    its first turn has no row yet), and the project's Claude transcripts,
    titled by their first turn (a chat whose row is gone still has its file);
  * a line dated where the agent log no longer reaches cannot be cleared: the
    log is capped, rows age out, and a rival of those days may have no row;
  * a source that could not be listed clears nothing.

A line that is not cleared is not removed. It goes back to the person as a
candidate, with the reason (`RIVAL` or `UNPROVEN`), and they confirm it or
leave it. Never remove on doubt.

Limit, known: the other providers' transcripts are not listed (only a row or
a live session shows such a chat). Inside the log's reach its row is there;
outside it nothing is cleared anyway.
"""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from mc import agent_runtime as _agent_runtime
from mc import conversation_forget_titles as _titles
from mc import off_record as _off_record
from mc.core import _log

NO_ROW, RIVAL, UNPROVEN = 'no_row', 'rival', 'unproven'


def _day(value) -> str:
    return str(value or '')[:10]


def _shift(day: str, delta: int) -> str:
    try:
        return (date.fromisoformat(day) + timedelta(days=delta)).isoformat()
    except ValueError:
        return day


def _is_day(day) -> bool:
    try:
        date.fromisoformat(day)
        return True
    except ValueError:
        return False


def _widen(windows, label, lo, hi) -> None:
    had = windows.get(label)
    windows[label] = (min(lo, had[0]), max(hi, had[1])) if had else (lo, hi)


class Rivals:
    """What rival discovery found, and how far it could see.

    `windows`: {title: (first_day, last_day)} of other conversations found
    outside the agent-log rows. `reach`: the last day the agent log cannot
    answer for ('' when no other row is dated: nothing is cleared). `blind`:
    the sources that could not be listed."""

    def __init__(self, windows=None, reach='', blind=()):
        self.windows = dict(windows or {})
        self.reach = reach
        self.blind = list(blind)

    def found(self, label, day) -> bool:
        w = self.windows.get(label)
        return bool(w) and w[0] <= day <= w[1]

    def cleared(self, day) -> bool:
        """No source is missing for `day`: a rival of that day would show."""
        return not self.blind and bool(self.reach) and day > self.reach


def log_reach(rows) -> str:
    """The last day the agent log cannot answer for: the day of its oldest
    last write (`ts`), and the day after (a row's stamps are UTC, an entry's
    date need not be). A conversation last written before that may have no
    row left. '' when no row carries a day.

    The log is trimmed by position and a row moves to the front each time it
    is written, so what the log still holds follows `ts`. The day a session
    STARTED says nothing about it: a long-lived chat's row began long before
    rows that have since aged out. `started_at` stands in only for a row
    with no `ts`. `rows` are the OTHER conversations' rows: the forgotten
    chat's own row does not set how far the log reaches."""
    days = []
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        day = _day(row.get('ts'))
        if not _is_day(day):
            day = _day(row.get('started_at'))
        if _is_day(day):
            days.append(day)
    return _shift(min(days), 1) if days else ''


def live_windows(live_sessions, own_ids, entry_label, today) -> dict:
    """{title: (first_day, last_day)} of the OTHER running sessions: from the
    day each started to today, padded a day each side like the row windows."""
    wanted, out = set(own_ids), {}
    for s in live_sessions or ():
        if not isinstance(s, dict) or wanted.intersection(_off_record.ids_of(s)):
            continue
        label = entry_label(s.get('task', ''))
        days = [d for d in (_day(s.get('started_at')), today) if _is_day(d)]
        if label and days:
            _widen(out, label, _shift(min(days), -1), _shift(max(days), 1))
    return out


def _transcript_dirs(project_path) -> list:
    """The project's Claude transcript dirs: its own, and one per isolated
    agent worktree (those outlive the worktree itself)."""
    home = Path(_agent_runtime._CLAUDE_HOME)
    dirs = []
    for encoded in _agent_runtime.ClaudeRuntime._encoded_dir_candidates(project_path):
        for d in [home / encoded] + sorted(home.glob(f'{encoded}--clayrune-agents-*')):
            if d not in dirs and d.is_dir():
                dirs.append(d)
    return dirs


def transcript_windows(project_path, own_ids, labels, since, entry_label) -> dict:
    """{title: (first_day, last_day)} of the project's OTHER Claude
    transcripts whose first turn carries one of `labels` and that were
    written to on or after `since`. A transcript's days run from its first
    turn to its last write, padded a day each side. Raises OSError when a
    transcript dir cannot be listed (the caller then clears nothing)."""
    wanted, labels, out = set(own_ids), set(labels), {}
    seen = set()
    for d in _transcript_dirs(project_path):
        m = _titles._WORKTREE_DIR.search(d.name)
        if m and m.group(1) in wanted:
            continue                                # the conversation's own worktree
        for path in d.glob('*.jsonl'):
            if path.stem in wanted or path.name in seen:
                continue
            seen.add(path.name)
            try:
                last = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).date().isoformat()
            except OSError:
                continue                            # gone since it was listed
            if since and _shift(last, 1) < since:
                continue                            # last written before those days
            text, first = _titles._first_user_turn(path)
            mine = [lb for lb in _titles._labels(text, entry_label) if lb in labels] if text else []
            if not mine:
                continue
            days = [x for x in (first, last) if _is_day(x)]
            for label in mine:
                _widen(out, label, _shift(min(days), -1), _shift(max(days), 1))
    return out


def discover(project, own_ids, rows, live_sessions, mine, entry_label, today) -> Rivals:
    """Look for other conversations that carry one of this conversation's
    titles (`mine`: {title: (first_day, last_day)}) outside the agent-log
    rows, and say how far the look could see (`rows`: the other
    conversations' agent-log rows, see `log_reach`). Never raises: a source
    that fails is recorded as blind."""
    windows, blind = {}, []
    if live_sessions is None:
        blind.append('live sessions')
    else:
        try:
            windows.update(live_windows(live_sessions, own_ids, entry_label, today))
        except Exception as e:
            _log(f'[forget] live sessions could not be read for rivals: {e}')
            blind.append('live sessions')
    project_path = (project or {}).get('project_path') or ''
    if not project_path:
        blind.append('transcripts')
    elif mine:
        try:
            since = min(w[0] for w in mine.values())
            for label, (lo, hi) in transcript_windows(
                    project_path, own_ids, mine, since, entry_label).items():
                _widen(windows, label, lo, hi)
        except Exception as e:
            _log(f'[forget] transcripts could not be listed for rivals: {e}')
            blind.append('transcripts')
    return Rivals(windows, log_reach(rows), blind)
