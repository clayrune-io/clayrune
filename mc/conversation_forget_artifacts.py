"""Forget this conversation: the Distiller artifacts built from it.

The Distiller writes an artifact (EXPLORATION / SKILL / PREFERENCE / UPDATE)
into data/skills/_proposed/<scope>/<dir>/ with the sessions it was built
from in its frontmatter (`evidence_session_ids`, `source_session`). The
exploration read-floor puts the relevant ones back into later agents'
prompts under "RELEVANT PAST EXPLORATIONS", so a forgotten conversation kept
speaking through them.

Proposals set aside under data/skills/_archive/<date>/ (mc/distiller_archive.py)
count as proposed here: they can be restored, so a forgotten conversation must
leave them too.

Forget MOVES every proposed artifact whose evidence names the conversation
into the forget archive (the whole directory, byte-for-byte; Undo puts it
back). It moves an artifact even when other sessions are in its evidence
too: unlike a topic note, an artifact is machine-written from the evidence
and cannot be split (Dave's call, 2026-12-01).

A PROMOTED skill is never touched. A person chose to install it, it may
have been edited since, and it lives in the skills directories other tools
read. `find_promoted` only lists the ones that name the conversation, so the
Forget result can say "review manually".

Stdlib only apart from the skills root, which the Distiller owns.
"""

import hashlib
import re
from pathlib import Path

from mc.core import _log

_FRONT = re.compile(r'\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)', re.S)
_EVIDENCE_KEYS = re.compile(
    r'^[ \t]*(?:evidence_session_ids|source_session)[ \t]*:[ \t]*(.*)$', re.M)
_TOKEN = re.compile(r'[0-9A-Za-z][0-9A-Za-z_-]{5,}')
_BODY_SESSION = re.compile(r'\bSession[ \t]+([0-9A-Za-z][0-9A-Za-z_-]{5,})')
ARCHIVE_DIR = 'artifacts'


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def skills_root():
    """data/skills, or None before the Distiller is wired."""
    from mc import distiller
    root = distiller._skills_root
    return Path(root) if root else None


def evidence_ids(text) -> set:
    """The session ids an artifact's frontmatter names as its evidence."""
    m = _FRONT.match(text or '')
    if not m:
        return set()
    found = set()
    for value in _EVIDENCE_KEYS.findall(m.group(1)):
        found.update(_TOKEN.findall(value))
    return found


def _names(path: Path, wanted, *, body=False) -> bool:
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError as e:
        _log(f'[forget] could not read artifact {path}: {e}')
        return False
    if wanted.intersection(evidence_ids(text)):
        return True
    return body and bool(wanted.intersection(_BODY_SESSION.findall(text)))


def _artifact_dirs(proposed: Path):
    """Every artifact directory under _proposed/: <scope>/<dir>/ in the
    current layout, and a legacy flat <dir>/ that holds its .md directly."""
    for entry in sorted(proposed.iterdir()):
        if not entry.is_dir():
            continue
        try:
            children = sorted(entry.iterdir())
        except OSError:
            continue
        if any(c.is_file() and c.name.endswith('.md') for c in children):
            yield entry
        for sub in children:
            if sub.is_dir():
                yield sub


def _queues(root: Path) -> list:
    """_proposed/, then each dated _archive/ folder. In that order: a directory
    the archive tool moves meanwhile is then still met in the archive."""
    out = [root / '_proposed'] if (root / '_proposed').is_dir() else []
    archive = root / '_archive'
    if archive.is_dir():
        out += sorted(d for d in archive.iterdir() if d.is_dir())
    return out


def find_proposed(ids, root=None) -> list:
    """Proposed (and archived) artifact directories whose evidence names one of
    `ids`."""
    root = root or skills_root()
    wanted = {i for i in ids or () if i}
    if not wanted or root is None:
        return []
    out = []
    for d in (d for queue in _queues(root) for d in _artifact_dirs(queue)):
        try:
            mds = [f for f in sorted(d.iterdir()) if f.is_file() and f.name.endswith('.md')]
        except OSError:
            continue
        if any(_names(f, wanted) for f in mds):
            out.append(d)
    return out


