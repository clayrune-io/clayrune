"""Forget this conversation: take one chat out of memory, reversibly.

`forget()` does six things for one conversation:

  a. marks every id it has in the off-the-record registry and stamps its
     agent-log rows with the off-the-record marker, so nothing ingests it
     again even if the registry file is lost (mc/off_record.py);
  b. removes its rows from the cold search index, its subagents' included;
  c. removes the session-log lines attributable to it (SESSION_LOG.md, the
     archive, and its live watermark);
  d. MOVES topic notes whose provenance names only this conversation into
     an archive outside the live memory dir, and drops their index pointers;
  e. MOVES the Distiller's proposed artifacts whose evidence names it
     (mc/conversation_forget_artifacts.py), and lists promoted skills that
     name it for a person to review. Promoted skills are never touched;
  f. MOVES the Distiller's stored signals of it (the text a later session
     would rebuild such an artifact from, mc/conversation_forget_signals.py).

Nothing is deleted. Every byte that leaves the memory dir is kept under
~/.clayrune/forgotten/<project>/<forget_id>/ with a manifest, and `undo()`
puts it back. The transcript file is never read for writing or touched.

The manifest is also the conversation's TOMBSTONE. While it is not undone,
`reapply()` runs the purge again: a restored backup, a rolled-back restore
point or a hand-copied file can bring the removed lines, notes and unmarked
rows back. mc/off_record_repair.py calls it for every tombstone at every
server start and after a restore.

DELETE ONLY BY EXACT IDENTITY, NEVER BY RESEMBLANCE (Dave, 2026-12-01; the
rule and its reason are in mc/conversation_forget_exact.py). The record
holds a fingerprint of every line, pointer and note it removed, and a
re-apply removes only what an id or a fingerprint names. It never matches a
title, a date or a note's filename: those recur across conversations, and a
re-apply runs unattended at every start.

A title selects a removal in ONE place: at the Forget itself, a person's
click, for a conversation that still has its agent-log row. The row ties the
session id to the title and the days it ran, and a line another row could
equally have written is flagged and left. A conversation with no row left
(the log is capped) has only its transcript's first turn for a title
(mc/conversation_forget_titles.py); lines that match it are CANDIDATES,
listed for a person (`log_candidates`, `log_match: unmatched`), and each is
removed only by `confirm_candidate()`.

What stays where it is, and is REPORTED instead of moved:

  * a note whose provenance names this conversation AND another session;
  * a log line that another conversation with the same title and date could
    equally have written (a log line carries no session id, so attribution
    is title + date; when that is not unique the line is left alone).
"""

import hashlib
import json
import re
import os
import secrets
import sqlite3
from pathlib import Path

from mc import conversation_forget_artifacts as _artifacts
from mc import conversation_forget_exact as _exact
from mc import conversation_forget_rivals as _rivals
from mc import conversation_forget_signals as _signals
from mc import conversation_forget_titles as _titles
from mc import learning_outcomes_store as _outcomes_store
from mc import off_record as _off_record
from mc.core import _atomic_write_text, _log, now_iso

MANIFEST = 'manifest.json'
_FRONT = re.compile(r'\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)', re.S)
_ORIGIN = re.compile(r'^\s*originSessionId:\s*["\']?([^\s"\']+)', re.M)
_GENERATED_BY = re.compile(r'^generated:[ \t]*\r?\n(?:[ \t]+\S.*\r?\n)*?[ \t]+by:[ \t]*(.+?)[ \t]*$', re.M)
_SESSION_PREFIXES = ('session:', 'scribe:', 'chat:', 'agent:', 'checkpoint:')
_SESSION_ID = re.compile(
    r'^(?:[0-9a-f]{12}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$', re.I)
_MAX_ID_ROUNDS = 8


class ForgetError(Exception):
    """A forget/undo that must not be reported as done."""


# ── where the archive lives ─────────────────────────────────────────────────

def archive_root(project_id) -> Path:
    from mc.secrets_store import clayrune_home
    safe = re.sub(r'[^A-Za-z0-9_.-]', '_', str(project_id or '')) or '_'
    return clayrune_home() / 'forgotten' / safe


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ── which ids are this conversation ─────────────────────────────────────────

def resolve_ids(conversation_id, rows, live_sessions=(), seed=()) -> list:
    """Every id of the conversation `conversation_id` belongs to: the ids of
    each agent-log row and live session that shares one with it, to a
    fixpoint (a session that rolled onto a new transcript names both).
    `seed` adds ids already known to be the conversation's (a manifest's)."""
    ids = [conversation_id] if conversation_id else []
    for i in seed or ():
        if i and i not in ids:
            ids.append(i)
    pool = [r for r in list(rows or []) + list(live_sessions or []) if isinstance(r, dict)]
    for _ in range(_MAX_ID_ROUNDS):
        grew = False
        for row in pool:
            row_ids = _off_record.ids_of(row)
            if any(i in ids for i in row_ids):
                for i in row_ids:
                    if i not in ids:
                        ids.append(i)
                        grew = True
        if not grew:
            break
    return ids


def _own_rows(ids, rows):
    wanted = set(ids)
    own, other = [], []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        (own if wanted.intersection(_off_record.ids_of(row)) else other).append(row)
    return own, other


# ── (b) cold search index ───────────────────────────────────────────────────

