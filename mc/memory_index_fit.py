"""Keep the always-loaded index inside what the Claude CLI loads (MC-1134 U1).

The Claude CLI loads MEMORY.md up to a limit of its own and drops whole lines
after it. Only the agent is told. `index_byte_budget` is a different limit in
a different unit (UTF-8 bytes of the text, line ends as `\\n`), enforced on
the server's own writers; the writer that takes an index over is the agent's
own file or shell tool, which no server function sees
(docs/MEMORY_INDEX_OWNER_SPEC.md 2.1, 2.2). So the limit is held after the
fact, at the one point every managed write passes: `_commit_managed_entry`.

WHAT THE CLI DOES (measured 2026-12-24 on CLI 2.1.357, Windows; spec 2.3).
It removes blank space from both ends of the file, then:

* over `CLI_CUT_LINES` lines: only the first `CLI_CUT_LINES` are considered;
* over `CLI_CUT_CHARS` characters: it keeps the whole lines that end at or
  before that many characters and drops the rest.

A character is a UTF-16 unit (the length a JavaScript string reports), so a
character outside the basic plane counts twice and a three-byte character
once. Carriage returns count. `cli_view` is that rule and nothing else; every
row of the spec's table is a test case. A first line longer than the limit
with no line end before it is cut inside the line; that case was not
measured, it is how a search backwards for a line end behaves when it finds
none, and `repair` refuses it instead of guessing.

LINE ENDS. `core._atomic_write_text` opens the file in text mode, so on
Windows each `\\n` in the string reaches the disk as two bytes and the CLI
counts both. The string is therefore never the thing to measure on its own:
`cli_view(text, crlf=True)` measures the string as that write would leave
it, and `fit_at_commit` measures the bytes that are on the disk before it
decides anything and again after it wrote.

WHAT THE REPAIR MAY DO (decided 2026-12-24, journal d01c0e9d). It may
shorten or move lines a person wrote, which the guarded append never does,
and only under all of these:

1. the CLI is cutting the file: an index that fits is never written here;
2. a person set `index_cli_fit` to `repair` (`report`, the default, tells a person and changes no
   file, `off` does nothing; a word this module does not know reads as
   `report`, never as permission to rewrite);
3. the full text of every line it shortens or moves is in the fold file
   (temp file, fsync, replace) BEFORE the index is replaced, so a crash in
   between leaves a line in both files and never in neither;
4. the index bytes are the bytes the commit read. An agent's shell can write
   the file between that read and the replace. They are read again just
   before the replace, and if anything differs nothing is written to the
   index in this commit: the next commit starts from the new bytes.

Order of work: lines over `LINE_BYTE_CAP` bytes are shortened first, longest
first, with `memory_index_guard.shorten` (every link is kept), stopping as
soon as the file fits. Only if it is still over a limit do lines leave: the
ones at the end, which the CLI was already dropping, and one line more when
room is needed for the pointer to the fold file. Headings, lines inside a
code fence, table rows and HTML comments are never shortened; cut short they
stop meaning what they meant.

TELLING A PERSON. Through `mc.health_notice`, the server's one notice per
condition: a file that is being cut raises one notice that stays up until
the file fits, however many commits pass; a repair raises one notice that
names the file and the counts. `tools/memory-eval/index_cap_rule.py`, the
weekly rule, takes its limits from the constants here.

Never import `server` from here: the weekly rule imports this module.
"""
from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from mc import health_notice
from mc import memory_index_guard as _guard
from mc import state
from mc.core import _atomic_write_text, _log, now_iso
from mc.memory_note_frontmatter import topic_note_head
from mc.state import _get_mem_write_lock

# Measured, not read: the CLI is a compiled program. Re-measure after a CLI
# update (docs/MEMORY_INDEX_OWNER_SPEC.md unit U6 keeps the probe).
CLI_VERSION_MEASURED = '2.1.357'
CLI_CUT_CHARS = 25_000
CLI_CUT_LINES = 200
# Only the native index is loaded by the CLI. The fallback index
# (`<project id>.md`) is read by the server, which does not cut it.
CLI_INDEX_NAME = 'MEMORY.md'

CONFIG_KEY = 'index_cli_fit'
MODE_OFF, MODE_REPORT, MODE_REPAIR = 'off', 'report', 'repair'
MODES = (MODE_OFF, MODE_REPORT, MODE_REPAIR)
# Ron, 2026-12-18 (MC-892): alarm on a cut, no machine removal for now. The
# repair therefore runs only where a person has set it.
DEFAULT_MODE = MODE_REPORT

