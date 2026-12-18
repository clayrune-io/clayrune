"""The one guarded way to add a line to the always-loaded index (MC-1266).

MEMORY.md is loaded into every prompt, so its size is a budget
(`index_byte_budget`), and until this module nothing held machine-written
lines to it. Two code paths ADD lines to the index and both now go through
`guarded_append`:

* the structured condense `fold` step (`mc.memory._condense_apply`): one
  model-written `pointer_line` per durable insight, inserted under a heading;
* `POST /api/project/<id>/memory/append` (`project_routes.append_memory`),
  the agent-facing append.

Every other writer either replaces the whole file by a person's hand (`PUT
/memory`, dashboard only), removes lines (`demote_line`, conversation
forget), restores earlier bytes (`condense_restore`), or re-writes the
curated text unchanged (`_commit_managed_entry`: Scribe and checkpoint
entries go to SESSION_LOG.md, not here). The Distiller does not touch the
index. The legacy agent-mode condense and the CLI's own memory tool write
the file from outside the server and cannot be routed through a function.

What was wrong (measured 2026-12-14, 25,250 B against a 24,576 B budget):
37 lines over 200 bytes (longest 429); two lines about one fix landed the
same day (82% of their content words shared) because the only repeat test
was exact string equality; and once the index sat at its budget every NEW
pointer was rolled back while every old one stayed, so a hand trim was the
only way anything left.

The four rules `guarded_append` enforces on each new line:

1. STAMP. The line is written as `- [YYYY-MM-DD auto] text`. The word `auto`
   inside the date bracket is the marker that tells a machine-written line
   from a hand-curated one. No marker or region for that existed: the managed
   sentinels (`clayrune:managed:begin/end`) mean "session log" and anything
   inside them is pulled out to SESSION_LOG.md by the next commit, and the
   date shape alone is also what a person types. The marker sits in the line
   (it survives a whole-file edit, a restore, a copy), costs 5 bytes, and a
   person pins a line by deleting the word.
2. CAP. A line over `LINE_BYTE_CAP` bytes is shortened to fit. Markdown links
   and `[[wikilinks]]` (the pointers) are kept; the text is cut, on a word
   boundary where one is close. The line as it arrived is stored whole in the
   fold file, so the cut loses nothing.
3. NO REPEATS. A line whose text an index bullet already carries, or that
   shares its date and at least `DUPLICATE_CONTAINMENT` of its content words
   with one, is not added.
4. FOLD. When the result is over `budget`, the OLDEST `auto` lines already in
   the index move, unchanged, into the fold file (a topic note beside the
   index) until the index is back at `target`, and one pointer line to that
   file is left. Only a line carrying the `auto` stamp can move. A heading,
   prose, a pointer line, a dated line without the stamp (every line that
   was in an index before this module existed), anything inside a code fence:
   never moved, never rewritten. If the index is still over budget when no
   stamped line is left, the new lines are the ones not added.

   The fold is GATED (MC-892 U1, 2026-12-18). As first shipped it moved the
   oldest stamped line with no check that anything else would deliver it,
   into one shared note that unattended sessions are never given: the shape
   that lost 67 lines once already (delivered on 0 of 160 tasks). A stamped
   line now moves only when `may_fold(line)` says so. Config
   `index_fold_gate` picks who answers: `closed` (the default, and what any
   unknown value means) lets nothing move, so over budget the new line is
   the one refused, and its source entry is already in the archive;
   `verdict` asks the caller's `may_fold`, and with none given nothing
   moves; `ungated` is the behaviour before this change.

Crash order: the fold file is written (temp file, fsync, replace) BEFORE the
caller writes the index, so a crash in between leaves a line in both files
and never in neither; `fold_file_text` skips a line the file already holds.
The index itself is written by the caller's existing writer. A NUL byte in
the index or in the fold file refuses the whole call (MC-1085).

`plan` is the pure half (text in, text out). `guarded_append` adds the fold
file write and never raises: its callers are a background writer and a route.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from mc import state
from mc.core import _atomic_write_text, _log, now_iso
from mc.memory_note_frontmatter import topic_note_head
from mc.state import _get_mem_write_lock

# The ask was "about 200 bytes". The lines a person hand-shortened on
# 2026-12-17 run 174-195 bytes. BYTES, like the budget this protects.
LINE_BYTE_CAP = 200

# Same cutoff as mc.memory._ARCHIVE_DEDUPE_CONTAINMENT_THRESHOLD. Checked on
# the 2026-12-14 index: the one real repeated pair scores 0.82, the closest
# pair of different facts sharing a date scores 0.55.
DUPLICATE_CONTAINMENT = 0.6

# Under this many content words a ratio is noise (2 of 2 words in common is
# not the same fact). Such a line can only repeat another by its whole text.
_MIN_WORDS_FOR_OVERLAP = 4

AUTO_TAG = 'auto'
FOLD_FILE = 'index_folded_lines.md'

# MC-892 U1. Who may let a stamped line leave the index (`index_fold_gate`).
FOLD_GATE_KEY = 'index_fold_gate'
FOLD_GATE_CLOSED, FOLD_GATE_VERDICT, FOLD_GATE_UNGATED = (
    'closed', 'verdict', 'ungated')

_AUTO_RE = re.compile(r'^- \[(\d{4}-\d{2}-\d{2}) ' + AUTO_TAG + r'\]\s+(\S.*)$')
_DATED_RE = re.compile(
    r'^[-*+] \[(\d{4}-\d{2}-\d{2})(?: ' + AUTO_TAG + r')?\]\s+(\S.*)$')
_LEAD_STAMP_RE = re.compile(
    r'^\[(\d{4}-\d{2}-\d{2})(?: ' + AUTO_TAG + r')?\]\s+(\S.*)$')
_BULLET_RE = re.compile(r'^[-*+]\s+')
_LEAD_BULLET_RE = re.compile(r'^[-*+](?:\s+|$)')    # also a bullet with no text
_LINK_RE = re.compile(r'\[\[[^\]\n]+\]\]|\[[^\]\n]*\]\([^)\s]+\)')
_CUT_MARK = ' ...'
_WORD_RE = re.compile(r'[a-z0-9]+')


def nbytes(text):
    return len((text or '').encode('utf-8'))


def today():
    """The date a new line is stamped with (UTC, the clock `now_iso` uses)."""
    return now_iso()[:10]


def _default_tokens(text):
    return [t for t in _WORD_RE.findall((text or '').lower()) if len(t) >= 3]


def fold_path_for(mem_path):
    """The fold file that belongs to index file `mem_path`. A native index
    (`MEMORY.md`) has the memory dir to itself; the fallback index is
    `<project id>.md` in a dir every such project shares, so its fold file
    carries the same stem."""
    mem_path = Path(mem_path)
    if mem_path.name == 'MEMORY.md':
        return mem_path.parent / FOLD_FILE
    return mem_path.parent / f'{mem_path.stem}_{FOLD_FILE}'


def fold_pointer(fold_name=FOLD_FILE):
    """The one index line that points at the fold file. It names the stamp,
    so a reader of the index can tell what moves and how to stop it."""
    return (f'- [Folded index lines]({fold_name}) — `[date {AUTO_TAG}]` lines '
            f'move there oldest first when this index is over budget; '
            f'shortened lines are whole there. Delete `{AUTO_TAG}` to pin one.')


def has_pointer(index_text, fold_name=FOLD_FILE):
    return f']({fold_name})' in (index_text or '')


def is_auto(line):
    """-> (date, text) when `line` carries the machine-written stamp, else
    None. This is the ONLY test for "may be moved"."""
    m = _AUTO_RE.match((line or '').strip())
    return (m.group(1), m.group(2)) if m else None


def stamp(line, date=None):
    """-> `line` as a stamped index line, or None when it holds no text.

    A leading bullet is dropped; a leading `[YYYY-MM-DD]` (stamped or not) is
    kept as the line's date, otherwise `date` (default: today) is used. A date
    later than `date` is pulled back to it, since a line dated in the future
    would never be the oldest. Line breaks become spaces: one index line is
    one physical line.
    """
    date = date or today()
    text = ' '.join((line or '').split())
    text = _LEAD_BULLET_RE.sub('', text, count=1)
    m = _LEAD_STAMP_RE.match(text)
    if m:
        text = m.group(2)
        date = min(m.group(1), date)
    if not text:
        return None
    return f'- [{date} {AUTO_TAG}] {text}'


def _fits(body, cut, links, room):
    """The shortened body for a cut at `cut`, or None if it does not fit."""
    head = body[:cut].rstrip()
    if not head:
        return None
    tail = [body[s:e] for s, e in links if s >= cut]
    out = head + _CUT_MARK + ''.join(' ' + t for t in tail)
    return out if nbytes(out) <= room else None


def shorten(line, cap=LINE_BYTE_CAP):
    """-> `line` cut to at most `cap` bytes, or None when that cannot be done
    without losing a pointer. A line that already fits comes back unchanged.

    The stamp and every markdown link / wikilink are kept. A link that falls
    after the cut is moved up behind the cut mark. The cut is the longest that
    fits, pulled back to a space when one lies within the last 40% of the kept
    text (so a line is not ended mid-word when a word end is near).
    """
    line = (line or '').strip()
    if nbytes(line) <= cap:
        return line
    m = _AUTO_RE.match(line)
    prefix, body = (line[:m.start(2)], m.group(2)) if m else ('', line)
    links = [(k.start(), k.end()) for k in _LINK_RE.finditer(body)]
    room = cap - nbytes(prefix)

    def inside(cut):
        return any(s < cut < e for s, e in links)

    best = None
    # A character is at least one byte, so no cut past `room` can fit.
    for cut in range(min(len(body) - 1, max(room, 1)), 0, -1):
        if inside(cut):
            continue
        out = _fits(body, cut, links, room)
        if out is not None:
            best = (cut, out)
            break
    if best is None:
        return None
    for cut in range(best[0], int(best[0] * 0.6), -1):
        if body[cut].isspace() and not inside(cut):
            out = _fits(body, cut, links, room)
            if out is not None:
                best = (cut, out)
                break
    return prefix + best[1]


def _norm(line):
    return ' '.join((line or '').split())


def _bullet_parts(line):
    """-> (date or '', text) for a bullet line, else None."""
    s = _norm(line)
    m = _DATED_RE.match(s)
    if m:
        return m.group(1), m.group(2)
    if _BULLET_RE.match(s):
        return '', _BULLET_RE.sub('', s, count=1)
    return None


def find_duplicate(line, existing_lines, tokens=None):
    """-> the existing line that `line` repeats, or None.

    Only bullets are compared (a repeated heading or blank line is layout).
    A repeat is either the same text with the date and stamp set aside, or,
    for two lines carrying the SAME date, at least DUPLICATE_CONTAINMENT of
    the shorter line's content words present in the other. The date is
    required for the second test: the same subject on another day is a
    separate occasion, and (date, title) alone was tried on the archive and
    hid distinct facts (RC1, 2026-09-24), which is why overlap is measured on
    content words.
    """
    tokens = tokens or _default_tokens
    new = _bullet_parts(line)
    if new is None:
        return None
    new_date, new_text = new
    new_words = set(tokens(new_text))
    for ex in existing_lines or ():
        cur = _bullet_parts(ex)
        if cur is None:
            continue
        cur_date, cur_text = cur
        if cur_text == new_text:
            return ex
        if not new_date or cur_date != new_date:
            continue
        cur_words = set(tokens(cur_text))
        small = min(len(new_words), len(cur_words))
        if small < _MIN_WORDS_FOR_OVERLAP:
            continue
        if len(new_words & cur_words) / small >= DUPLICATE_CONTAINMENT:
            return ex
    return None


@dataclass
class AppendResult:
    """What one `guarded_append` call did. `text` is the index text the
    caller writes; it is the input, unchanged, when `changed` is False."""
    text: str
    added: list = field(default_factory=list)        # lines now in the index
    shortened: list = field(default_factory=list)    # [(as it arrived, as added)]
    duplicates: list = field(default_factory=list)   # [(line, line it repeats)]
    too_long: list = field(default_factory=list)     # could not be cut to the cap
    no_heading: list = field(default_factory=list)   # [(heading, line)]
    no_room: list = field(default_factory=list)      # index over budget without them
    folded: list = field(default_factory=list)       # [(heading, line)] moved out
    fold_blocked: list = field(default_factory=list)  # [(heading, line)] the gate kept in
    over_budget: tuple | None = None                 # (bytes, budget, over) on a refusal
    fold_file: str = ''                              # fold file written to, if any
    error: str = ''

    @property
    def changed(self):
        return bool(self.added or self.folded)


def _texts(rows):
    return [r[0] for r in rows]


def _size(rows):
    return nbytes('\n'.join(_texts(rows)))


def _index_of(rows, row):
    return next(i for i, r in enumerate(rows) if r is row)


def _append_at_end(rows, row, fold_name):
    """Put `row` at the end of the index: directly under a closing machine
    line (a stamped line or the fold pointer), otherwise after a blank line."""
    while rows and not rows[-1][0].strip():
        rows.pop()
    if rows:
        last = rows[-1][0]
        if not (is_auto(last) or has_pointer(last, fold_name)):
            rows.append(['', False])
    rows.append(row)


def _fold_candidates(rows):
    """Stamped lines that were in the index before this call, oldest first:
    [(date, position, heading, row)]. A line inside a code fence is not one."""
    out, heading, in_fence = [], '', False
    for i, row in enumerate(rows):
        s = row[0].strip()
        if s.startswith('```'):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if s.startswith('#'):
            heading = s.lstrip('#').strip()
            continue
        if row[1]:
            continue
        got = is_auto(s)
        if got:
            out.append((got[0], i, heading, row))
    out.sort(key=lambda c: (c[0], c[1]))
    return out


def fold_gate_mode():
    """-> the `index_fold_gate` setting as one of the three known words.
    Absent, empty, not a string, or a word this module does not know all
    read as `closed`: an unknown value is never permission to move a line."""
    raw = state.CONFIG.get(FOLD_GATE_KEY)
    mode = raw.strip().lower() if isinstance(raw, str) else ''
    if mode in (FOLD_GATE_VERDICT, FOLD_GATE_UNGATED):
        return mode
    return FOLD_GATE_CLOSED


def _allow_every_line(_line):
    return True


def plan(index_text, items, *, budget, target=None, date=None, tokens=None,
         fold_name=FOLD_FILE, require_fit=False, may_fold=None):
    """Pure half of `guarded_append`: decide what the index becomes.

    `items` is a list of lines; an item may be `(heading, line)` to place the
    line directly under the one index line equal to `heading`, the way the
    condense fold step does. A bare line goes to the end of the index.

    `budget` is the size the index may not exceed; folding aims at `target`
    (default `budget`) so one pass buys room for several later lines.
    `require_fit` is for a caller that refuses instead of dropping: if any new
    line cannot stay, nothing changes and `over_budget` carries the numbers.

    `may_fold(line) -> bool` is the fold gate (MC-892 U1): a stamped line
    moves only when it returns true. With none given no stamped line moves.
    It is asked only when the index would be over `budget`; the stamped
    lines it kept in come back in `fold_blocked`.
    """
    date = date or today()
    target = budget if target is None else min(target, budget)
    res = AppendResult(text=index_text or '')
    rows = [[ln, False] for ln in (index_text or '').splitlines()]
    new_rows = []                         # [(row, as it arrived)] in add order
    for item in items or ():
        under, raw = (None, item) if isinstance(item, str) else item
        full = stamp(raw, date)
        if full is None:
            continue
        line = shorten(full)
        if line is None:
            res.too_long.append(full)
            continue
        have = _texts(rows)
        dup = find_duplicate(full, have, tokens)
        if dup is None and line != full:
            dup = find_duplicate(line, have, tokens)
        if dup is not None:
            res.duplicates.append((line, dup))
            continue
        row = [line, True]
        if under is None:
            _append_at_end(rows, row, fold_name)
        else:
            hits = [i for i, t in enumerate(have) if t.strip() == under.strip()]
            if len(hits) != 1:
                res.no_heading.append((under, line))
                continue
            rows.insert(hits[0] + 1, row)
        new_rows.append((row, full))
    if not new_rows:
        return res

    def ensure_pointer():
        if has_pointer('\n'.join(_texts(rows)), fold_name):
            return None
        ptr = [fold_pointer(fold_name), False]
        while rows and not rows[-1][0].strip():
            rows.pop()
        if rows and not _BULLET_RE.match(rows[-1][0].strip()):
            rows.append(['', False])
        rows.append(ptr)
        return ptr

    our_pointer = None
    if any(row[0] != full for row, full in new_rows):
        our_pointer = ensure_pointer()
    asked = _size(rows)                   # every new line in, nothing moved yet
    folded = []
    if asked > budget:
        allowed = []
        for cand in _fold_candidates(rows):
            if may_fold is not None and may_fold(cand[3][0]):
                allowed.append(cand)
            else:
                res.fold_blocked.append((cand[2], cand[3][0]))
        cands = allowed
        if cands:
            our_pointer = our_pointer or ensure_pointer()
            for _d, _i, heading, row in cands:
                if _size(rows) <= target:
                    break
                del rows[_index_of(rows, row)]
                folded.append((heading, row[0]))
    # Still over with every older stamped line the gate allowed gone: what
    # is left is not machinery's to move, so the newest new lines are the
    # ones that go.
    dropped = []
    while new_rows and _size(rows) > budget:
        row, full = new_rows.pop()
        del rows[_index_of(rows, row)]
        dropped.append(row[0])
    if our_pointer is not None and not folded and not any(
            row[0] != full for row, full in new_rows):
        del rows[_index_of(rows, our_pointer)]      # nothing left to point at
        our_pointer = None
    if dropped and (require_fit or (
            not new_rows and _size(rows) >= nbytes(index_text or ''))):
        # Refusing caller, or a fold that would not have made the index any
        # smaller: leave everything exactly as it was.
        res.no_room = list(reversed(dropped))
        res.over_budget = (asked, budget, asked - budget)
        return res
    res.no_room = list(reversed(dropped))
    res.added = [row[0] for row, _full in new_rows]
    res.shortened = [(full, row[0]) for row, full in new_rows if row[0] != full]
    res.folded = folded
    if res.changed:
        while rows and not rows[-1][0].strip():
            rows.pop()
        res.text = '\n'.join(_texts(rows))
    left = _size(rows)
    if left > budget:
        res.over_budget = (left, budget, left - budget)
    return res


def _fold_head(fold_path):
    """Frontmatter for a new fold file. `origin: unattended` is the stamp a
    server-written note with no session identity gets, so the note is withheld
    from unattended consumers like any other machine-written one."""
    return topic_note_head(
        name=fold_path.stem.replace('_', '-'),
        description=('Machine-written lines moved out of the always-loaded '
                     'memory index when it went over its size budget, and '
                     'the full text of lines that were shortened to fit it.'),
        note_type='reference', origin='unattended',
        generated_by='index-guard', generated_at=now_iso())


def fold_file_text(existing, folded, whole, date, head=''):
    """-> the fold file's text after this call's lines are added.

    Append-only: `existing` is kept byte for byte. `folded` ([(heading,
    line)]) goes under `## Folded <date>`, grouped by the index heading each
    line came from; `whole` (lines as they arrived, before shortening) under
    `## Stored whole <date>`. A line the file already holds is not added
    again (a crash between this file's write and the index's). `head` is the
    frontmatter block, used only when the file is new.
    """
    have = {ln.strip() for ln in (existing or '').splitlines()}
    block = []
    groups = {}
    for heading, ln in folded or ():
        if ln.strip() not in have:
            groups.setdefault(heading or 'No heading', []).append(ln.strip())
            have.add(ln.strip())
    if groups:
        block.append(f'## Folded {date}')
        for heading, lns in groups.items():
            block += ['', f'### {heading}', *lns]
    fresh = []
    for ln in whole or ():
        if ln.strip() not in have:
            fresh.append(ln.strip())
            have.add(ln.strip())
    if fresh:
        block += ([''] if block else []) + [f'## Stored whole {date}', '', *fresh]
    if not block:
        return existing or ''
    if existing and existing.strip():
        base = existing.rstrip('\n') + '\n\n'
    else:
        base = (head or '') + (
            'Lines that were in the always-loaded index and were written by '
            f'machinery (stamped `[date {AUTO_TAG}]`). "Folded" lines were '
            'moved here, unchanged, oldest first, when the index went over '
            'its size budget. "Stored whole" lines are still in the index in '
            'a shortened form; this is their full text. Nothing here was '
            'deleted.\n\n')
    return base + '\n'.join(block) + '\n'


def guarded_append(index_text, items, *, fold_path, budget, target=None,
                   date=None, tokens=None, require_fit=False, project_id='',
                   log=_log, may_fold=None):
    """THE way to add lines to the index. -> AppendResult; the caller writes
    `result.text` with its own index writer when `result.changed`.

    The caller holds the project's index lock (`_get_mem_write_lock(pid)`) and
    passes the index text it read under it. See `plan` for `items`, `budget`,
    `target` and `require_fit`. When lines were folded out or shortened, the
    fold file at `fold_path` has been written (fsynced, replaced) by the time
    this returns, under the per-project topic lock, which no path takes
    before the index lock.

    Whether a stamped line may fold is `index_fold_gate` (see rule 4):
    `closed` ignores `may_fold`, `verdict` uses it, `ungated` lets every
    stamped line move. A refusal caused by the gate is logged as such.

    Never raises. On any failure, a NUL byte in either file included, the
    result carries `error`, `text` is the input and nothing was written.
    """
    index_text = index_text or ''
    try:
        if '\x00' in index_text:
            return AppendResult(text=index_text,
                                error='index holds NUL bytes; restore it first')
        date = date or today()
        fold_path = Path(fold_path)
        gate = fold_gate_mode()
        if gate == FOLD_GATE_UNGATED:
            allow = _allow_every_line
        elif gate == FOLD_GATE_VERDICT:
            allow = may_fold
        else:
            allow = None
        res = plan(index_text, items, budget=budget, target=target, date=date,
                   tokens=tokens, fold_name=fold_path.name,
                   require_fit=require_fit, may_fold=allow)
        if res.folded or res.shortened:
            with _get_mem_write_lock(f'topic:{project_id}'):
                existing = (fold_path.read_text(encoding='utf-8')
                            if fold_path.exists() else '')
                if '\x00' in existing:
                    return AppendResult(
                        text=index_text,
                        error=f'{fold_path.name} holds NUL bytes; restore it first')
                text = fold_file_text(
                    existing, res.folded, [full for full, _s in res.shortened],
                    date, '' if existing.strip() else _fold_head(fold_path))
                if text != existing:
                    fold_path.parent.mkdir(parents=True, exist_ok=True)
                    _atomic_write_text(fold_path, text)
            res.fold_file = fold_path.name
        if log is not None:
            if res.folded:
                log(f"[mem-index] {project_id}: index over the {budget} B "
                    f"budget; moved {len(res.folded)} stamped line(s), oldest "
                    f"{res.folded[0][1][3:13]}, to {fold_path.name} "
                    f"({nbytes(index_text)} -> {nbytes(res.text)} B; nothing "
                    f"deleted)")
            if res.shortened:
                log(f"[mem-index] {project_id}: {len(res.shortened)} new index "
                    f"line(s) over {LINE_BYTE_CAP} B shortened; full text in "
                    f"{fold_path.name}")
            if res.duplicates:
                log(f"[mem-index] {project_id}: {len(res.duplicates)} new "
                    f"index line(s) not added, already in the index "
                    f"({res.duplicates[0][0][:60]!r})")
            if res.no_room and res.fold_blocked:
                log(f"[mem-index] {project_id}: {len(res.no_room)} new index "
                    f"line(s) not added; the index is over its {budget} B "
                    f"budget and {FOLD_GATE_KEY} is '{gate}': "
                    f"{len(res.fold_blocked)} stamped line(s) stay because "
                    f"no delivery verdict lets them move. The source of a "
                    f"refused line is already in the archive.")
            elif res.no_room:
                log(f"[mem-index] {project_id}: {len(res.no_room)} new index "
                    f"line(s) not added; the index is over its {budget} B "
                    f"budget with no stamped line left to move. What remains "
                    f"is hand-curated and needs a person to shorten it.")
        return res
    except Exception as e:
        if log is not None:
            log(f"[mem-index] {project_id}: guarded append failed, index "
                f"left as it was: {e}")
        return AppendResult(text=index_text, error=str(e) or type(e).__name__)