def _fts_conn(project):
    from mc import memory_fts
    path = memory_fts._db_path(project)
    if path is None or not Path(path).is_file():
        return None
    conn = memory_fts._connect(Path(path))
    memory_fts._ensure_schema(conn)
    return conn


def _owned_files(conn, table, column, ids) -> list:
    """Paths in `table`.`column` that belong to the conversation: a
    transcript named after one of `ids`, or a subagent transcript under it
    (`<id>/subagents/...`, whose own stem is `agent-<n>`)."""
    wanted = set(ids)
    out = []
    for (path,) in conn.execute(f'SELECT DISTINCT {column} FROM {table}'):
        if path and wanted.intersection(_off_record.transcript_owner_ids(path)):
            out.append(path)
    return out


def fts_purge(project, ids) -> int:
    """Delete the conversation's rows from the cold index, and the rows of
    its subagent transcripts (those carry `session_id = agent-<n>`, so they
    are found by the file they came from). Returns the count.
    Raises ForgetError when an existing index cannot be purged."""
    try:
        conn = _fts_conn(project)
        if conn is None:
            return 0
        try:
            removed = 0
            for sid in ids:
                cur = conn.execute('DELETE FROM session_fts WHERE session_id = ?', (sid,))
                removed += max(cur.rowcount or 0, 0)
            for path in _owned_files(conn, 'session_fts', 'source_file', ids):
                cur = conn.execute('DELETE FROM session_fts WHERE source_file = ?', (path,))
                removed += max(cur.rowcount or 0, 0)
            conn.commit()
            return removed
        finally:
            conn.close()
    except sqlite3.Error as e:
        raise ForgetError(f'search index could not be purged: {e}') from e


def fts_release(project, ids, data_dir=None) -> int:
    """After an unmark: forget that these files were "already indexed" so the
    next build indexes them again. A transcript purged while marked is
    recorded with zero rows at its current fingerprint and would otherwise
    never be re-read. Covers the conversation's subagent transcripts.
    Best-effort; returns the files released."""
    try:
        conn = _fts_conn(project)
        if conn is None:
            return 0
        try:
            released = 0
            for path in _owned_files(conn, 'indexed_files', 'path', ids):
                cur = conn.execute('DELETE FROM indexed_files WHERE path = ?', (path,))
                released += max(cur.rowcount or 0, 0)
            if data_dir is not None:
                log = Path(data_dir) / f"{project.get('id', '')}_agent_log.json"
                cur = conn.execute('DELETE FROM indexed_files WHERE path = ?', (str(log),))
                released += max(cur.rowcount or 0, 0)
            conn.commit()
            return released
        finally:
            conn.close()
    except Exception as e:
        _log(f'[forget] search index release failed: {e}')
        return 0


# ── (d) topic-note provenance ───────────────────────────────────────────────

def note_sessions(text) -> list:
    """The session ids a note's frontmatter names as its source."""
    m = _FRONT.match(text or '')
    if not m:
        return []
    front = m.group(1) + '\n'
    found = []
    for sid in _ORIGIN.findall(front):
        if sid not in found:
            found.append(sid)
    for value in _GENERATED_BY.findall(front):
        value = value.strip().strip('"\'')
        low = value.lower()
        for prefix in _SESSION_PREFIXES:
            if low.startswith(prefix):
                value = value[len(prefix):].strip()
                break
        else:
            if not _SESSION_ID.match(value):
                continue        # backlog:…, docs_artifact, human, hivemind:… name no session
        if value and value not in found:
            found.append(value)
    return found


def classify_notes(mem_dir: Path, ids, reserved=()) -> tuple:
    """-> (single, mixed): notes sourced only from this conversation, and
    notes that also name another session. Unreadable notes are skipped and
    logged: a note that cannot be read cannot be shown to be this chat's."""
    wanted = set(ids)
    single, mixed = [], []
    for path in sorted(mem_dir.glob('*.md')):
        if path.name in reserved or not path.is_file():
            continue
        try:
            sessions = note_sessions(path.read_text(encoding='utf-8'))
        except (OSError, UnicodeDecodeError) as e:
            _log(f'[forget] could not read note {path.name}: {e}')
            continue
        if not wanted.intersection(sessions):
            continue
        others = [s for s in sessions if s not in wanted]
        if others:
            mixed.append({'file': path.name, 'other_sessions': others})
        else:
            single.append(path)
    return single, mixed


# ── (c) session-log lines ───────────────────────────────────────────────────

def _day(value) -> str:
    return str(value or '')[:10]


def _shift(day: str, delta: int) -> str:
    from datetime import date, timedelta
    try:
        return (date.fromisoformat(day) + timedelta(days=delta)).isoformat()
    except ValueError:
        return day


def _windows(rows, entry_label, today=''):
    """{label: (first_day, last_day)} over `rows`, padded a day each side
    (a row's stamps are UTC; an entry's date need not be)."""
    out = {}
    for row in rows:
        label = entry_label(row.get('task', ''))
        days = [d for d in (_day(row.get('started_at')), _day(row.get('ts')), today) if d]
        if not label or not days:
            continue
        lo, hi = _shift(min(days), -1), _shift(max(days), 1)
        if label in out:
            lo, hi = min(lo, out[label][0]), max(hi, out[label][1])
        out[label] = (lo, hi)
    return out