def move_proposed(ids, dest: Path, save=None, root=None, prefix='') -> list:
    """Move matching proposed artifacts under `dest`/artifacts/. Returns one
    record per artifact: {'path' (relative to the skills root), 'archived'
    (directory name in the archive), 'files': [{'file', 'sha256', 'bytes'}]}.

    Each file is copied, verified, recorded through `save()` and only then
    removed: a crash leaves the artifact in one place or both, never neither.
    A file whose archive copy does not verify stays where it is and the
    artifact is reported with 'incomplete': True.

    `prefix` keeps a re-application's archive directories apart from the
    first pass's (the same artifact can come back with a restore).
    """
    root = root or skills_root()
    records = []
    if root is None:
        return records
    for n, d in enumerate(find_proposed(ids, root)):
        rel = d.relative_to(root).as_posix()
        archived = f'{prefix}{n:03d}-{d.name}'[:120]
        target = dest / ARCHIVE_DIR / archived
        record = {'path': rel, 'archived': archived, 'files': []}
        records.append(record)
        files = [f for f in sorted(d.rglob('*')) if f.is_file()]
        for f in files:
            name = f.relative_to(d).as_posix()
            try:
                data = f.read_bytes()
                kept = target / name
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_bytes(data)
                if kept.read_bytes() != data:
                    raise OSError('archive copy did not verify')
            except OSError as e:
                _log(f'[forget] artifact file {f} left in place: {e}')
                record['incomplete'] = True
                continue
            record['files'].append({'file': name, 'sha256': _sha(data), 'bytes': len(data)})
            if save is not None:
                save(records)
            f.unlink()
        # Empty directories go with their files; a directory that still holds
        # something (a file that would not archive) is left.
        for sub in sorted((p for p in d.rglob('*') if p.is_dir()), reverse=True):
            _rmdir_if_empty(sub)
        _rmdir_if_empty(d)
    if save is not None:
        save(records)
    return records


def _rmdir_if_empty(d: Path) -> None:
    try:
        d.rmdir()
    except OSError:
        pass


def restore_proposed(records, dest: Path, root=None) -> tuple:
    """Put archived artifacts back. -> (restored paths, conflicts). A file
    that exists again at its old place is left alone and reported."""
    root = root or skills_root()
    restored, conflicts = [], []
    if root is None:
        return restored, [r.get('path', '') for r in records or []]
    for record in records or []:
        src_dir = dest / ARCHIVE_DIR / record.get('archived', '')
        target_dir = root / record.get('path', '')
        clash = False
        for item in record.get('files') or []:
            src, target = src_dir / item['file'], target_dir / item['file']
            if target.exists():
                clash = True
                continue
            data = src.read_bytes()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            if target.read_bytes() != data:
                raise OSError(f"restore of {record.get('path')}/{item['file']} did not verify")
        (conflicts if clash else restored).append(record.get('path', ''))
    return restored, conflicts


def find_promoted(ids, project=None, root=None) -> list:
    """Promoted skills that name the conversation, for "review manually".
    Read-only. Looks in data/skills/_promoted, the user's skills directory
    and the project's own; matches the frontmatter and the "Session <id>"
    lines a promoted skill keeps in its Evidence section."""
    from mc import skills as _skills
    root = root or skills_root()
    wanted = {i for i in ids or () if i}
    if not wanted:
        return []
    places = []
    if root is not None:
        places.append(root / '_promoted')
    places.append(Path(_skills.GLOBAL_SKILLS_DIR))
    project_path = (project or {}).get('project_path') or ''
    if project_path:
        places.append(_skills.project_skills_dir(project_path))
    out = []
    for place in places:
        try:
            dirs = [d for d in sorted(place.iterdir()) if d.is_dir()]
        except OSError:
            continue
        for d in dirs:
            try:
                mds = [f for f in sorted(d.iterdir()) if f.is_file() and f.name.endswith('.md')]
            except OSError:
                continue
            for f in mds:
                if _names(f, wanted, body=True):
                    out.append(str(f))
    return out