NOTICE_CUT = 'memory-index-cut:'
NOTICE_REPAIRED = 'memory-index-repaired:'

_BULLET_RE = re.compile(r'^[-*+]\s+')

# False runs a notice in the calling thread (the tests do that).
NOTICES_IN_THREAD = True


# ── the setting ─────────────────────────────────────────────────────────────

def fit_mode():
    """-> `index_cli_fit` as one of the three known words. Absent or empty is
    the default (`report`). Anything else this module does not know reads as
    `report`: an unknown value is never permission to rewrite a line."""
    raw = state.CONFIG.get(CONFIG_KEY)
    if raw is None or raw == '':
        return DEFAULT_MODE
    mode = raw.strip().lower() if isinstance(raw, str) else ''
    return mode if mode in MODES else MODE_REPORT


def validate_mode(value):
    """-> the word to store, or ValueError. For the settings route, so a
    value the reader would have to guess at is refused, not saved."""
    mode = value.strip().lower() if isinstance(value, str) else ''
    if mode not in MODES:
        raise ValueError(f"{CONFIG_KEY} must be 'off', 'report' or 'repair'")
    return mode


def platform_crlf():
    """Does a text-mode write on this machine put two bytes at a line end?"""
    return os.linesep == '\r\n'


# ── what the CLI loads ──────────────────────────────────────────────────────

def _u16(text):
    return len(text.encode('utf-16-le', 'surrogatepass')) // 2


@dataclass(frozen=True)
class CliView:
    """What the CLI makes of one index. Line numbers are of the text with
    the blank space at both ends removed, as the CLI's own warning counts."""
    chars: int = 0            # UTF-16 units, carriage returns included
    lines: int = 0
    kept_lines: int = 0       # whole lines that reach a chat
    mid_line: bool = False    # the first line alone is over the limit

    @property
    def cut(self):
        return self.kept_lines < self.lines

    @property
    def dropped_lines(self):
        return self.lines - self.kept_lines

    @property
    def first_dropped(self):
        """1-based number of the first line the CLI drops, 0 when none."""
        return self.kept_lines + 1 if self.cut else 0


def cli_view(text, crlf=False):
    """-> CliView of index `text`.

    `text` is measured as given, carriage returns and all, so pass the
    decoded bytes of the file to see what the CLI sees today. `crlf=True`
    measures a string that is about to go through a text-mode write on a
    machine whose line end is two bytes: every `\\n` in it becomes `\\r\\n`,
    which is what `core._atomic_write_text` does there.
    """
    text = text or ''
    if crlf:
        text = text.replace('\n', '\r\n')
    trimmed = text.strip()
    if not trimmed:
        return CliView()
    lines = trimmed.split('\n')
    head = lines[:CLI_CUT_LINES]
    kept = len(head)
    mid = False
    if sum(_u16(ln) for ln in head) + len(head) - 1 > CLI_CUT_CHARS:
        # The last line end at or before the limit; lines after it go.
        kept, pos = 0, -1
        for i, ln in enumerate(head[:-1]):
            pos += _u16(ln) + 1           # where the line end after line i sits
            if pos > CLI_CUT_CHARS:
                break
            kept = i + 1
        mid = kept == 0
    return CliView(chars=_u16(trimmed), lines=len(lines), kept_lines=kept,
                   mid_line=mid)


def _decode(raw):
    return raw.decode('utf-8', 'replace')


def _as_read(raw_text):
    """Decoded file bytes as a text-mode read returns them."""
    return raw_text.replace('\r\n', '\n').replace('\r', '\n')


# ── the refusal the server's own writers get ────────────────────────────────

class CliOverflow(tuple):
    """`_index_overflow`'s three numbers, for a text the byte budget allows
    and the CLI would cut: (bytes, bytes the CLI would load, bytes it would
    drop). `detail` says so in words; the route puts it in the 413 body."""
    detail = ''