def plan_log_removal(text, ids, own, other, *, group_key, entry_label, wm_prefix, live=False,
                     maybe=None, file='', rivals=None):
    """Decide which lines of one memory file a FORGET removes (a re-apply
    never comes here: see `conversation_forget_exact.plan_exact`).

    -> (kept_text, removed, flagged, candidates). `removed` is a list of
    `_exact.removed_item` in file order (`prev` is the line that stays above
    it, the anchor an undo uses when the file has changed since). `flagged`
    are lines that match this conversation's title and dates but equally
    match another conversation's row.

    A line is removed on its title only when one of the conversation's OWN
    rows (`own`) carries that title on those days, no other conversation of
    that title touches them, and that can be shown (`rivals`, a
    `conversation_forget_rivals.Rivals`: other live sessions, other
    transcripts, how far back the agent log reaches). With `rivals` None
    nothing can be shown, and no line is removed on its title.

    Every titled line that is not removed is returned in `candidates` with
    its reason and stays where it is: a rival was found (also in `flagged`),
    a rival could not be ruled out, or (`maybe`, {title: (first_day,
    last_day)}) the title has no row behind it and was read from the
    transcript.
    """
    today = _day(now_iso()) if live else ''
    mine = _windows(own, entry_label, today)
    theirs = _windows(other, entry_label)
    maybe = maybe or {}
    wm_heads = tuple(f'{wm_prefix}{sid} ' for sid in ids)
    kept, removed, flagged, candidates = [], [], [], []
    for raw in text.splitlines(keepends=True):
        line = raw.rstrip('\r\n')
        kind = ''
        if line.startswith(wm_heads):
            kind = _exact.WATERMARK
        else:
            key = group_key(line)
            if key and key[1] in mine and mine[key[1]][0] <= key[0] <= mine[key[1]][1]:
                rival = theirs.get(key[1])
                if (rival and rival[0] <= key[0] <= rival[1]) or (
                        rivals is not None and rivals.found(key[1], key[0])):
                    flagged.append(line)
                    candidates.append(_exact.candidate(file, raw, _rivals.RIVAL))
                elif rivals is None or not rivals.cleared(key[0]):
                    candidates.append(_exact.candidate(file, raw, _rivals.UNPROVEN))
                else:
                    kind = _exact.LINE
            elif key and key[1] in maybe and maybe[key[1]][0] <= key[0] <= maybe[key[1]][1]:
                candidates.append(_exact.candidate(file, raw, _rivals.NO_ROW))
        if kind:
            removed.append(_exact.removed_item(raw, kept[-1] if kept else '', kind))
        else:
            kept.append(raw)
    return ''.join(kept), removed, flagged, candidates


def _strip_pointers(text, filenames):
    """Drop the index lines of notes this pass just moved out (by id; the
    notes are gone from the dir). -> (kept_text, removed)."""
    kept, removed = [], []
    for raw in text.splitlines(keepends=True):
        target = _exact.pointer_target(raw, filenames)
        if target:
            removed.append(_exact.removed_item(raw, kept[-1] if kept else '',
                                               _exact.POINTER, target))
        else:
            kept.append(raw)
    return ''.join(kept), removed


def _reinsert(text, removed):
    """Put removed lines back after their anchors (file changed since).
    Lines that were removed from under the same anchor go back in their
    original order: each one follows the one put back before it."""
    lines = text.splitlines(keepends=True)
    placed = {}                 # anchor -> the last line put back under it
    for item in removed:
        raw, prev = item['line'], item.get('prev') or ''
        if raw in lines:
            placed[prev] = raw
            continue
        after = placed.get(prev, prev)
        try:
            at = lines.index(after) + 1 if after else 0
        except ValueError:
            at = len(lines)
            if lines and not lines[-1].endswith(('\n', '\r')):
                lines[-1] += '\n'
        lines.insert(at, raw)
        placed[prev] = raw
    return ''.join(lines)


