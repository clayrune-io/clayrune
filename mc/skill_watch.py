"""Watch the skills that arrive with a repository or sit in the home folder (MC-1294).

The import scan only sees skills brought in through Clayrune. A skill committed
to a repository, or copied into a skills folder by another tool, was never looked
at. This module looks at those folders when a chat starts, and acts on ONE
finding only: code that is decoded and then run
(`skill_import_guard._scan_decode_exec` at critical). The other import rules flag
about a third of ordinary installed skills, so they are not used here.

A flagged skill gets a line in the chat and is left out of the skill list
Clayrune gives to engines. Nothing is stopped, moved or deleted: an engine that
finds skills by itself can still load it.

Rules that hold this together:
- Never delays or fails a chat start: the work runs on its own thread, and
  `chat_start` and `is_flagged` never raise.
- A skill that could not be checked in full is never reported as clean. A flagged
  skill stays flagged until its files change AND a complete check finds nothing.
- Links inside a skill are never followed, so a check cannot leave the skill
  folder or loop. A skill folder that is itself a link is checked where it points,
  because that is what an engine would load.
- Folder and file names are untrusted text (`_safe`), and the notice starts with
  '[' so replies, memory and prompts treat it as Clayrune's status line, not as
  something the model said or was told.

Saved state: `<clayrune home>/skill_watch.json`, outside the repo and
data/projects/.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from mc import media_sniff as _media
from mc import skill_import_guard as _guard
from mc.atomic_json import write_json_atomic
from mc.core import _log
from mc.reply_line_kind import SKILL_NOTICE_PREFIX
from mc.secrets_store import clayrune_home
from mc.state import agent_sessions

ROOT_SUBDIRS = ('.claude/skills', '.agents/skills', '.gemini/skills', '.qwen/skills')

MAX_SKILLS_PER_ROOT = 500
MAX_ENTRIES = 10_000            # files and folders in one skill
MAX_FILE_BYTES = 10_000_000
MAX_MEDIA_BYTES = 50_000_000    # audio and pictures give only their readable text
MAX_TOTAL_BYTES = 200_000_000   # read from one skill
# Compressed data: there is nothing in it for a text rule to read. Only taken as
# such when the start of the file is also binary. The opening bytes must be ones
# no script can start with: `BZh=0;` and `PACK=0;` are valid JavaScript, so bzip2
# files are read like any other, and a git pack is told by its version number.
_OPAQUE_MAGIC = tuple(m for m in _guard._PACKED_MAGIC if m != b'BZh') + (b'PACK\x00\x00\x00',)
_SESSION_WAIT_SECONDS = 120.0
_STATE_FILE = 'skill_watch.json'
# A change to the detector rescans everything.
_RULES_ID = hashlib.sha1('\n'.join(
    r.pattern for pair in _guard._DECODE_EXEC_PAIRS for r in pair).encode()).hexdigest()[:12]

_enabled = False
_lock = threading.RLock()
_skills: dict[str, dict[str, Any]] | None = None
_warned: set[tuple[str, str, str]] = set()


def _home() -> Path:
    return Path(os.environ.get('USERPROFILE') or os.environ.get('HOME') or str(Path.home()))


def _key(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(path))


# ── Saved state ──────────────────────────────────────────────────────────────

def _state() -> dict[str, dict[str, Any]]:
    """The saved records. Once loaded this takes no lock: a chat start asks
    `is_flagged` while a check may be holding the lock for seconds."""
    global _skills
    loaded = _skills
    if loaded is not None:
        return loaded
    with _lock:
        if _skills is None:
            skills: dict[str, dict[str, Any]] = {}
            path = clayrune_home() / _STATE_FILE
            try:
                if path.exists():
                    saved = json.loads(path.read_text(encoding='utf-8'))
                    skills = {k: v for k, v in saved['skills'].items() if isinstance(v, dict)}
            except Exception as e:
                _log(f"[skill-watch] saved state unreadable, checking everything again: {e}")
            _skills = skills
        return _skills


def _save() -> None:
    try:
        path = clayrune_home() / _STATE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, {'skills': _state()}, indent=1)
    except Exception as e:
        _log(f"[skill-watch] state not saved: {e}")


def is_flagged(skill_md: str | os.PathLike | None) -> bool:
    """True when the skill holding this SKILL.md decodes and runs hidden code,
    as of the last check. Never raises."""
    try:
        if not skill_md:
            return False
        rec = _state().get(_key(os.path.dirname(skill_md)))
        return bool(rec and rec.get('finding'))
    except Exception as e:
        _log(f"[skill-watch] lookup failed: {e}")
        return False


# ── Walking one skill ────────────────────────────────────────────────────────

def _is_link(path: str) -> bool:
    """A symlink, or on Windows a junction."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        return True
    return os.name == 'nt' and getattr(st, 'st_reparse_tag', 0) == stat.IO_REPARSE_TAG_MOUNT_POINT


def _inside(path: str, root: str) -> bool:
    try:
        root = os.path.normcase(root)
        return os.path.commonpath([os.path.normcase(path), root]) == root
    except ValueError:      # another drive
        return False