def cli_overflow(candidate_text, mem_path=None):
    """-> None when the CLI would load all of `candidate_text` once it is
    written, else a `CliOverflow`. `mem_path`, when given, lets an index the
    CLI never loads through. `index_cli_fit: off` turns the check off.
    Never raises."""
    try:
        if fit_mode() == MODE_OFF:
            return None
        if mem_path is not None and Path(mem_path).name != CLI_INDEX_NAME:
            return None
        view = cli_view(candidate_text, platform_crlf())
        if not view.cut:
            return None
        n = _guard.nbytes(candidate_text)
        kept = '\n'.join((candidate_text or '').strip().split('\n')[:view.kept_lines])
        kept_bytes = min(_guard.nbytes(kept) if kept else CLI_CUT_CHARS, n - 1)
        out = CliOverflow((n, kept_bytes, n - kept_bytes))
        out.detail = (
            f'The Claude CLI loads the first {CLI_CUT_LINES} lines or '
            f'{CLI_CUT_CHARS:,} characters of {CLI_INDEX_NAME}. This text has '
            f'{view.lines} lines and {view.chars:,} characters as it would be '
            f'saved, so its last {_count(view.dropped_lines, "line")} would '
            f'reach no chat.')
        return out
    except Exception as e:
        _log(f"[mem-fit] CLI fit check failed, treated as fitting: {e}")
        return None


# ── the repair: text in, text out ───────────────────────────────────────────

@dataclass
class FitResult:
    """What `plan` decided. `text` is the index text to write; it is the
    input, unchanged, when `changed` is False."""
    text: str
    before: CliView = field(default_factory=CliView)
    after: CliView = field(default_factory=CliView)
    shortened: list = field(default_factory=list)   # [(line as it was, as kept)]
    moved: list = field(default_factory=list)       # lines that left, in order
    context: str = ''                               # index heading over moved[0]
    layout: bool = False       # only blank lines at the end went
    fold_file: str = ''
    error: str = ''

    @property
    def changed(self):
        return bool(self.shortened or self.moved or self.layout)


def fit_pointer(fold_name=_guard.FOLD_FILE):
    """The index line that points at the fold file, used when the index has
    none. `memory_index_guard.has_pointer` recognises it, so the guarded
    append does not add a second one."""
    return (f'- [Lines moved out of this index]({fold_name}): Claude loads '
            f'only the first {CLI_CUT_LINES} lines or {CLI_CUT_CHARS:,} '
            f'characters. Lines past that are whole there, and so are '
            f'shortened ones.')


def _is_heading(line):
    return line.lstrip().startswith('#')


def _shorten(line):
    """`line` cut to the line limit with its indent kept, or None."""
    body = line.strip()
    indent = line[:len(line) - len(line.lstrip())]
    short = _guard.shorten(body, _guard.LINE_BYTE_CAP - _guard.nbytes(indent))
    if short is None or _guard.nbytes(short) >= _guard.nbytes(body):
        return None
    return indent + short


def _may_shorten(rows, limit, fold_name):
    """Positions in `rows[:limit]` of lines that may be shortened, longest
    first. Structure is left alone: see the module docstring."""
    out, in_fence = [], False
    for i, row in enumerate(rows[:limit]):
        s = row[0].strip()
        if s.startswith('```'):
            in_fence = not in_fence
            continue
        if (in_fence or _is_heading(s) or s.startswith('|') or '<!--' in s
                or '-->' in s or _guard.has_pointer(s, fold_name)):
            continue
        if _guard.nbytes(s) > _guard.LINE_BYTE_CAP:
            out.append(i)
    out.sort(key=lambda i: (-_guard.nbytes(rows[i][0]), i))
    return out