def _read_bytes(path: Path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write_bytes(path: Path, data: bytes) -> None:
    # Exact bytes, atomically. fsync before the replace: a replace of an
    # unsynced file is how a crash once left MEMORY.md full of NULs.
    tmp = path.with_name(path.name + '.forget-tmp')
    with open(tmp, 'wb') as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# ── forget ──────────────────────────────────────────────────────────────────

def _save(dest: Path, manifest) -> None:
    _atomic_write_text(dest / MANIFEST, json.dumps(manifest, indent=2, ensure_ascii=False))


def _file_entry(manifest, name):
    for item in manifest['files']:
        if item.get('file') == name:
            return item
    return None


def _record_removal(dest: Path, manifest, path: Path, data: bytes, new_text, removed,
                    pointers, *, merge=False) -> None:
    """Keep the file as it was, record what leaves it (with fingerprints),
    then write it. `merge`: the file may not be the one an earlier pass saw,
    so undo merges the lines back instead of restoring it byte-for-byte."""
    kept = dest / 'files' / path.name
    if not kept.exists():
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
    new_data = new_text.encode('utf-8')
    entry = _file_entry(manifest, path.name)
    if entry is None:
        entry = {'file': path.name, 'before_sha256': _sha(data),
                 'after_sha256': '' if merge else _sha(new_data),
                 'removed': [], 'log_lines': 0, 'pointers': 0}
        manifest['files'].append(entry)
    else:
        entry['after_sha256'] = ''      # changed twice: undo merges
    # The entry counts each line once (it is what the result shows and what
    # undo puts back). A re-application that drops the same lines again adds
    # nothing here.
    new_lines = [r for r in removed if r not in entry['removed']]
    new_pointers = [r for r in pointers if r not in entry['removed']]
    entry['removed'].extend(new_lines + new_pointers)
    entry['log_lines'] += len(new_lines)
    entry['pointers'] += len(new_pointers)
    _save(dest, manifest)
    _write_bytes(path, new_data)


def _purge_memory(project, ids, own, other, dest: Path, manifest, *, live=False,
                  again='', maybe=None, live_sessions=None) -> dict:
    """Steps (c) and (d): move the conversation's notes and remove its log
    lines, recording everything in `manifest`. Under the memory write lock.

    Notes are always found by id (their provenance names the conversation
    and nothing else), and watermarks by the id in them.

    The FORGET (`again` empty) also removes the lines its own rows title
    when no other conversation could have written them (`plan_log_removal`;
    `live_sessions` and the project's transcripts are where the rivals
    without a row are looked for), lists every other titled line as a
    candidate, and drops the index pointers of the notes it moved.

    A RE-APPLICATION (`again` names it) matches no title: it removes what
    the record's fingerprints name (`_exact.plan_exact`). The files may no
    longer be the ones the first pass saw, so nothing already archived is
    overwritten, and each touched file's entry is set to merge on undo.
    -> {'notes': n, 'log_lines': n, 'pointers': n}
    """
    from mc import memory as _mem
    project_id = project.get('id', '')
    mem_path = _mem._get_memory_path(project)
    mem_dir = mem_path.parent
    log_path = _mem._get_session_log_path(project)
    arc_path = _mem._get_archive_path(project)
    reserved = {mem_path.name, log_path.name, arc_path.name}
    done = {'notes': 0, 'log_lines': 0, 'pointers': 0}
    with _mem._get_mem_write_lock(project_id):
        single, mixed = (classify_notes(mem_dir, ids, reserved) if mem_dir.is_dir() else ([], []))
        for item in mixed:
            if item not in manifest['mixed_notes']:
                manifest['mixed_notes'].append(item)
        moved_now = []
        for path in single:
            data = path.read_bytes()
            sub = 'notes'
            kept = dest / sub / path.name
            if kept.exists() and kept.read_bytes() != data:
                # A different note under a name already archived (a restore
                # brought back another version): keep both.
                sub = f'notes-{again or "again"}'
                kept = dest / sub / path.name
            if not kept.exists():
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_bytes(data)
            if kept.read_bytes() != data:
                raise ForgetError(f'archive copy of {path.name} did not verify; note left in place')
            entry = {'file': path.name, 'sha256': _sha(data), 'bytes': len(data)}
            if sub != 'notes':
                entry['dir'] = sub
            if entry not in manifest['notes']:
                manifest['notes'].append(entry)
            _save(dest, manifest)
            path.unlink()
            moved_now.append(path.name)
            done['notes'] += 1

        known = _exact.fingerprints(manifest) if again else {}
        wm_heads = tuple(f'{_mem._MEM_WM_PREFIX}{sid} ' for sid in ids)
        rivals = None
        if not again and own:
            today = _day(now_iso())
            rivals = _rivals.discover(
                project, ids, list(other), live_sessions,
                _windows(own, _mem._entry_label, today if live else ''),
                _mem._entry_label, today)
            if rivals.blind:
                manifest['rivals_unlisted'] = rivals.blind
        for path in (log_path, arc_path, mem_path):
            data = _read_bytes(path)
            if data is None:
                continue
            text = data.decode('utf-8')
            # An index pointer goes with its note, and only from the index.
            linked = moved_now if path == mem_path else ()
            if again:
                new_text, removed, pointers = _exact.plan_exact(
                    text, wm_heads=wm_heads, known=known, moved_now=linked,
                    note_exists=lambda name: (mem_dir / name).exists())
            else:
                new_text, removed, flagged, candidates = plan_log_removal(
                    text, ids, own, other, group_key=_mem._entry_group_key,
                    entry_label=_mem._entry_label, wm_prefix=_mem._MEM_WM_PREFIX, live=live,
                    maybe=maybe, file=path.name, rivals=rivals)
                new_text, pointers = _strip_pointers(new_text, linked)
                for ln in flagged:
                    item = {'file': path.name, 'line': ln[:300]}
                    if item not in manifest['flagged_log_lines']:
                        manifest['flagged_log_lines'].append(item)
                for item in candidates:
                    if item not in manifest['candidates']:
                        manifest['candidates'].append(item)
            if not removed and not pointers:
                continue
            _record_removal(dest, manifest, path, data, new_text, removed, pointers,
                            merge=bool(again))
            done['log_lines'] += len(removed)
            done['pointers'] += len(pointers)
    return done


def _purge_signals(project, ids, dest: Path, manifest) -> int:
    """Step (f). Never raises: with the signals left in place the Distiller
    still skips them (it reads no off-the-record signal), and the result
    says they were not moved."""
    try:
        done = _signals.purge(project.get('id', ''), ids, dest)
    except Exception as e:
        _log(f'[forget] Distiller signals could not be moved: {e}')
        manifest['signals_error'] = str(e)[:300]
        return 0
    manifest.pop('signals_error', None)
    had = manifest.setdefault('signals', {'signals': 0, 'archived': 0})
    for key, n in done.items():
        had[key] = had.get(key, 0) + n
    return sum(done.values())


def _purge_outcomes(project, ids, dest: Path, manifest) -> None:
    """Step (g): the learning outcome record. Never raises; a failure is
    reported in the result and the next re-apply tries again."""
    try:
        moved = _outcomes_store.forget(project.get('id', ''), ids, dest)
    except Exception as e:
        _log(f'[forget] outcome records could not be moved: {e}')
        manifest['outcomes_error'] = str(e)[:300]
        return
    manifest.pop('outcomes_error', None)
    manifest['outcome_lines'] = manifest.get('outcome_lines', 0) + moved


def _purge_artifacts(project, ids, dest: Path, manifest, *, prefix='') -> int:
    """Step (e). Never raises: an artifact that will not move is logged and
    left, and the rest of the forget stands.

    The move runs under the Distiller's stats lock for the project. The
    Distiller checks the registry and writes an artifact under that lock, so
    a run that was mid-render when the conversation was marked either wrote
    its artifact before this (and it is moved here) or sees the mark."""
    try:
        from mc import distiller as _distiller
        before = list(manifest.get('artifacts') or [])

        def save(records):
            manifest['artifacts'] = before + records
            _save(dest, manifest)
        with _distiller._get_skill_stats_lock(project.get('id', '')):
            records = _artifacts.move_proposed(ids, dest, save, prefix=prefix)
        manifest['artifacts'] = before + records
        for path in _artifacts.find_promoted(ids, project):
            if path not in manifest['promoted_review']:
                manifest['promoted_review'].append(path)
        return len(records)
    except Exception as e:
        _log(f'[forget] Distiller artifacts could not be moved: {e}')
        return 0


def forget(project, conversation_id, *, rows, live_sessions=None, update_agent_log=None) -> dict:
    """Take one conversation out of memory. Returns what was done.

    `live_sessions` are the project's running sessions ([] when none run).
    None means the caller did not list them: a running chat with the same
    title cannot then be ruled out, and no line is removed on its title.

    `update_agent_log(project_id, mutate)` is how the conversation's rows get
    the off-the-record marker (the second owner of "this chat is forgotten",
    for when the registry file is lost).

    Raises ForgetError before anything is changed when the marks cannot be
    written: an unmarked conversation would simply be ingested again.
    """
    project_id = project.get('id', '')
    ids = resolve_ids(conversation_id, rows, live_sessions)
    if not ids:
        raise ForgetError('no conversation id given')
    # The rows are one source of the conversation's ids and titles; its
    # transcripts, watermarks and signals are the others (rows age out).
    learned = {}
    ids, titled = _without_rows(project, ids, learned)
    ids = resolve_ids(conversation_id, rows, live_sessions, seed=ids)
    own, other = _own_rows(ids, rows)
    own_live = [s for s in live_sessions or []
                if isinstance(s, dict) and set(ids).intersection(_off_record.ids_of(s))]
    before = _off_record.snapshot()
    if before is None:
        raise ForgetError('the off-the-record registry is unreadable; nothing was changed')
    _off_record.mark(ids)
    after = _off_record.snapshot()
    if after is None or any(i not in after for i in ids):
        raise ForgetError('the conversation could not be marked; nothing else was changed')
    newly_marked = [i for i in ids if i not in before]
    was_off_record = (any(i in before for i in ids)
                      or any(_off_record.has_own_marker(r) for r in own + own_live))

    forget_id = now_iso()[:19].replace(':', '').replace('-', '') + '-' + secrets.token_hex(3)
    dest = archive_root(project_id) / forget_id
    (dest / 'notes').mkdir(parents=True, exist_ok=True)
    (dest / 'files').mkdir(parents=True, exist_ok=True)
    manifest = {
        'forget_id': forget_id, 'project_id': project_id,
        'conversation_id': conversation_id, 'ids': ids,
        'newly_marked': newly_marked, 'was_off_record': was_off_record,
        'rows_stamped': [], 'forgotten_at': now_iso(),
        'label': next((str(r.get('task') or '')[:120] for r in own if r.get('task')),
                      next(iter(titled), '')),
        # Whose titles it had: its rows' (they select its lines), only its
        # transcript's first turn (candidates for a person), or none.
        'titled_by': 'rows' if own else ('transcript' if titled else 'none'),
        'notes': [], 'mixed_notes': [], 'files': [], 'flagged_log_lines': [],
        # Lines only a title links to it: left in place until a person
        # confirms one (`confirm_candidate`).
        'candidates': [],
        'artifacts': [], 'promoted_review': [], 'signals': {'signals': 0, 'archived': 0},
        'fts_rows_removed': 0, 'undone_at': '',
    }
    _save(dest, manifest)

    # The rows and the live session say it themselves from here on.
    for s in own_live:
        if not s.get('incognito'):
            s[_off_record.ROW_MARKER] = True
    if update_agent_log is not None:
        manifest['rows_stamped'] = _off_record.set_row_marker(
            update_agent_log, project_id, ids, True)
        _save(dest, manifest)

    manifest['fts_rows_removed'] = fts_purge(project, ids)
    _purge_memory(project, ids, own, other, dest, manifest, live=bool(own_live),
                  maybe=titled, live_sessions=live_sessions)
    _purge_signals(project, ids, dest, manifest)
    _purge_outcomes(project, ids, dest, manifest)
    if not own:
        manifest['signals_unchecked'] = _signals_unchecked(project, ids, learned)
    _purge_artifacts(project, ids, dest, manifest)
    _save(dest, manifest)
    return summary(manifest)


def _without_rows(project, ids, learned=None) -> tuple:
    """-> (ids, {title: (first_day, last_day)}) from everything but the agent
    log. `learned` (a dict) receives what `_titles.expand` says about the
    ids it added. Never raises: a forget with rows does not depend on it."""
    try:
        from mc import memory as _mem
        texts = []
        for path in (_mem._get_session_log_path(project), _mem._get_archive_path(project),
                     _mem._get_memory_path(project)):
            data = _read_bytes(path)
            if data is not None:
                texts.append(data.decode('utf-8', errors='replace'))
        project_id = project.get('id', '')
        return _titles.expand(
            project, ids, entry_label=_mem._entry_label,
            find_transcript=_mem._find_transcript_file, memory_texts=texts,
            wm_parse=_mem._wm_parse, wm_prefix=_mem._MEM_WM_PREFIX,
            signal_ids=lambda known: _signals.linked_ids(project_id, known),
            learned=learned)
    except Exception as e:
        _log(f'[forget] ids and titles could not be read without the agent log: {e}')
        return list(ids), {}


def _signals_unchecked(project, ids, learned=None) -> int:
    """Stored signals that could not be checked against a conversation with
    no row: it is known by its transcript ids only, and these carry a
    Clayrune session id that nothing links to any transcript. 0 when one of
    `ids` is a session id (signals are then matched by it).

    An id is a session id when it is neither a transcript on disk nor an id
    read from a handoff header (`learned['continued']`: the transcript or
    the other engine's session this chat continues, which may have no file
    here and is still no Clayrune session id). Never raises."""
    try:
        from mc import memory as _mem
        project_path = project.get('project_path') or ''
        continued = set((learned or {}).get('continued') or ())
        if not project_path or not all(
                i in continued or _mem._find_transcript_file(project_path, i) for i in ids):
            return 0
        return _signals.unlinked_count(project.get('id', ''))
    except Exception as e:
        _log(f'[forget] unlinked Distiller signals could not be counted: {e}')
        return 0


def _log_match(manifest) -> str:
    """'rows' | 'unmatched'. 'unmatched': the conversation had no agent-log
    row, so no session-log line could be shown to be its own. Lines that
    carry its transcript's title are in `log_candidates` for a person."""
    return 'rows' if (manifest.get('titled_by') or 'rows') == 'rows' else 'unmatched'


def summary(manifest) -> dict:
    """The user-facing result of a forget (also what the list shows)."""
    files = manifest.get('files') or []
    return {
        'forget_id': manifest.get('forget_id', ''),
        'conversation_id': manifest.get('conversation_id', ''),
        'label': manifest.get('label', ''),
        'forgotten_at': manifest.get('forgotten_at', ''),
        'undone_at': manifest.get('undone_at', ''),
        'ids_marked': len(manifest.get('ids') or []),
        'fts_rows_removed': manifest.get('fts_rows_removed', 0),
        'log_lines_removed': sum(f.get('log_lines', 0) for f in files),
        'pointers_removed': sum(f.get('pointers', 0) for f in files),
        'notes_moved': [n['file'] for n in manifest.get('notes') or []],
        'mixed_notes': manifest.get('mixed_notes') or [],
        'flagged_log_lines': manifest.get('flagged_log_lines') or [],
        'artifacts_moved': [a.get('path', '') for a in manifest.get('artifacts') or []],
        'signals_removed': sum((manifest.get('signals') or {}).values()),
        'signals_error': manifest.get('signals_error', ''),
        'outcome_lines_removed': manifest.get('outcome_lines', 0),
        'outcomes_error': manifest.get('outcomes_error', ''),
        'signals_unchecked': manifest.get('signals_unchecked', 0),
        'log_match': _log_match(manifest),
        # Unmatched, needs a person: lines a title links to it. Still in memory.
        # `why`: no_row (only its transcript titles the line), rival (another
        # conversation has that title on those days), unproven (one could
        # not be ruled out).
        'log_candidates': [{'file': c.get('file', ''), 'line': str(c.get('line', ''))[:300],
                            'sha256': c.get('sha256', ''),
                            'why': c.get('why') or _rivals.NO_ROW}
                           for c in manifest.get('candidates') or []],
        'rivals_unlisted': manifest.get('rivals_unlisted') or [],
        # Promoted skills that name this conversation. Left exactly as they
        # are: a person installed them. Review manually.
        'promoted_review': manifest.get('promoted_review') or [],
    }


# ── re-apply (the manifest as a tombstone) ──────────────────────────────────

def reapply(project, forget_id, *, rows, update_agent_log=None) -> dict:
    """Run a forget's purge again. A restored backup or a rolled-back restore
    point can put back what the forget removed: unmarked rows, the session
    log lines, the notes, the artifacts, the index rows. Idempotent: with
    nothing brought back it changes nothing. A forget that was undone is
    skipped. Raises ForgetError when the conversation cannot be marked.

    By exact identity only: ids, and the fingerprints the record holds. A
    record written before fingerprints (removed lines with no hash, recorded
    title windows) is re-applied by id only; what that skips is logged once
    and returned as `legacy`."""
    project_id = project.get('id', '')
    dest, manifest = _load_manifest(project_id, forget_id)
    if manifest.get('undone_at'):
        return {'forget_id': forget_id, 'skipped': 'undone'}
    for key in ('notes', 'mixed_notes', 'files', 'flagged_log_lines', 'artifacts',
                'promoted_review', 'rows_stamped', 'candidates'):
        manifest.setdefault(key, [])
    # The tombstone's own ids first; rows that still name one add theirs.
    ids = resolve_ids('', rows, seed=manifest.get('ids') or [])
    if not ids:
        return {'forget_id': forget_id, 'skipped': 'no ids'}
    _off_record.mark(ids)
    after = _off_record.snapshot()
    if after is None or any(i not in after for i in ids):
        raise ForgetError(f'forget {forget_id} could not be re-marked')
    manifest['ids'] = ids
    stamped = []
    if update_agent_log is not None:
        stamped = _off_record.set_row_marker(update_agent_log, project_id, ids, True)
        manifest['rows_stamped'].extend(s for s in stamped if s not in manifest['rows_stamped'])
    stamp = now_iso()[:19].replace(':', '').replace('-', '')
    own, other = _own_rows(ids, rows)
    fts_rows = fts_purge(project, ids)
    done = _purge_memory(project, ids, own, other, dest, manifest, again=stamp)
    signals = _purge_signals(project, ids, dest, manifest)
    _purge_outcomes(project, ids, dest, manifest)
    artifacts = _purge_artifacts(project, ids, dest, manifest, prefix=f'r{stamp}-')
    result = {'forget_id': forget_id, 'rows_stamped': len(stamped),
              'fts_rows_removed': fts_rows, 'artifacts_moved': artifacts,
              'signals_removed': signals, **done}
    if stamped or fts_rows or artifacts or signals or any(done.values()):
        manifest.setdefault('reapplied', []).append({'at': now_iso(), **{
            k: v for k, v in result.items() if k != 'forget_id'}})
        _save(dest, manifest)
    legacy = {'lines': _exact.legacy_lines(manifest),
              'titles': len(manifest.get('windows') or {})}
    if any(legacy.values()) and not manifest.get('legacy_logged_at'):
        _log(f"[forget] {project_id}/{forget_id} was written before fingerprints: re-applied "
             f"by id only. Not replayed: {legacy['lines']} recorded line(s), "
             f"{legacy['titles']} title window(s)")
        manifest['legacy_logged_at'] = now_iso()
        _save(dest, manifest)
        result['legacy'] = legacy
    return result


def confirm_candidate(project, forget_id, file, sha256) -> dict:
    """A person confirmed that one candidate line is this conversation's:
    remove it (every line with that exact fingerprint), record it so an undo
    puts it back and a re-apply keeps it out. -> `summary`.

    The line is looked for in all three memory files, as the re-apply does:
    one listed in the session log may have been moved to the archive since.

    Only a line the forget listed can be confirmed. Raises ForgetError when
    it is not a candidate or is no longer in any of the files."""
    from mc import memory as _mem
    project_id = project.get('id', '')
    dest, manifest = _load_manifest(project_id, forget_id)
    if manifest.get('undone_at'):
        raise ForgetError('this forget was undone')
    listed = [c for c in manifest.get('candidates') or []
              if c.get('file') == file and c.get('sha256') == sha256]
    if not listed:
        raise ForgetError('that line is not a candidate of this forget')
    paths = (_mem._get_session_log_path(project), _mem._get_archive_path(project),
             _mem._get_memory_path(project))
    if not any(p.name == file for p in paths):
        raise ForgetError('that line is not in a memory file')
    manifest.setdefault('files', [])
    with _mem._get_mem_write_lock(project_id):
        manifest['candidates'] = [c for c in manifest['candidates'] if c not in listed]
        found = False
        for path in paths:
            data = _read_bytes(path)
            if data is None:
                continue
            new_text, removed = _exact.take_matching(data.decode('utf-8'), sha256)
            if removed:
                found = True
                _record_removal(dest, manifest, path, data, new_text, removed, [])
        if not found:
            _save(dest, manifest)
            raise ForgetError('that line is no longer in the memory files; nothing was removed')
    return summary(manifest)


def active_manifests(project_id) -> list:
    """Forget ids of this project that have not been undone (its tombstones)."""
    root = archive_root(project_id)
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        try:
            manifest = json.loads((d / MANIFEST).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and not manifest.get('undone_at'):
            out.append(manifest.get('forget_id') or d.name)
    return out


def tombstone_ids(project_id) -> list:
    """Every id named by a forget of this project that has not been undone."""
    root = archive_root(project_id)
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        try:
            manifest = json.loads((d / MANIFEST).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and not manifest.get('undone_at'):
            for i in manifest.get('ids') or []:
                if isinstance(i, str) and i and i not in out:
                    out.append(i)
    return out


# ── undo ────────────────────────────────────────────────────────────────────

def _load_manifest(project_id, forget_id) -> tuple:
    if not re.fullmatch(r'[0-9A-Za-z-]{6,40}', str(forget_id or '')):
        raise ForgetError('unknown forget id')
    dest = archive_root(project_id) / forget_id
    try:
        manifest = json.loads((dest / MANIFEST).read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise ForgetError(f'forget record {forget_id} is unreadable: {e}') from e
    if not isinstance(manifest, dict):
        raise ForgetError(f'forget record {forget_id} is malformed')
    return dest, manifest


def undo(project, forget_id, *, data_dir=None, rows=(), live_sessions=(),
         update_agent_log=None) -> dict:
    """Restore what a forget moved and put the conversation back on the
    record: the WHOLE conversation, including ids and rows it gained while
    it was forgotten (a resume makes a new session id, and that id is marked
    as it appears). A conversation that was already off the record before
    the forget (an incognito chat) goes back to exactly that: only what this
    forget added is removed."""
    from mc import memory as _mem
    project_id = project.get('id', '')
    dest, manifest = _load_manifest(project_id, forget_id)
    if manifest.get('undone_at'):
        raise ForgetError('this forget was already undone')

    ids = list(manifest.get('ids') or [])
    newly = list(manifest.get('newly_marked') or [])
    was_off = manifest.get('was_off_record')
    if was_off is None:                     # a record from before the field existed
        was_off = set(newly) != set(ids)
    if was_off:
        to_unmark, row_ids = newly, list(manifest.get('rows_stamped') or [])
    else:
        to_unmark = resolve_ids('', rows, live_sessions, seed=ids)
        row_ids = to_unmark

    # Unmark first: if the registry cannot be written, nothing is restored
    # into a memory dir that readers would then be free to ingest half of.
    _off_record.unmark(to_unmark)
    try:
        if update_agent_log is not None and row_ids:
            _off_record.set_row_marker(update_agent_log, project_id, row_ids, False)
    except Exception as e:
        _off_record.mark(to_unmark)         # still forgotten, and it says so
        raise ForgetError(
            f'the conversation log could not be updated; nothing was restored: {e}') from e
    wanted = set(row_ids)
    for s in live_sessions or []:
        if isinstance(s, dict) and wanted.intersection(_off_record.ids_of(s)):
            s.pop(_off_record.ROW_MARKER, None)

    mem_path = _mem._get_memory_path(project)
    mem_dir = mem_path.parent
    by_name = {mem_path.name: mem_path,
               _mem._get_session_log_path(project).name: _mem._get_session_log_path(project),
               _mem._get_archive_path(project).name: _mem._get_archive_path(project)}
    restored, conflicts, merged = [], [], []
    with _mem._get_mem_write_lock(project_id):
        mem_dir.mkdir(parents=True, exist_ok=True)
        # Newest archived version first: after a re-application the same name
        # can be archived twice, and the later one is what was live last.
        for note in reversed(manifest.get('notes') or []):
            src = dest / note.get('dir', 'notes') / note['file']
            target = mem_dir / note['file']
            if target.exists():
                conflicts.append(note['file'])   # a newer note took the name; ours stays archived
                continue
            data = src.read_bytes()
            target.write_bytes(data)
            if target.read_bytes() != data:
                raise ForgetError(f"restore of {note['file']} did not verify")
            restored.append(note['file'])
        for item in manifest.get('files') or []:
            path = by_name.get(item['file'])
            if path is None:
                continue
            current = _read_bytes(path)
            after = item.get('after_sha256')
            if current is None or (after and _sha(current) == after):
                # untouched since: byte-for-byte
                _write_bytes(path, (dest / 'files' / item['file']).read_bytes())
            else:
                _write_bytes(path, _reinsert(current.decode('utf-8'),
                                             item.get('removed') or []).encode('utf-8'))
                merged.append(item['file'])
    artifacts_restored, artifact_conflicts = [], []
    try:
        artifacts_restored, artifact_conflicts = _artifacts.restore_proposed(
            manifest.get('artifacts') or [], dest)
    except Exception as e:
        _log(f'[forget] undo {forget_id}: artifacts not restored: {e}')
        artifact_conflicts = [a.get('path', '') for a in manifest.get('artifacts') or []]
    signals_restored = 0
    try:
        signals_restored = _signals.restore(project_id, dest)
    except Exception as e:
        _log(f'[forget] undo {forget_id}: Distiller signals not restored: {e}')
    outcomes_restored = 0
    try:
        outcomes_restored = _outcomes_store.unforget(project_id, dest)
    except Exception as e:
        _log(f'[forget] undo {forget_id}: outcome records not restored: {e}')
    released = fts_release(project, ids if was_off else to_unmark, data_dir)
    manifest['undone_at'] = now_iso()
    _save(dest, manifest)
    return {'forget_id': forget_id, 'notes_restored': sorted(restored),
            'note_conflicts': conflicts,
            'files_restored': [f['file'] for f in manifest.get('files') or []],
            'files_merged': merged, 'ids_unmarked': to_unmark,
            'artifacts_restored': artifacts_restored,
            'artifact_conflicts': artifact_conflicts,
            'signals_restored': signals_restored,
            'outcome_lines_restored': outcomes_restored,
            'still_off_record': bool(was_off),
            'index_files_released': released}


def list_forgets(project_id, conversation_ids=None) -> list:
    """Forget records for a project, newest first. `conversation_ids`
    narrows to records that name one of those ids."""
    root = archive_root(project_id)
    wanted = set(conversation_ids or ())
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir(), reverse=True):
        try:
            manifest = json.loads((d / MANIFEST).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(manifest, dict):
            continue
        if wanted and not wanted.intersection(manifest.get('ids') or []):
            continue
        out.append(summary(manifest))
    return out


def active_forget(project_id, conversation_ids):
    """The newest forget of this conversation that has not been undone."""
    for item in list_forgets(project_id, conversation_ids):
        if not item.get('undone_at'):
            return item
    return None