def _walk(skill_dir: str) -> tuple[list[tuple[str, str, int, int]], list[str], bool]:
    """(files as (rel, path, size, mtime_ns), problems, transient). Links are
    not followed. `transient` means something could not be read this time, so
    the result must not be remembered as final."""
    real = os.path.realpath(skill_dir)
    files: list[tuple[str, str, int, int]] = []
    problems: list[str] = []
    transient = False
    stack, seen = [real], 0
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as e:
            _log(f"[skill-watch] cannot list {folder}: {e}")
            problems.append(f'a folder could not be read: {os.path.relpath(folder, real)}')
            transient = True
            continue
        for entry in entries:
            seen += 1
            if seen > MAX_ENTRIES:
                problems.append(f'it has more than {MAX_ENTRIES:,} files and folders')
                return files, problems, transient
            rel = os.path.relpath(entry.path, real).replace(os.sep, '/')
            try:
                if _is_link(entry.path):
                    # A link back into the skill is read under its real name.
                    if not _inside(os.path.realpath(entry.path), real):
                        problems.append(f'a link leads outside the skill folder: {rel}')
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError as e:
                _log(f"[skill-watch] cannot stat {entry.path}: {e}")
                problems.append(f'a file could not be read: {rel}')
                transient = True
                continue
            if stat.S_ISDIR(st.st_mode):
                stack.append(entry.path)
            elif stat.S_ISREG(st.st_mode):      # never open a pipe: it would hang
                files.append((rel, entry.path, st.st_size, st.st_mtime_ns))
    return files, problems, transient


def _signature(files: list[tuple[str, str, int, int]], problems: list[str]) -> str:
    h = hashlib.sha1(_RULES_ID.encode())
    for rel, _, size, mtime in sorted(files):
        h.update(f'\n{rel}\0{size}\0{mtime}'.encode('utf-8', 'surrogatepass'))
    for p in problems:
        h.update(f'\n!{p}'.encode('utf-8', 'surrogatepass'))
    return h.hexdigest()


def _check_files(files: list[tuple[str, str, int, int]]
                 ) -> tuple[dict[str, Any] | None, list[str], bool]:
    """(first decode-and-run finding, problems, transient)."""
    problems: list[str] = []
    transient = False
    total = 0
    # SKILL.md first, then small files: a finding ends the check early.
    for rel, path, size, _ in sorted(files, key=lambda f: (f[0] != 'SKILL.md', f[2], f[0])):
        try:
            with open(path, 'rb') as fh:
                head = fh.read(4096)
                if b'\x00' in head and head.startswith(_OPAQUE_MAGIC):
                    continue
                cap = MAX_MEDIA_BYTES if _media.is_binary_media(head) else MAX_FILE_BYTES
                if size > cap:
                    problems.append(f'a file is too large to check: {rel}')
                    continue
                if total + size > MAX_TOTAL_BYTES:
                    problems.append(f'it holds more than {MAX_TOTAL_BYTES // 1_000_000} MB')
                    break
                raw = head + fh.read(cap)
            total += len(raw)
            text = _guard.decode_for_scan(raw)
            for f in _guard._scan_decode_exec(rel, text, text.splitlines()):
                if f.severity == 'critical':
                    return {'file': f.file, 'line': f.line}, problems, transient
        except OSError as e:
            _log(f"[skill-watch] cannot read {path}: {e}")
            problems.append(f'a file could not be read: {rel}')
            transient = True
        except Exception as e:
            _log(f"[skill-watch] check failed on {path}: {e}")
            problems.append(f'the check failed on a file: {rel}')
            transient = True
    return None, problems, transient


def _check_skill(skill_dir: str) -> dict[str, Any] | None:
    """The record for one skill, reusing the saved one when no file changed."""
    key = _key(skill_dir)
    with _lock:
        old = _state().get(key)
        try:
            files, problems, transient = _walk(skill_dir)
            sig = _signature(files, problems)
            if old and old.get('sig') == sig and not old.get('retry'):
                return old
            finding, more, transient_read = _check_files(files)
            problems += more
            transient = transient or transient_read
        except Exception as e:
            _log(f"[skill-watch] check failed for {skill_dir}: {e}")
            sig, finding, problems, transient = '', None, ['the check failed'], True
        if not finding and problems and old and old.get('finding'):
            finding = old['finding']    # only a complete clean check clears a flag
        rec: dict[str, Any] = {'sig': sig, 'finding': finding, 'problems': problems[:5]}
        if transient:
            rec['retry'] = True
        for p in problems[:5]:
            _log(f"[skill-watch] not fully checked, {skill_dir}: {p}")
        if rec != old:
            _state()[key] = rec
            _save()
        return rec


# ── Looking at the folders ───────────────────────────────────────────────────

def _roots(project_path: str | None) -> list[tuple[str, str]]:
    """(label, folder) pairs, the project's first. Each folder once."""
    out: dict[str, tuple[str, str]] = {}
    for where, base in (('this project', project_path), ('your home folder', str(_home()))):
        if not base:
            continue
        for sub in ROOT_SUBDIRS:
            path = os.path.join(base, *sub.split('/'))
            out.setdefault(_key(path), (f'{where}, {sub}', path))
    return list(out.values())