def plan(index_text, *, crlf=False, fold_name=_guard.FOLD_FILE):
    """Pure half of the repair: decide what the index becomes.

    `crlf` says how the result will be measured (see `cli_view`): pass
    `platform_crlf()` for a text that `_atomic_write_text` will write.
    Returns the input unchanged when it already fits, and unchanged with
    `error` set when no whole line can be kept.
    """
    text = (index_text or '').rstrip()
    res = FitResult(text=index_text or '')
    res.before = res.after = cli_view(text, crlf)
    if not res.before.cut:
        return res
    rows = [[ln, None] for ln in text.split('\n')]   # [text now, text before]
    pointer = next((r[0] for r in rows if _guard.has_pointer(r[0], fold_name)),
                   fit_pointer(fold_name))

    def build(kept):
        out = [r[0] for r in kept]
        while out and not out[-1].strip():
            out.pop()
        if not any(_guard.has_pointer(t, fold_name) for t in out):
            if out and not _BULLET_RE.match(out[-1].strip()):
                out.append('')
            out.append(pointer)
        return '\n'.join(out)

    lead = next((i for i, r in enumerate(rows) if r[0].strip()), 0)
    limit = min(len(rows), lead + CLI_CUT_LINES)

    # 1. Shorten, longest first, until the part the CLI considers fits.
    def head_over():
        return cli_view(build(rows[:limit]), crlf).chars > CLI_CUT_CHARS

    if head_over():
        for i in _may_shorten(rows, limit, fold_name):
            short = _shorten(rows[i][0])
            if short is None:
                continue
            rows[i] = [short, rows[i][0]]
            if not head_over():
                break

    # 2. Still over a limit: lines leave from the end, where the CLI was
    # already dropping them.
    gone = []
    while len(rows) - lead > CLI_CUT_LINES:
        gone.append(rows.pop())
    while rows and cli_view(build(rows), crlf).cut:
        gone.append(rows.pop())
    if not any(r[0].strip() for r in rows):
        res.error = (f'the first line alone is over {CLI_CUT_CHARS:,} '
                     f'characters and cannot be shortened')
        return res
    gone.reverse()
    # The pointer is not content: `build` puts it back. A line that was
    # shortened and then left anyway leaves as it was written.
    res.moved = [r[1] or r[0] for r in gone
                 if not _guard.has_pointer(r[0], fold_name)]
    while res.moved and not res.moved[0].strip():
        res.moved.pop(0)
    while res.moved and not res.moved[-1].strip():
        res.moved.pop()
    res.shortened = [(r[1], r[0]) for r in rows if r[1] is not None]
    if res.moved and not _is_heading(res.moved[0]):
        res.context = next((r[0].strip() for r in reversed(rows)
                            if _is_heading(r[0])), '')
    new_text = build(rows)
    res.layout = not (res.shortened or res.moved) and new_text != text
    if not res.changed:
        return res
    res.text = new_text
    res.after = cli_view(res.text, crlf)
    if res.after.cut:                      # cannot happen; never write it
        res = FitResult(text=index_text or '', before=res.before,
                        after=res.before,
                        error='the repaired text would still be cut')
    return res


# ── the fold file ───────────────────────────────────────────────────────────

def _fold_head(fold_path):
    """Frontmatter for a new fold file. `origin: unattended` is the stamp a
    server-written note with no session identity gets, as in
    `memory_index_guard._fold_head`: the note is withheld from unattended
    readers like any other the server wrote."""
    return topic_note_head(
        name=fold_path.stem.replace('_', '-'),
        description=('Lines moved out of the always-loaded memory index when '
                     'it went over a size limit, and the full text of lines '
                     'that were shortened to fit it.'),
        note_type='reference', origin='unattended',
        generated_by='index-fit', generated_at=now_iso())


def fold_file_text(existing, moved, whole, date, head='', context=''):
    """-> the fold file's text after this repair's lines are added.

    Append-only: `existing` is kept byte for byte. `moved` goes, in index
    order and unchanged, under `## Moved <date>`; `whole` (lines as they
    were before shortening) under `## Stored whole <date>`. A line the file
    already holds is not added again: that is what a crash between this
    file's write and the index's leaves behind. `context` is the index
    heading the first moved line sat under. `head` is the frontmatter, used
    only when the file is new.
    """
    have = {ln.strip() for ln in (existing or '').splitlines()}
    block = []
    kept = []
    for ln in moved or ():
        s = ln.strip()
        if not s:
            if kept and kept[-1] != '':
                kept.append('')
        elif _is_heading(s):
            kept.append(ln.rstrip())
        elif s not in have:
            kept.append(ln.rstrip())
            have.add(s)
    # A heading the file already holds, with nothing new under it, is a
    # repeat of the same move.
    pruned = []
    for i, ln in enumerate(kept):
        if ln and _is_heading(ln) and ln.strip() in have:
            rest = kept[i + 1:]
            body = next((x for x in rest if x), '')
            if not body or _is_heading(body):
                continue
        pruned.append(ln)
    while pruned and not pruned[-1]:
        pruned.pop()
    while pruned and not pruned[0]:
        pruned.pop(0)
    if pruned:
        block += [f'## Moved {date}: past what the Claude CLI loads', '']
        if context and not _is_heading(pruned[0]):
            block += [f'(These lines were under "{context}" in the index.)', '']
        block += pruned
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
            'Lines taken out of the always-loaded memory index. "Moved" '
            'lines were at the end of the index, past what the Claude CLI '
            f'loads ({CLI_CUT_LINES} lines or {CLI_CUT_CHARS:,} characters), '
            'so no chat was receiving them; they are whole and unchanged '
            'here. "Stored whole" lines are still in the index in a '
            'shortened form; this is their full text. Nothing here was '
            'deleted.\n\n')
    return base + '\n'.join(block) + '\n'


