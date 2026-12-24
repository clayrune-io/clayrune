"""The Documents tab's two lists, their search, and keeping them fast.

The DEFAULT list is plans plus the documents agents presented to a person in a
chat (mc/documents_presented.py; Ron, 2026-12-24). "All agent files" is every
`.md` an agent wrote with Write/Edit, with worktree copies folded into the
project's own file. This module also holds what keeps either one quick:

  * eviction of the scan cache that never drops a live transcript's entry
  * one transcript scan at a time per project
  * a background thread that keeps the lists of opened projects warm

It imports nothing from `agent_runtime` or the blueprints at module level (both
import or are wired to it); they hand their helpers in.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from mc.core import _atomic_write_text, _log, time_ago
from mc.documents_presented import worktree_relative
from mc.secrets_store import clayrune_home

# what the search can read; other types match on their name only
SEARCH_TEXT_EXTS = ('.md', '.markdown', '.txt', '.html', '.htm')
SEARCH_MAX_BYTES = 2 * 1024 * 1024

WARM_DELAY_SECONDS = 45.0
WARM_INTERVAL_SECONDS = 600.0
WARM_GAP_SECONDS = 2.0
_PACE_MAX_SECONDS = 0.5

_logged: set = set()


def _log_once(key: tuple, msg: str) -> None:
    """A bound that bites on every open says so once per process."""
    if key in _logged:
        return
    _logged.add(key)
    _log(msg)


# ── rows ─────────────────────────────────────────────────────────────────────

def safe_root(project_path: str) -> str:
    """The project's realpath, or '' when there is none or it is a drive root or
    a bare `C:\\Users`-level folder (same guard as serve-image / serve-file)."""
    if not project_path:
        return ''
    try:
        real = os.path.realpath(project_path)
        if len(Path(real).parts) >= 3 and os.path.isdir(real):
            return real
    except (OSError, ValueError) as e:
        _log(f'[documents] cannot resolve project path {project_path}: {e}')
    return ''


def _inside(real: str, root: str) -> bool:
    rn, ar = os.path.normcase(real), os.path.normcase(root)
    return rn == ar or rn.startswith(ar + os.sep)


def written_rows(project_path: str, hits: Iterable[Dict[str, Any]], *,
                 skip_paths: Iterable[str], is_plan: Callable[[str], Any],
                 is_secret: Callable[[str], Any],
                 title_for: Callable[[Path], str]) -> List[Dict[str, Any]]:
    """The "All agent files" rows: markdown agents wrote inside the project.

    A copy in an agent worktree is dropped when the project has the same
    relative path, and otherwise kept once (the newest) with `unmerged: True`.
    """
    root = safe_root(project_path)
    if not root:
        return []
    skip = {os.path.normcase(p) for p in skip_paths if p}
    found: Dict[str, Dict[str, Any]] = {}

    for h in hits:
        fp = h.get('path') or ''
        if not fp or os.path.normcase(fp) in skip or is_plan(fp):
            continue  # plans are listed by the caller
        try:
            real = os.path.realpath(fp)
        except (OSError, ValueError):
            continue
        if not _inside(real, root) or not os.path.isfile(real) or is_secret(real):
            continue  # outside this project, deleted/moved since, or a secret
        rel = worktree_relative(real, root)
        if rel and os.path.isfile(os.path.join(root, rel)):
            continue
        key = 'worktree:' + os.path.normcase(rel) if rel else os.path.normcase(real)
        row = found.get(key)
        if row is None or (h.get('ts') or '') >= (row['ts'] or ''):
            found[key] = {'real': real, 'ts': h.get('ts', ''),
                          'session_id': h.get('session_id', ''),
                          'location': rel or os.path.relpath(real, root), 'unmerged': bool(rel)}

    rows = []
    for r in found.values():
        path = Path(r['real'])
        row = {
            'path': r['real'],
            'filename': path.name,
            'title': title_for(path),
            'kind': 'doc',
            'location': r['location'],
            'task': '',
            'ts': r['ts'],
            'ts_relative': time_ago(r['ts']),
            'session_id': r['session_id'],
            'deletable': False,
        }
        if r['unmerged']:
            row['unmerged'] = True
        rows.append(row)
    return rows


def with_presented(plan_rows: List[Dict[str, Any]],
                   presented: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The default rows: every plan, plus every presented document. A plan that
    was also presented is one row, dated and linked by the presentation."""
    rest = dict(presented)
    rows = []
    for plan in plan_rows:
        shown = rest.pop(os.path.normcase(os.path.realpath(plan['path'])), None)
        if shown:
            if (shown['ts'] or '') >= (plan.get('ts') or ''):
                plan = {**plan, 'ts': shown['ts'], 'ts_relative': shown['ts_relative'],
                        'session_id': shown['session_id'] or plan.get('session_id', ''),
                        'conversation_id': shown['conversation_id'],
                        'engine': shown['engine']}
            if shown['label']:
                plan = {**plan, 'title': shown['label']}
        rows.append(plan)
    return rows + list(rest.values())