def check(project_path: str | None) -> Iterator[dict[str, Any]]:
    """Check every skill folder for this project and the home folder. Yields one
    record per skill: name, where, dir, sig, finding, problems."""
    for label, root in _roots(project_path):
        try:
            if not os.path.isdir(root):
                names: list[str] = []
            else:
                names = sorted(n for n in os.listdir(root)
                               if os.path.isdir(os.path.join(root, n)))
        except OSError as e:
            _log(f"[skill-watch] cannot list {root}: {e}")
            continue
        _forget_removed(root, names)
        # Flagged ones first, so a warning is not held up by the rest.
        names.sort(key=lambda n: not is_flagged(os.path.join(root, n, 'SKILL.md')))
        if len(names) > MAX_SKILLS_PER_ROOT:
            _log(f"[skill-watch] {root}: only the first {MAX_SKILLS_PER_ROOT} of "
                 f"{len(names)} skills were checked")
            yield {'name': f'{len(names) - MAX_SKILLS_PER_ROOT} more skills', 'where': label,
                   'dir': root, 'sig': str(len(names)), 'finding': None,
                   'problems': [f'only {MAX_SKILLS_PER_ROOT} skills in one folder are checked']}
        for name in names[:MAX_SKILLS_PER_ROOT]:
            skill_dir = os.path.join(root, name)
            rec = _check_skill(skill_dir)
            if rec is not None:
                yield {**rec, 'name': name, 'where': label, 'dir': skill_dir}


def _forget_removed(root: str, names: list[str]) -> None:
    with _lock:
        present = {_key(os.path.join(root, n)) for n in names}
        gone = [k for k in _state() if os.path.dirname(k) == _key(root) and k not in present]
        for k in gone:
            del _state()[k]
        if gone:
            _save()


# ── Telling the chat ─────────────────────────────────────────────────────────

def _safe(text: object, limit: int) -> str:
    """A folder or file name made harmless for one chat line: no brackets (they
    would break the status line), no markdown, no links, no control or
    direction-changing characters, bounded."""
    out = ''.join(c if c.isalnum() or c in ' ._-/()' else '?' for c in str(text))
    out = ' '.join(out.split())
    return out if len(out) <= limit else out[:limit - 3] + '...'


def notice_line(rec: dict[str, Any]) -> str:
    """The chat line for a record, or '' when there is nothing to say."""
    who = f'"{_safe(rec["name"], 60)}" ({rec["where"]})'
    finding = rec.get('finding')
    if finding:
        return (f'{SKILL_NOTICE_PREFIX} {who} decodes hidden content and runs it as code, at '
                f'{_safe(finding["file"], 100)} line {int(finding["line"])}. Clayrune leaves it '
                'out of the skill list it gives to engines. This is a warning only: your engine '
                'may still load the skill by itself.]')
    problems = rec.get('problems') or []
    if problems:
        reason, _, path = str(problems[0]).partition(': ')
        detail = f'{reason} ({_safe(path, 100)})' if path else reason
        return (f'{SKILL_NOTICE_PREFIX} {who} could not be fully checked: {detail}. '
                'Clayrune cannot say it is safe.]')
    return ''


def _wait_for_session(session_id: str) -> dict[str, Any] | None:
    """A new chat is registered shortly after its prompt is built."""
    deadline = time.monotonic() + _SESSION_WAIT_SECONDS
    while True:
        session = agent_sessions.get(session_id)
        if session is not None and 'log_lines' in session:
            return session
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.2)


def _run(project_path: str | None, session_id: str) -> None:
    try:
        for rec in check(project_path):
            line = notice_line(rec)
            if not line:
                continue
            seen = (session_id, _key(rec['dir']), rec.get('sig') or '')
            with _lock:
                if seen in _warned:
                    continue
            session = _wait_for_session(session_id)
            if session is None:
                return
            with _lock:
                if seen in _warned:
                    continue
                _warned.add(seen)
            session['log_lines'].append(line)
    except Exception as e:
        _log(f"[skill-watch] check for chat {session_id[:8]} failed: {e}")


def chat_start(project: dict[str, Any], session_id: str) -> threading.Thread | None:
    """Look at the skills for a chat that is starting. Returns at once."""
    if not _enabled or not session_id:
        return None
    try:
        thread = threading.Thread(target=_run, args=(project.get('project_path'), session_id),
                                  daemon=True, name='skill-watch')
        thread.start()
        return thread
    except Exception as e:
        _log(f"[skill-watch] could not start: {e}")
        return None


def start(load_projects: Callable[[], list[dict[str, Any]]]) -> None:
    """Server boot: turn the watch on and check everything once in the
    background, so the first chat already knows what is flagged."""
    global _enabled
    _enabled = True

    def prewarm() -> None:
        try:
            paths = [None] + [p.get('project_path') for p in load_projects()]
            for path in paths:
                for _ in check(path):
                    pass
        except Exception as e:
            _log(f"[skill-watch] first check failed: {e}")

    threading.Thread(target=prewarm, daemon=True, name='skill-watch-boot').start()