def repair(curated, fold_path, *, crlf=None, date=None, project_id=''):
    """Section 3 steps 3 and 4 of the spec. -> FitResult; the caller writes
    `result.text` when `result.changed`.

    The caller holds the project's index lock. When lines were shortened or
    moved, the fold file at `fold_path` has been written (fsynced, replaced)
    by the time this returns, under the per-project topic lock, which no
    path takes before the index lock.

    Never raises. On any failure, a NUL byte in either file included, the
    result carries `error`, `text` is the input and nothing was written.
    """
    curated = curated or ''
    try:
        if '\x00' in curated:
            return FitResult(text=curated,
                             error='index holds NUL bytes; restore it first')
        fold_path = Path(fold_path)
        res = plan(curated, crlf=platform_crlf() if crlf is None else crlf,
                   fold_name=fold_path.name)
        if not res.changed:
            return res
        with _get_mem_write_lock(f'topic:{project_id}'):
            existing = (fold_path.read_text(encoding='utf-8')
                        if fold_path.exists() else '')
            if '\x00' in existing:
                return FitResult(
                    text=curated, before=res.before, after=res.before,
                    error=f'{fold_path.name} holds NUL bytes; restore it first')
            text = fold_file_text(
                existing, res.moved, [full for full, _short in res.shortened],
                date or _guard.today(),
                '' if existing.strip() else _fold_head(fold_path), res.context)
            if text != existing:
                fold_path.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write_text(fold_path, text)
        res.fold_file = fold_path.name
        return res
    except Exception as e:
        return FitResult(text=curated, error=str(e) or type(e).__name__)


# ── telling a person, once per state ────────────────────────────────────────

_told: dict = {}                 # project id -> the state last acted on here
_told_lock = threading.Lock()


def _count(n, word):
    return f'{n} {word}' if n == 1 else f'{n} {word}s'


def _deliver(fn):
    def run():
        try:
            fn()
        except Exception as e:
            _log(f"[mem-fit] notice failed: {e}")
    if NOTICES_IN_THREAD:
        # The caller holds the index lock; a notice saves the Inbox and may
        # push to a phone, and neither belongs under that lock.
        threading.Thread(target=run, name='index-fit-notice', daemon=True).start()
    else:
        run()


def _name(project):
    return str((project or {}).get('name') or (project or {}).get('id') or 'project')


def _measure(view):
    return f'{_count(view.lines, "line")} and {view.chars:,} characters'


def _tell_fits(project):
    pid = str((project or {}).get('id') or '')
    with _told_lock:
        if _told.get(pid) == 'fits':
            return
        _told[pid] = 'fits'
    _deliver(lambda: health_notice.clear(NOTICE_CUT + pid))


def _tell_cut(project, mem_path, view, why):
    """The standing notice: raised once, up until the file fits again."""
    pid = str((project or {}).get('id') or '')
    with _told_lock:
        if _told.get(pid) == 'cut':
            return
        _told[pid] = 'cut'
    body = (f'{_name(project)}: {mem_path} has {_measure(view)}. Claude loads '
            f'the first {CLI_CUT_LINES} lines or {CLI_CUT_CHARS:,} characters, '
            f'so the last {_count(view.dropped_lines, "line")} reach no chat. '
            f'{why}')
    _log(f"[mem-fit] {pid}: {body}")

    def send():
        key = NOTICE_CUT + pid
        if (not health_notice.raise_notice(
                key, 'Memory index is being cut short', body, project_id=pid)
                and getattr(health_notice, '_path', None) is not None
                and key not in health_notice.keys(key)):
            # The Inbox row was not saved: say it again at the next commit.
            with _told_lock:
                if _told.get(pid) == 'cut':
                    _told.pop(pid, None)
    _deliver(send)