# ── search ───────────────────────────────────────────────────────────────────

def search_rows(rows: List[Dict[str, Any]], query: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Search the list that is showing: names and, for text files, content.
    Every word must appear. Name matches first, then the list's own order.
    Same hit shape as /docs/search, with » « around the matched words."""
    terms = list(dict.fromkeys(re.findall(r'\w{2,}', (query or '').lower())))
    if not terms:
        return []
    mark = re.compile('(' + '|'.join(re.escape(t) for t in terms) + ')', re.I)
    by_name: List[Dict[str, Any]] = []
    by_text: List[Dict[str, Any]] = []
    for row in rows:
        name = f"{row.get('title', '')} {row.get('location') or row.get('filename', '')}"
        text = ''
        if str(row['path']).lower().endswith(SEARCH_TEXT_EXTS):
            try:
                with open(row['path'], 'r', encoding='utf-8', errors='replace') as fh:
                    text = fh.read(SEARCH_MAX_BYTES)
            except OSError as e:
                _log(f"[documents] search could not read {row.get('filename')}: {e}")
        low_name, low_text = name.lower(), text.lower()
        if not all(t in low_name or t in low_text for t in terms):
            continue
        best, best_line, best_count = '', 0, 0
        for number, line in enumerate(text.split('\n'), 1):
            count = sum(t in line.lower() for t in terms)
            if count > best_count:
                best, best_line, best_count = line.strip(), number, count
        if best:
            first = mark.search(best)
            start = max(0, first.start() - 80) if first else 0
            best = best[start:start + 220]
        hit = {'file': row.get('location') or row.get('filename', ''), 'path': row['path'],
               'heading': row.get('title', ''), 'line_start': best_line, 'tier': '',
               'snippet': mark.sub('»\\1«', best)}
        (by_name if all(t in low_name for t in terms) else by_text).append(hit)
        if len(by_name) >= limit:
            break
    return (by_name + by_text)[:limit]


# ── scan cache eviction ──────────────────────────────────────────────────────

def prune_scan_cache(cache: Dict[str, Any], max_entries: int, touched: set,
                     own_dirs: Iterable[Path]) -> int:
    """Drop entries whose transcript no longer exists; never a live one.

    `own_dirs` are the transcript folders of the project just scanned (their
    `--clayrune-agents-*` worktree siblings included): its dead entries go on
    every pass. Other projects' dead entries go only when the cache is over
    `max_entries`. A live entry is never evicted, so opening one project cannot
    make another one cold. Returns the number dropped.
    """
    prefixes = tuple(p for d in own_dirs
                     for p in (str(d) + os.sep, str(d) + '--clayrune-agents-'))
    dropped = 0

    def _drop_dead(keys):
        nonlocal dropped
        for k in keys:
            if k not in touched and not os.path.exists(k):
                if cache.pop(k, None) is not None:
                    dropped += 1

    _drop_dead([k for k in list(cache) if k.startswith(prefixes)] if prefixes else [])
    if len(cache) > max_entries:
        _drop_dead(list(cache))
        if len(cache) > max_entries:
            _log_once(('cache', max_entries),
                      f'[doc-cache] {len(cache)} live transcripts, over the {max_entries} '
                      f'bound; keeping them all')
    return dropped


# ── one scan at a time per project ───────────────────────────────────────────

class _Flight:
    def __init__(self, urgent: bool):
        self.done = threading.Event()
        self.urgent = threading.Event()
        if urgent:
            self.urgent.set()
        self.result: Any = None
        self.error: Optional[BaseException] = None

    def pace(self, busy_seconds: float) -> None:
        """A background scan rests as long as it just worked (capped), until
        somebody is waiting for it."""
        if not self.urgent.is_set():
            self.urgent.wait(min(busy_seconds, _PACE_MAX_SECONDS))


_flights: Dict[str, _Flight] = {}
_flights_guard = threading.Lock()


def single_flight(key: str, run: Callable[[Callable[[float], None]], Any], *,
                  background: bool = False) -> Any:
    """Run `run(pace)` unless `key` is already running; then wait for that
    result. A foreground caller joining a background scan ends its resting."""
    with _flights_guard:
        flight = _flights.get(key)
        leader = flight is None
        if flight is None:
            flight = _flights[key] = _Flight(urgent=not background)
        elif not background:
            flight.urgent.set()
    if not leader:
        flight.done.wait()
        if flight.error is not None:
            raise flight.error
        return flight.result
    try:
        flight.result = run(flight.pace)
        return flight.result
    except BaseException as e:
        flight.error = e
        raise
    finally:
        with _flights_guard:
            _flights.pop(key, None)
        flight.done.set()


# ── keep warm ────────────────────────────────────────────────────────────────

_state_lock = threading.Lock()


def opened_path() -> Path:
    """Outside the repo and DATA_DIR (every *.json there is read as a project)."""
    return clayrune_home() / 'documents_opened.json'


def _read_opened() -> Dict[str, Any]:
    try:
        doc = json.loads(opened_path().read_text(encoding='utf-8'))
        if isinstance(doc, dict) and isinstance(doc.get('projects'), list):
            return doc
        _log('[documents] opened-projects file has the wrong shape; starting over')
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        _log(f'[documents] could not read the opened-projects file: {e}')
    return {'projects': []}


def _add_opened(ids: Iterable[str], **flags: Any) -> None:
    with _state_lock:
        doc = _read_opened()
        new = [i for i in ids if i and i not in doc['projects']]
        if not new and all(doc.get(k) == v for k, v in flags.items()):
            return
        doc['projects'] = doc['projects'] + new
        doc.update(flags)
        try:
            opened_path().parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(opened_path(), json.dumps(doc))
        except OSError as e:
            _log(f'[documents] could not save the opened-projects file: {e}')


def record_opened(project_id: str) -> None:
    """Remember that this project's Documents were asked for."""
    if project_id and project_id != '_incognito':
        _add_opened([project_id])


def opened_projects() -> List[str]:
    return [i for i in _read_opened()['projects'] if isinstance(i, str)]


def seed_opened_from_cache(projects: Iterable[Dict[str, Any]]) -> None:
    """Once: a project with entries in the saved scan cache had its Documents
    opened before this list existed, because nothing else fills that cache."""
    if _read_opened().get('seeded'):
        return
    from mc import agent_runtime, claude_paths, doc_write_cache_store
    keys = [*doc_write_cache_store.read_keys(), *list(agent_runtime._DOC_WRITE_CACHE)]
    home = str(agent_runtime._CLAUDE_HOME) + os.sep
    have = {k[len(home):].split(os.sep)[0].split('--clayrune-agents-')[0]
            for k in keys if k.startswith(home)}
    _add_opened([p.get('id', '') for p in projects
                 if p.get('project_path') and p.get('id') != '_incognito'
                 and have.intersection(claude_paths.dir_names(p['project_path']))],
                seeded=True)


def warm_once(refresh: Callable[[Dict[str, Any]], Any],
              load_project: Callable[[str], Optional[Dict[str, Any]]],
              stop: Optional[threading.Event] = None) -> None:
    for pid in opened_projects():
        if stop is not None and stop.is_set():
            return
        try:
            project = load_project(pid)
            if not project or not project.get('project_path'):
                continue
            t0 = time.monotonic()
            refresh(project)
            took = time.monotonic() - t0
            if took > 5:
                _log(f'[documents] warmed {pid} in the background in {took:.0f}s')
        except Exception as e:
            _log(f'[documents] background refresh failed for {pid}: {e}')
        if stop is not None:
            stop.wait(WARM_GAP_SECONDS)


def start(*, refresh: Callable[[Dict[str, Any]], Any],
          load_project: Callable[[str], Optional[Dict[str, Any]]],
          load_projects: Callable[[], Iterable[Dict[str, Any]]]) -> threading.Event:
    """Start the keep-warm thread. Returns the event that stops it."""
    stop = threading.Event()

    def _loop():
        # Seed before the delay: a tab opened meanwhile rewrites the saved file
        # this reads.
        try:
            seed_opened_from_cache(load_projects())
        except Exception as e:
            _log(f'[documents] could not list the projects to keep warm: {e}')
        if stop.wait(WARM_DELAY_SECONDS):
            return
        while True:
            try:
                warm_once(refresh, load_project, stop)
            except Exception as e:
                _log(f'[documents] background refresh pass failed: {e}')
            if stop.wait(WARM_INTERVAL_SECONDS):
                return

    threading.Thread(target=_loop, daemon=True, name='documents-warm').start()
    return stop
