"""Set the queued skill and preference proposals aside (learning plan step 1).

docs/LEARNING_PLAN_2026-12.md: `distiller_write_lessons` is off, and what is
already queued moves from ``data/skills/_proposed/<scope>/<dir>/`` to
``data/skills/_archive/<date>/<scope>/<dir>/``. Nothing is deleted.

Only a directory whose one Markdown file is SKILL.md or PREFERENCE.md moves.
EXPLORATION.md is read back into agent prompts and never does; neither does
anything this module cannot classify (listed for a person instead).

"Forget this conversation" searches the archive too
(mc/conversation_forget_artifacts.py). Run through
tools/archive-lesson-proposals.py; do not Forget a chat while it is moving.

Stdlib only.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

PROPOSED = '_proposed'
ARCHIVE = '_archive'
MANIFEST = 'MANIFEST.json'
LESSON_FILES = {'SKILL.md': 'skill', 'PREFERENCE.md': 'preference'}

_FRONT = re.compile(r'\A---\r?\n(.*?)\r?\n---', re.S)
_KIND = re.compile(r'^kind:[ \t]*["\']?([A-Za-z]+)', re.M)
_CREATED = re.compile(r'^created_at:[ \t]*["\']?(\d{4}-\d{2}-\d{2})', re.M)
_DATE_PREFIX = re.compile(r'\A\d{4}-\d{2}-\d{2}')


def classify(d: Path) -> dict:
    """What one proposal directory is.

    -> {'action': 'move'|'exploration'|'leave', 'kind', 'reason', 'bytes',
    'created'}. 'move' is the only answer that lets the directory be touched.
    """
    out = {'action': 'leave', 'kind': '', 'reason': '', 'bytes': 0, 'created': ''}
    try:
        files = [f for f in d.rglob('*') if f.is_file()]
        out['bytes'] = sum(f.stat().st_size for f in files)
        docs = [f for f in files if f.name.lower().endswith('.md')]
        if len(docs) != 1 or docs[0].parent != d:
            names = ', '.join(sorted(f.relative_to(d).as_posix() for f in docs))
            out['reason'] = (f'not exactly one artifact at the top level '
                             f'({names or "no .md file"})')
            return out
        name = docs[0].name
        if name == 'EXPLORATION.md':
            out.update(action='exploration', kind='exploration')
            return out
        if name not in LESSON_FILES:
            out['reason'] = f'{name} is not a skill or preference'
            return out
        front = _FRONT.match(docs[0].read_text(encoding='utf-8', errors='replace'))
    except OSError as e:
        out['reason'] = f'unreadable: {e}'
        return out
    head = front.group(1) if front else ''
    # The read-floor believes the frontmatter `kind:` over the file name.
    said = _KIND.search(head)
    if said and said.group(1).lower() != LESSON_FILES[name]:
        out['reason'] = f'{name} says kind: {said.group(1)}'
        return out
    created = _CREATED.search(head)
    prefix = _DATE_PREFIX.match(d.name)
    out.update(action='move', kind=LESSON_FILES[name],
               created=(created.group(1) if created
                        else prefix.group(0) if prefix else ''))
    return out


def _subdirs(d: Path) -> list:
    try:
        return sorted(p for p in d.iterdir() if p.is_dir())
    except FileNotFoundError:
        return []


def _scan(base: Path) -> list:
    """(relative '<scope>/<dir>', path, classification) for every proposal
    directory under `base`. A legacy flat <dir>/ holding its .md directly is
    reported as left alone."""
    out = []
    for scope in _subdirs(base):
        if any(f.is_file() and f.name.lower().endswith('.md') for f in scope.iterdir()):
            out.append((scope.name, scope, {
                'action': 'leave', 'kind': '', 'bytes': 0, 'created': '',
                'reason': 'legacy flat layout (no scope folder)'}))
            continue
        for d in _subdirs(scope):
            out.append((f'{scope.name}/{d.name}', d, classify(d)))
    return out


def _totals(items) -> dict:
    """Counts per lesson kind, bytes and date range of classifications."""
    count = {kind: 0 for kind in sorted(LESSON_FILES.values())}
    size, dates = 0, []
    for c in items:
        count[c['kind']] += 1
        size += c['bytes']
        if c['created']:
            dates.append(c['created'])
    return {'count': count, 'bytes': size,
            'date_range': {'oldest': min(dates, default=''),
                           'newest': max(dates, default='')}}


def _write_manifest(date_dir: Path, date: str) -> None:
    """Describe what `date_dir` holds now; rewritten by each run and restore.
    A Forget does not rewrite it."""
    held = [c for _, _, c in _scan(date_dir) if c['action'] == 'move']
    manifest = {'source': f'data/skills/{PROPOSED}', 'archived_on': date,
                'updated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                **_totals(held)}
    tmp = date_dir / (MANIFEST + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(json.dumps(manifest, indent=2) + '\n')
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, date_dir / MANIFEST)


def _move(src: Path, dst: Path) -> str:
    """Rename one directory, never onto an existing one. -> '' or why not."""
    if dst.exists():
        return f'{dst} already exists'
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
    except OSError as e:
        return str(e)
    return ''


def archive(skills_root, *, apply: bool = False, date: str | None = None) -> dict:
    """Move (or, without `apply`, only count) the queued lesson proposals.

    -> {'moved' | 'would_move': totals, 'explorations': n,
        'left_alone': [(rel, reason)], 'date'}.
    """
    root = Path(skills_root)
    date = date or datetime.now().strftime('%Y-%m-%d')
    dest = root / ARCHIVE / date
    done, left, explorations = [], [], 0
    try:
        for rel, d, c in _scan(root / PROPOSED):
            if c['action'] == 'exploration':
                explorations += 1
            elif c['action'] == 'leave':
                left.append((rel, c['reason']))
            else:
                why = _move(d, dest / rel) if apply else ''
                if why:
                    left.append((rel, why))
                else:
                    done.append(c)
    finally:
        if apply and dest.is_dir():
            _write_manifest(dest, date)
    return {'moved' if apply else 'would_move': _totals(done),
            'explorations': explorations, 'left_alone': left, 'date': date}


def restore(skills_root, *, apply: bool = False, date: str | None = None) -> dict:
    """Put archived proposals back in _proposed/ (all dates, or one). A
    directory that exists again at its old place stays in the archive.

    -> {'restored' | 'would_restore': totals, 'left_alone': [(rel, reason)]}.
    """
    root = Path(skills_root)
    done, left = [], []
    for date_dir in _subdirs(root / ARCHIVE):
        if date and date_dir.name != date:
            continue
        try:
            for rel, d, c in _scan(date_dir):
                if c['action'] != 'move':
                    left.append((f'{date_dir.name}/{rel}', c['reason'] or c['kind']))
                    continue
                target = root / PROPOSED / rel
                if apply:
                    why = _move(d, target)
                else:
                    why = f'{target} already exists' if target.exists() else ''
                if why:
                    left.append((f'{date_dir.name}/{rel}', why))
                else:
                    done.append(c)
        finally:
            if apply:
                _write_manifest(date_dir, date_dir.name)
    return {'restored' if apply else 'would_restore': _totals(done),
            'left_alone': left}