def _tell_repaired(project, mem_path, res, before):
    pid = str((project or {}).get('id') or '')
    with _told_lock:
        _told[pid] = 'fits'
    if res.shortened or res.moved:
        did = (f'Shortened {_count(len(res.shortened), "line")} and moved '
               f'{_count(len([m for m in res.moved if m.strip()]), "line")} '
               f'to {res.fold_file} in the same folder. Nothing was deleted.')
    else:
        did = ('No line was shortened or moved; only blank lines or line '
               'ends changed.')
    body = (f'{_name(project)}: {mem_path} had {_measure(before)}, and Claude '
            f'was loading only the first {_count(before.kept_lines, "line")}. '
            f'{did}')
    _log(f"[mem-fit] {pid}: {body}")

    def send():
        health_notice.clear(NOTICE_CUT + pid)
        health_notice.clear(NOTICE_REPAIRED + pid)    # one row per project
        health_notice.raise_notice(
            NOTICE_REPAIRED + pid, 'Memory index repaired', body,
            project_id=pid, alarm=False)
    _deliver(send)


# ── the one call the managed commit makes ───────────────────────────────────

@dataclass
class CommitFit:
    """`handled` True: the caller must not write the index in this commit
    (the repair wrote it, or the file changed under the commit and is left
    alone). `state`: off, fits, cut, repaired, changed, error."""
    handled: bool = False
    state: str = ''
    result: FitResult | None = None


def fit_at_commit(mem_path, curated, existing, *, project=None):
    """Called by `_commit_managed_entry`, under the index lock, in place of
    nothing: when it returns `handled` False the caller writes `curated` the
    way it always did.

    `curated` is the index text the commit is about to write back and
    `existing` the file text it read at its start (a text-mode read).

    Never raises: any failure is logged and returns `handled` False.
    """
    pid = str((project or {}).get('id') or '')
    try:
        mode = fit_mode()
        mem_path = Path(mem_path)
        if mode == MODE_OFF or mem_path.name != CLI_INDEX_NAME:
            return CommitFit(state='off')
        raw = mem_path.read_bytes() if mem_path.exists() else b''
        on_disk = _decode(raw)
        text = (curated or '').rstrip()
        out = (text + '\n') if text else ''
        # What the CLI will see once this commit is done WITHOUT a repair:
        # the caller rewrites the file only when its text differs, and a
        # rewrite goes through the text-mode writer.
        crlf = platform_crlf()
        rewrites = _as_read(on_disk) != out
        view = cli_view(out, crlf) if rewrites else cli_view(on_disk)
        if not view.cut:
            _tell_fits(project)
            return CommitFit(state='fits')
        if mode != MODE_REPAIR:
            _tell_cut(project, mem_path, view,
                      f'Nothing was changed: {CONFIG_KEY} is "{mode}".')
            return CommitFit(state='cut')
        if _as_read(on_disk) != (existing or ''):
            _log(f"[mem-fit] {pid}: {mem_path.name} changed while the commit "
                 f"ran; not repaired and not written in this commit")
            return CommitFit(handled=True, state='changed')
        fold_path = _guard.fold_path_for(mem_path)
        res = repair(text, fold_path, crlf=crlf, project_id=pid)
        if res.error or (not res.changed and res.before.cut):
            _tell_cut(project, mem_path, view,
                      f'It was not repaired: {res.error or "no line could be shortened or moved"}. '
                      f'It needs a person to shorten it.')
            return CommitFit(state='cut', result=res)
        # An agent's shell can write the file at any moment. Its bytes must
        # still be the ones this repair was planned from.
        if (mem_path.read_bytes() if mem_path.exists() else b'') != raw:
            _log(f"[mem-fit] {pid}: {mem_path.name} changed just before the "
                 f"repair was written; left as it is. The lines are also in "
                 f"{fold_path.name}; nothing was lost")
            return CommitFit(handled=True, state='changed', result=res)
        _atomic_write_text(mem_path, res.text.rstrip() + '\n')
        after = cli_view(_decode(mem_path.read_bytes()))
        if after.cut:
            _tell_cut(project, mem_path, after,
                      'A repair was written and the file is still over. '
                      'It needs a person to shorten it.')
            return CommitFit(handled=True, state='cut', result=res)
        _tell_repaired(project, mem_path, res, view)
        return CommitFit(handled=True, state='repaired', result=res)
    except Exception as e:
        _log(f"[mem-fit] {pid}: fit check failed, index written as before: {e}")
        return CommitFit(state='error')
