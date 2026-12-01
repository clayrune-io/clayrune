"""Forget this conversation: take one chat out of memory, reversibly.

`forget()` does four things for one conversation:

  a. marks every id it has in the off-the-record registry, so nothing
     ingests it again (mc/off_record.py);
  b. removes its rows from the cold search index;
  c. removes the session-log lines attributable to it (SESSION_LOG.md, the
     archive, and its live watermark);
  d. MOVES topic notes whose provenance names only this conversation into
     an archive outside the live memory dir, and drops their index pointers.

Nothing is deleted. Every byte that leaves the memory dir is kept under
~/.clayrune/forgotten/<project>/<forget_id>/ with a manifest, and `undo()`
puts it back. The transcript file is never read for writing or touched.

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

def resolve_ids(conversation_id, rows, live_sessions=()) -> list:
    """Every id of the conversation `conversation_id` belongs to: the ids of
    each agent-log row and live session that shares one with it, to a
    fixpoint (a session that rolled onto a new transcript names both)."""
    ids = [conversation_id] if conversation_id else []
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


def fts_purge(project, ids) -> int:
    """Delete the conversation's rows from the cold index. Returns the count.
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
    never be re-read. Best-effort; returns the files released."""
    try:
        conn = _fts_conn(project)
        if conn is None:
            return 0
        try:
            released = 0
            for sid in ids:
                cur = conn.execute(
                    "DELETE FROM indexed_files WHERE path LIKE ? ESCAPE '\\'",
                    ('%' + sid.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
                     + '.jsonl',))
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


def plan_log_removal(text, ids, own, other, *, group_key, entry_label, wm_prefix, live=False):
    """Decide which lines of one memory file belong to the conversation.

    -> (kept_text, removed, flagged). `removed` is [{'line', 'prev'}] in file
    order (`prev` is the line that stays above it, the anchor an undo uses
    when the file has changed since). `flagged` are lines that match this
    conversation's title and dates but equally match another conversation.
    """
    today = _day(now_iso()) if live else ''
    mine = _windows(own, entry_label, today)
    theirs = _windows(other, entry_label)
    wm_heads = tuple(f'{wm_prefix}{sid} ' for sid in ids)
    kept, removed, flagged = [], [], []
    for raw in text.splitlines(keepends=True):
        line = raw.rstrip('\r\n')
        drop = False
        if line.startswith(wm_heads):
            drop = True
        else:
            key = group_key(line)
            if key and key[1] in mine and mine[key[1]][0] <= key[0] <= mine[key[1]][1]:
                rival = theirs.get(key[1])
                if rival and rival[0] <= key[0] <= rival[1]:
                    flagged.append(line)
                else:
                    drop = True
        if drop:
            removed.append({'line': raw, 'prev': kept[-1] if kept else ''})
        else:
            kept.append(raw)
    return ''.join(kept), removed, flagged


def _strip_pointers(text, filenames):
    """Drop index lines that link to a moved note. -> (kept_text, removed)."""
    needles = tuple(f']({name})' for name in filenames)
    kept, removed = [], []
    for raw in text.splitlines(keepends=True):
        if needles and any(n in raw for n in needles):
            removed.append({'line': raw, 'prev': kept[-1] if kept else ''})
        else:
            kept.append(raw)
    return ''.join(kept), removed


def _reinsert(text, removed):
    """Put removed lines back after their anchors (file changed since)."""
    lines = text.splitlines(keepends=True)
    for item in removed:
        raw, prev = item['line'], item.get('prev') or ''
        if raw in lines:
            continue
        try:
            at = lines.index(prev) + 1 if prev else 0
        except ValueError:
            at = len(lines)
            if lines and not lines[-1].endswith(('\n', '\r')):
                lines[-1] += '\n'
        lines.insert(at, raw)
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

def forget(project, conversation_id, *, rows, live_sessions=()) -> dict:
    """Take one conversation out of memory. Returns what was done.

    Raises ForgetError before anything is changed when the marks cannot be
    written: an unmarked conversation would simply be ingested again.
    """
    from mc import memory as _mem
    project_id = project.get('id', '')
    ids = resolve_ids(conversation_id, rows, live_sessions)
    if not ids:
        raise ForgetError('no conversation id given')
    own, other = _own_rows(ids, rows)
    live = any(set(ids).intersection(_off_record.ids_of(s)) for s in live_sessions or [])

    before = _off_record.snapshot()
    if before is None:
        raise ForgetError('the off-the-record registry is unreadable; nothing was changed')
    _off_record.mark(ids)
    after = _off_record.snapshot()
    if after is None or any(i not in after for i in ids):
        raise ForgetError('the conversation could not be marked; nothing else was changed')
    newly_marked = [i for i in ids if i not in before]

    forget_id = now_iso()[:19].replace(':', '').replace('-', '') + '-' + secrets.token_hex(3)
    dest = archive_root(project_id) / forget_id
    (dest / 'notes').mkdir(parents=True, exist_ok=True)
    (dest / 'files').mkdir(parents=True, exist_ok=True)
    manifest = {
        'forget_id': forget_id, 'project_id': project_id,
        'conversation_id': conversation_id, 'ids': ids,
        'newly_marked': newly_marked, 'forgotten_at': now_iso(),
        'label': next((str(r.get('task') or '')[:120] for r in own if r.get('task')), ''),
        'notes': [], 'mixed_notes': [], 'files': [], 'flagged_log_lines': [],
        'fts_rows_removed': 0, 'undone_at': '',
    }

    def save():
        _atomic_write_text(dest / MANIFEST, json.dumps(manifest, indent=2, ensure_ascii=False))
    save()

    manifest['fts_rows_removed'] = fts_purge(project, ids)

    mem_path = _mem._get_memory_path(project)
    mem_dir = mem_path.parent
    log_path = _mem._get_session_log_path(project)
    arc_path = _mem._get_archive_path(project)
    reserved = {mem_path.name, log_path.name, arc_path.name}
    with _mem._get_mem_write_lock(project_id):
        single, mixed = (classify_notes(mem_dir, ids, reserved) if mem_dir.is_dir() else ([], []))
        manifest['mixed_notes'] = mixed
        for path in single:
            data = path.read_bytes()
            kept = dest / 'notes' / path.name
            kept.write_bytes(data)
            if kept.read_bytes() != data:
                raise ForgetError(f'archive copy of {path.name} did not verify; note left in place')
            manifest['notes'].append({'file': path.name, 'sha256': _sha(data), 'bytes': len(data)})
            save()
            path.unlink()
        moved = [n['file'] for n in manifest['notes']]

        for path in (log_path, arc_path, mem_path):
            data = _read_bytes(path)
            if data is None:
                continue
            text = data.decode('utf-8')
            new_text, removed, flagged = plan_log_removal(
                text, ids, own, other, group_key=_mem._entry_group_key,
                entry_label=_mem._entry_label, wm_prefix=_mem._MEM_WM_PREFIX, live=live)
            pointers = []
            if path == mem_path and moved:
                new_text, pointers = _strip_pointers(new_text, moved)
            manifest['flagged_log_lines'].extend(
                {'file': path.name, 'line': ln[:300]} for ln in flagged)
            if not removed and not pointers:
                continue
            (dest / 'files' / path.name).write_bytes(data)
            new_data = new_text.encode('utf-8')
            manifest['files'].append({
                'file': path.name, 'before_sha256': _sha(data),
                'after_sha256': _sha(new_data),
                'removed': removed + pointers,
                'log_lines': len(removed), 'pointers': len(pointers)})
            save()
            _write_bytes(path, new_data)
    save()
    return summary(manifest)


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
    }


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


def undo(project, forget_id, *, data_dir=None) -> dict:
    """Restore what a forget moved and unmark what it marked."""
    from mc import memory as _mem
    project_id = project.get('id', '')
    dest, manifest = _load_manifest(project_id, forget_id)
    if manifest.get('undone_at'):
        raise ForgetError('this forget was already undone')

    # Unmark first: if the registry cannot be written, nothing is restored
    # into a memory dir that readers would then be free to ingest half of.
    _off_record.unmark(manifest.get('newly_marked') or [])

    mem_path = _mem._get_memory_path(project)
    mem_dir = mem_path.parent
    by_name = {mem_path.name: mem_path,
               _mem._get_session_log_path(project).name: _mem._get_session_log_path(project),
               _mem._get_archive_path(project).name: _mem._get_archive_path(project)}
    restored, conflicts, merged = [], [], []
    with _mem._get_mem_write_lock(project_id):
        mem_dir.mkdir(parents=True, exist_ok=True)
        for note in manifest.get('notes') or []:
            src, target = dest / 'notes' / note['file'], mem_dir / note['file']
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
            original = (dest / 'files' / item['file']).read_bytes()
            current = _read_bytes(path)
            if current is None or _sha(current) == item.get('after_sha256'):
                _write_bytes(path, original)           # untouched since: byte-for-byte
            else:
                _write_bytes(path, _reinsert(current.decode('utf-8'),
                                             item.get('removed') or []).encode('utf-8'))
                merged.append(item['file'])
    released = fts_release(project, manifest.get('ids') or [], data_dir)
    manifest['undone_at'] = now_iso()
    _atomic_write_text(dest / MANIFEST, json.dumps(manifest, indent=2, ensure_ascii=False))
    return {'forget_id': forget_id, 'notes_restored': restored, 'note_conflicts': conflicts,
            'files_restored': [f['file'] for f in manifest.get('files') or []],
            'files_merged': merged, 'ids_unmarked': manifest.get('newly_marked') or [],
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
