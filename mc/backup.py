"""Clayrune backup / restore — Phase 1 + Phase 2 + Phase 3a of
docs/BACKUP_EXPORT_SPEC.md.

Phase 1: full-install backup + restore, complete by default, same-machine
semantics only. Phase 2 (below the Phase 1 code, "Phase 2" banner comment):
per-project export/import with a dry-run collision report (§4.4), the vault
re-encrypt category (§4.2, via ``mc.secrets_store.export_all_for_backup`` /
``import_all_from_backup`` — no plaintext ever passes through this module),
and the path-remap machinery §8 exists for: a project's memory vault
directory *is* its encoded absolute ``project_path``, so importing onto a
machine where that path differs must rewrite the project record, re-encode
and relocate the vault dir, and remap every other project-scoped archive
member (records, artifacts, transcripts, unprotected) to the new path/id
consistently — a missed one silently orphans that surface, not an error.
Manifest format 1, including the ``categories`` field (spec §4.5) so it never
needed a format bump to grow into this. Phase 3a (below the Phase 2 code,
"Phase 3a" banner comment): backend-only restore points — cheap, frequent,
per-project snapshots (record + sidecars + memory vault + AGENT_RULES.md,
spec §4.3) with create/list/label/pin/delete/rollback, retention, and a
structured "what rollback cannot reverse" report. No frontend here — the
checklist UI and the restore-point UI are a separate, parallel change against
``static/``.

Importable WITHOUT server.py (spec §6, same isolation rule as distiller.py) —
every path is resolved independently here, the way ``mc/db.py`` and
``tools/backlog-key-backfill.py`` already do for the project-records dir, so
``tools/clayrune-backup.py`` can restore a broken install with no server
running. Nothing in this module imports ``server``.

Categories (spec §4.6, all default ON — Ron's "everything unless the user
explicitly unticks" ruling):
  records      — project records + sidecars, config/settings/schedules,
                 hiveminds, data/skills, memory vaults, characters,
                 ~/.claude/skills
  artifacts    — docs/_journal per project, data/media, data/reply_archive,
                 data/maintenance_reports, data/projects/<id>/ workspaces
  media        — data/uploads
  transcripts  — ~/.claude/projects/**/*.jsonl + ~/.codex/sessions
  unprotected  — §4.8: untracked-not-ignored files in git checkouts (10MB
                 per-file ceiling) + whole non-git registered project dirs
                 (junk-dir names excluded), per-directory line items
  vault        — NOT AVAILABLE in Phase 1 (Phase 2 does the re-encrypt
                 machinery, spec §4.2/§4.9). Always recorded, never silently
                 omitted (spec §4.5 "categories is load-bearing").

DATA_DIR discipline (CLAUDE.md, spec §5): nothing this module writes lands
under ``data/projects/`` except restored project records + their already
sidecar-suffix-excluded files — every restore write into DATA_DIR is checked
against ``EXCLUDED_SIDECAR_SUFFIXES`` first, and a stray name is refused, not
written. Archives themselves live under ``~/.clayrune/backups/`` (§5),
alongside restore points and the secrets vault — never under the repo, so
there is nothing here for git to see and nothing to gitignore.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from mc.blueprints.project_routes import EXCLUDED_SIDECAR_SUFFIXES
from mc import backup_path_guard as _path_guard
from mc import claude_paths as _claude_paths
from mc import backup_stream as _stream
from mc import backup_restore_point_guard as _rp_guard
from mc import off_record_repair as _off_record_repair  # the registry is merged on restore, never copied over
from mc import secrets_store as _secrets_store
from mc import state as _state
from mc.atomic_json import read_text_with_retry, write_json_atomic
from mc.core import _log
from mc.secrets_store import clayrune_home

# ── Path resolution — standalone, mirrors server._resolve_dirs() dev-mode
#    shape (MC_DATA_DIR wins; else the repo root, two levels up from this
#    file: mc/backup.py -> mc/ -> repo root). See mc/db.py._resolve_default_path
#    and tools/backlog-key-backfill.py._resolve_data_dir for the same idiom. ──

REPO_ROOT = Path(__file__).resolve().parent.parent


def _data_root() -> Path:
    override = os.environ.get('MC_DATA_DIR')
    return Path(override) if override else REPO_ROOT


def _paths():
    """Recomputed on every call (not cached at import time) so tests can flip
    MC_DATA_DIR / CLAYRUNE_HOME / HOME via monkeypatch and see it take effect,
    the same reason mc/db.py's resolver is a function, not a module constant."""
    root = _data_root()
    data = root / 'data'
    home = Path(os.environ.get('USERPROFILE') or os.environ.get('HOME') or str(Path.home()))
    claude_dir = home / '.claude'
    return {
        'root': root,
        'data': data,
        'data_dir': data / 'projects',          # == DATA_DIR elsewhere
        'uploads_dir': data / 'uploads',
        'config_json': root / 'config.json',     # server.CONFIG_PATH's real dev-mode location
        'settings_json': data / 'settings.json',
        'grid_layout_json': data / 'grid_layout.json',
        'schedules_json': data / 'schedules.json',
        'agent_labels_json': data / 'agent_labels.json',
        'session_labels_json': data / 'session_labels.json',
        'notifications_json': data / 'notifications.json',
        'shared_rules_md': data / 'SHARED_RULES.md',
        'mc_builtin_mcps': data / 'mc_builtin_mcps_global.json',
        'hiveminds_dir': data / 'hiveminds',
        'skills_dir': data / 'skills',
        'mcp_dir': data / 'mcp',
        'media_dir': data / 'media',
        'reply_archive_dir': data / 'reply_archive',
        'maintenance_reports_dir': data / 'maintenance_reports',
        'memory_fallback_dir': data / 'memory',   # projects with no project_path
        'claude_dir': claude_dir,
        'claude_projects_dir': claude_dir / 'projects',
        'claude_agents_dir': claude_dir / 'agents',
        'claude_skills_dir': claude_dir / 'skills',
        'codex_sessions_dir': home / '.codex' / 'sessions',
        'backup_dir': _configured_backup_dir() or (clayrune_home() / 'backups'),
        'incoming_dir': clayrune_home() / 'backups' / '_incoming',
        'restore_points_dir': clayrune_home() / 'restore-points',
        # Which conversations memory may never read (mc/off_record.py).
        'off_record_registry': _off_record_repair.registry_path(),
    }


def _configured_backup_dir() -> Optional[Path]:
    """The user's chosen backup destination (``backup_dest_dir`` in
    config.json — mc/blueprints/settings_routes.py's ``_CONFIG_EDITABLE_KEYS``
    pattern), or None when unset/blank so callers fall back to the default.
    Standalone-safe: ``state.CONFIG`` is an empty dict when this module is
    imported without server.py (tools/clayrune-backup.py), which is exactly
    the "unset" case."""
    val = (_state.CONFIG or {}).get('backup_dest_dir')
    return Path(val) if val else None


# Spec §4.8: files git already tracks/ignores are git's problem, not ours;
# regenerable tool output inside a NON-git registered project dir is the same
# class .gitignore filters for a checkout, so the same names are excluded.
JUNK_DIR_NAMES = {'node_modules', '.venv', 'venv', '__pycache__', '.cache', 'dist', 'build'}

# Spec §4.8(a): a stray dataset or video in an otherwise-tracked checkout must
# not silently balloon the default archive. Does NOT apply inside sub-class
# (b) non-git dirs — spec is explicit that a ceiling there would gut the very
# content the line item exists to carry.
CHECKOUT_FILE_CEILING = 10 * 1024 * 1024

DEFAULT_CATEGORIES = ('records', 'artifacts', 'media', 'transcripts', 'unprotected')

FORMAT_VERSION = 1


class BackupError(Exception):
    pass


class BackupFormatError(BackupError):
    """Archive format is newer than this reader supports (spec §4.5)."""


class BackupIntegrityError(BackupError):
    """A file's sha256 didn't match before any write happened (spec §4.5)."""


class BackupCancelled(BackupError):
    """The caller asked for the create to stop mid-write.

    Cooperative, never a killed thread: create_backup() polls ``cancel_cb``
    between entries and raises this, so the write unwinds through the same
    ``except BaseException`` that deletes the .partial temp — an aborted
    48GB run leaves no multi-GB orphan behind. Kept distinct from a plain
    BackupError so a caller can report 'cancelled' rather than 'failed';
    the user asked for this outcome, it is not a defect.
    """


def _is_within(child: Path, parent: Path) -> bool:
    return child == parent or parent in child.parents


def validate_backup_dest_dir(dest_dir: Path | str) -> Path:
    """Refuse a backup destination inside the repo or inside DATA_DIR
    (data/projects/) — CLAUDE.md binding rules: nothing operator-specific
    goes in the repo (an archive carries the vault + operator-specific
    state), and a stray non-project file under data/projects/ is read as a
    malformed project record and 500s both restart endpoints. Returns the
    resolved path when it's safe; raises BackupError, never rewrites the
    path silently."""
    resolved = Path(dest_dir).expanduser().resolve()
    repo_root = REPO_ROOT.resolve()
    if _is_within(resolved, repo_root):
        raise BackupError(
            f'refusing backup destination inside the repo ({resolved}) — '
            'archives contain operator-specific state that must never live in the repo; '
            'pick a directory outside the checkout')
    data_dir = _paths()['data_dir'].resolve()
    if _is_within(resolved, data_dir):
        raise BackupError(
            f'refusing backup destination inside data/projects/ ({resolved}) — '
            'a stray file there is read as a malformed project record and breaks '
            'both restart endpoints; pick a different directory')
    return resolved


def effective_backup_dir_config() -> Optional[str]:
    """The raw configured ``backup_dest_dir`` value (None when unset) — for
    the UI to show the user what's actually persisted, separate from
    ``_paths()['backup_dir']``'s resolved effective path."""
    val = (_state.CONFIG or {}).get('backup_dest_dir')
    return str(val) if val else None


def effective_backup_dir() -> str:
    """The path a backup actually lands in when no per-call override is
    given — configured default, else ~/.clayrune/backups."""
    return str(_paths()['backup_dir'])


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _clayrune_version() -> str:
    """Best-effort ``git describe`` — advisory only, never fails the backup."""
    try:
        out = subprocess.run(
            ['git', 'describe', '--tags', '--always', '--dirty'],
            cwd=str(REPO_ROOT), capture_output=True, text=True, encoding='utf-8',
            errors='replace', timeout=5, stdin=subprocess.DEVNULL)
        v = out.stdout.strip()
        if v:
            return v
    except Exception as e:
        _log(f"[backup] git describe failed: {e}")
    return 'unknown'


# ── Registered projects ───────────────────────────────────────────────────────

def _iter_registered_projects(data_dir: Path) -> list[dict]:
    """Every real project record — mirrors load_projects()' sidecar exclusion.
    Standalone (no wire()) by design: this must work with no server running."""
    out = []
    if not data_dir.is_dir():
        return out
    for f in sorted(data_dir.glob('*.json')):
        if f.name.endswith(EXCLUDED_SIDECAR_SUFFIXES):
            continue
        try:
            rec = json.loads(f.read_text(encoding='utf-8'))
        except Exception as exc:
            _log(f"[backup] skipping unreadable project record {f.name}: {exc}", flush=True)
            continue
        if not isinstance(rec, dict):
            _log(f"[backup] skipping project record {f.name}: expected an object", flush=True)
            continue
        rec.setdefault('id', f.stem)
        out.append(rec)
    return out


def _is_git_repo(path: Path) -> bool:
    return (path / '.git').exists()


def _git_info(path: Path) -> tuple[Optional[str], Optional[str]]:
    """(remote_url, head_sha), best-effort, never raises. Advisory pointer only
    (spec §4.1) — Phase 1 doesn't act on it, but format 1 carries it forever."""
    def _run(args):
        try:
            r = subprocess.run(['git', '-C', str(path)] + args,
                               capture_output=True, text=True, encoding='utf-8', errors='replace',
                               timeout=5, stdin=subprocess.DEVNULL)
            return r.stdout.strip() if r.returncode == 0 else None
        except Exception as e:
            _log(f"[backup] git {args[0] if args else '?'} failed for {path}: {e}")
            return None
    if not _is_git_repo(path):
        return None, None
    return _run(['config', '--get', 'remote.origin.url']), _run(['rev-parse', 'HEAD'])


def _untracked_not_ignored(path: Path) -> Optional[list[str]]:
    try:
        r = subprocess.run(
            ['git', '-C', str(path), 'ls-files', '--others', '--exclude-standard'],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=30, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            _log(f"[backup] git ls-files exited {r.returncode} for {path}: {r.stderr.strip()}")
            return None
        return [ln for ln in r.stdout.splitlines() if ln]
    except Exception as e:
        _log(f"[backup] git ls-files failed for {path}: {e}")
        return None


def _encode_project_path(project_path: str) -> Optional[str]:
    """claude_paths, not mc.memory: this module must work standalone, and
    mc.memory's globals are empty until its wire() runs."""
    return _claude_paths.encode(project_path)


def _memory_dir_for(project: dict, paths: dict) -> Optional[Path]:
    """The directory holding a project's memory vault (MEMORY.md, archive,
    topic files, position files, …) — the one the memory reader uses
    (claude_paths.memory_dir), falling back to nothing (the MC fallback is a
    single flat file, handled separately in _memory_files_for)."""
    d = _claude_paths.memory_dir(paths['claude_projects_dir'], project.get('project_path', ''))
    return d if d is not None and d.is_dir() else None


def _other_memory_entries(project: dict, paths: dict) -> list[_Entry]:
    """Memory folders under this project's other encodings that also hold
    data. Archived under their own names so no backup drops them; a restore
    puts them back where they were, an import reports them as skipped."""
    found = _claude_paths.memory_dirs_with_data(
        paths['claude_projects_dir'], project.get('project_path', ''))
    return [e for d in found[1:]
            for e in _walk_dir(d, 'records', f"records/memory_other/{project['id']}/{d.parent.name}")]


def _memory_files_for(project: dict, paths: dict) -> list[Path]:
    """Ordered file list for one project's memory corpus. Copy order is
    load-bearing (spec §2/§6, tools/memory-snapshot.py precedent): MEMORY.md
    first, then the archive, then everything else, so a concurrent
    floor-eviction duplicates a line at worst instead of losing one."""
    d = _memory_dir_for(project, paths)
    if d is not None:
        files = [f for f in d.rglob('*') if f.is_file()]
        head = [f for f in files if f.name == 'MEMORY.md']
        arch = [f for f in files if f.name == 'MEMORY_ARCHIVE.md']
        rest = [f for f in files if f.name not in ('MEMORY.md', 'MEMORY_ARCHIVE.md')]
        return head + arch + sorted(rest)
    # MC fallback location: one flat file per project (no topic files).
    fallback = paths['memory_fallback_dir'] / f"{project['id']}.md"
    return [fallback] if fallback.is_file() else []


# ── File-entry model ──────────────────────────────────────────────────────────

@dataclass
class _Entry:
    dest: Path            # absolute path this file lives at / restores to
    category: str
    arc_prefix: str        # zip member = f"{arc_prefix}/{relpath}"
    relpath: str
    reserialize_json: bool = False
    # The real directory this entry is enumerated from — size_preview() groups
    # entries by this to build the per-category breakdown rows (spec parity
    # with _enumerate_unprotected's `lines`, extended to every category, not
    # just unprotected). None falls back to arc_prefix (still a stable group
    # key, just not a real filesystem path).
    group_path: Optional[Path] = None


@dataclass
class _Warning:
    kind: str               # 'oversize_skipped' | 'junkdir_skipped' | 'unreadable' | 'vanished' | 'refused' | 'unverified'
    path: str
    detail: str = ''
    bytes: int = 0


def _dir_size(root: Path) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            try:
                total += (Path(dirpath) / name).stat().st_size
            except OSError:
                continue
    return total


def _walk_dir(root: Path, category: str, arc_prefix: str,
              skip_dirnames: frozenset = frozenset()) -> list[_Entry]:
    entries = []
    if not root.is_dir():
        return entries
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirnames]
        for name in filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(root).as_posix()
            entries.append(_Entry(dest=p, category=category, arc_prefix=arc_prefix, relpath=rel,
                                  group_path=root))
    return entries


# ── Per-category enumeration (shared by size-preview and create) ────────────

def _enumerate_records(paths: dict, projects: list[dict]) -> tuple[list[_Entry], list[_Warning]]:
    entries: list[_Entry] = []
    warnings: list[_Warning] = []
    dd = paths['data_dir']
    if dd.is_dir():
        for f in sorted(dd.iterdir()):
            if f.is_file() and f.suffix in ('.json', '.jsonl'):
                entries.append(_Entry(dest=f, category='records', arc_prefix='records/projects',
                                      relpath=f.name, reserialize_json=(f.suffix == '.json'),
                                      group_path=dd))
    for key, arc in (
        ('config_json', 'records/config'), ('settings_json', 'records/config'),
        ('grid_layout_json', 'records/config'), ('schedules_json', 'records/config'),
        ('agent_labels_json', 'records/config'), ('session_labels_json', 'records/config'),
        ('notifications_json', 'records/config'), ('shared_rules_md', 'records/config'),
        ('mc_builtin_mcps', 'records/config'),
    ):
        f = paths[key]
        if f.is_file():
            entries.append(_Entry(dest=f, category='records', arc_prefix=arc, relpath=f.name,
                                  reserialize_json=(f.suffix == '.json'), group_path=f.parent))
    # The off-the-record registry travels with the agent logs and memory it
    # guards. A restore merges it into the live file (restore_backup).
    registry = paths['off_record_registry']
    if registry.is_file():
        entries.append(_Entry(dest=registry, category='records',
                              arc_prefix=_off_record_repair.REGISTRY_ARC_PREFIX,
                              relpath=registry.name, group_path=registry.parent))
    for key, arc in (('hiveminds_dir', 'records/hiveminds'), ('skills_dir', 'records/data-skills'),
                     ('mcp_dir', 'records/mcp')):
        entries += _walk_dir(paths[key], 'records', arc)
    for proj in projects:
        d = _memory_dir_for(proj, paths)
        base = d if d is not None else paths['memory_fallback_dir']
        for f in _memory_files_for(proj, paths):
            try:
                rel = f.relative_to(base).as_posix()
            except ValueError:
                rel = f.name
            entries.append(_Entry(dest=f, category='records',
                                  arc_prefix=f"records/memory/{proj['id']}", relpath=rel,
                                  group_path=base))
        entries += _other_memory_entries(proj, paths)
    entries += _walk_dir(paths['claude_agents_dir'], 'records', 'records/characters')
    entries += _walk_dir(paths['claude_skills_dir'], 'records', 'records/home-skills')
    return entries, warnings


def _enumerate_artifacts(paths: dict, projects: list[dict]) -> tuple[list[_Entry], list[_Warning]]:
    entries: list[_Entry] = []
    warnings: list[_Warning] = []
    for proj in projects:
        pp = proj.get('project_path', '')
        if pp:
            journal = Path(pp) / 'docs' / '_journal'
            entries += _walk_dir(journal, 'artifacts', f"artifacts/journal/{proj['id']}")
        ws = paths['data_dir'] / proj['id']
        if ws.is_dir():
            entries += _walk_dir(ws, 'artifacts', f"artifacts/workspace/{proj['id']}")
    entries += _walk_dir(paths['media_dir'], 'artifacts', 'artifacts/media')
    entries += _walk_dir(paths['reply_archive_dir'], 'artifacts', 'artifacts/reply_archive')
    entries += _walk_dir(paths['maintenance_reports_dir'], 'artifacts', 'artifacts/maintenance_reports')
    return entries, warnings


def _enumerate_media(paths: dict, _projects: list[dict]) -> tuple[list[_Entry], list[_Warning]]:
    return _walk_dir(paths['uploads_dir'], 'media', 'media/uploads'), []


def _enumerate_transcripts(paths: dict, _projects: list[dict]) -> tuple[list[_Entry], list[_Warning]]:
    entries: list[_Entry] = []
    root = paths['claude_projects_dir']
    if root.is_dir():
        for f in root.rglob('*.jsonl'):
            if f.is_file():
                rel = f.relative_to(root).as_posix()
                # Breakdown groups by the first path segment (the encoded
                # project dir) rather than the whole transcripts/claude tree,
                # so the disclosure shows per-project transcript size instead
                # of one opaque combined row.
                top = rel.split('/', 1)[0]
                entries.append(_Entry(dest=f, category='transcripts',
                                      arc_prefix='transcripts/claude', relpath=rel,
                                      group_path=root / top))
    entries += _walk_dir(paths['codex_sessions_dir'], 'transcripts', 'transcripts/codex')
    return entries, []


def _enumerate_unprotected(paths: dict, projects: list[dict],
                           exclude_projects: frozenset = frozenset()
                           ) -> tuple[list[_Entry], list[_Warning], list[dict]]:
    """Returns (entries, warnings, directory_line_items) — spec §4.8. Each
    registered project with a real project_path gets exactly one line item,
    either a bounded 'checkout' sweep or an unbounded 'nongit' whole-dir sweep."""
    entries: list[_Entry] = []
    warnings: list[_Warning] = []
    lines: list[dict] = []
    for proj in projects:
        pid = proj['id']
        pp = proj.get('project_path', '')
        if not pp or pid in exclude_projects:
            continue
        p = Path(pp)
        if not p.is_dir():
            warnings.append(_Warning('vanished', pp, f"project {pid}: project_path does not exist"))
            continue
        # Self-reference guard: if this checkout IS the install whose data/
        # dir we're already archiving whole under records/artifacts/media,
        # its own data/ subtree must not ALSO be swept as "unprotected work".
        # Found for real on this install: data/agent_labels.json isn't
        # gitignored, so it showed up in git ls-files too — 359 of
        # mission_control's 453 "untracked" files were under data/, and one
        # that changed between the two sweep passes produced a spurious
        # restore conflict. Skip anything under the resolved data dir here.
        try:
            own_data_rel = paths['data'].resolve().relative_to(p.resolve()).as_posix()
        except (ValueError, OSError):
            own_data_rel = None
        if _is_git_repo(p):
            names = _untracked_not_ignored(p)
            if names is None:
                warnings.append(_Warning('unreadable', pp, f"project {pid}: git ls-files failed"))
                continue
            if own_data_rel is not None:
                skip_bytes = 0
                skip_count = 0
                kept = []
                for rel in names:
                    if rel == own_data_rel or rel.startswith(own_data_rel + '/'):
                        skip_count += 1
                        try:
                            skip_bytes += (p / rel).stat().st_size
                        except OSError:
                            pass
                        continue
                    kept.append(rel)
                if skip_count:
                    warnings.append(_Warning('own_data_dir_skipped', str(paths['data']),
                                             f"project {pid}: already covered by records/artifacts/media, "
                                             f"not swept again as unprotected ({skip_count} files)",
                                             bytes=skip_bytes))
                names = kept
            line_bytes = line_files = 0
            for rel in names:
                f = p / rel
                try:
                    size = f.stat().st_size
                except OSError:
                    warnings.append(_Warning('vanished', str(f), f"project {pid}: disappeared during sweep"))
                    continue
                if size > CHECKOUT_FILE_CEILING:
                    warnings.append(_Warning('oversize_skipped', str(f),
                                             f"project {pid}: over the 10MB checkout ceiling", bytes=size))
                    continue
                entries.append(_Entry(dest=f, category='unprotected',
                                      arc_prefix=f"unprotected/checkout/{pid}", relpath=rel))
                line_bytes += size
                line_files += 1
            lines.append({'project_id': pid, 'kind': 'checkout', 'path': str(p),
                          'bytes': line_bytes, 'files': line_files})
        else:
            before = len(entries)
            line_bytes = 0
            for dirpath, dirnames, filenames in os.walk(p):
                junk = [d for d in dirnames if d in JUNK_DIR_NAMES]
                for jd in junk:
                    jpath = Path(dirpath) / jd
                    jbytes = _dir_size(jpath)
                    warnings.append(_Warning('junkdir_skipped', str(jpath),
                                             f"project {pid}: regenerable tool output, excluded", bytes=jbytes))
                dirnames[:] = [d for d in dirnames if d not in JUNK_DIR_NAMES]
                for name in filenames:
                    f = Path(dirpath) / name
                    try:
                        size = f.stat().st_size
                    except OSError:
                        warnings.append(_Warning('vanished', str(f), f"project {pid}: disappeared during sweep"))
                        continue
                    rel = f.relative_to(p).as_posix()
                    entries.append(_Entry(dest=f, category='unprotected',
                                          arc_prefix=f"unprotected/nongit/{pid}", relpath=rel))
                    line_bytes += size
            lines.append({'project_id': pid, 'kind': 'nongit', 'path': str(p),
                          'bytes': line_bytes, 'files': len(entries) - before,
                          'over_1gb': line_bytes > 1024 ** 3})
    return entries, warnings, lines


_ENUMERATORS: dict[str, Callable] = {
    'records': _enumerate_records,
    'artifacts': _enumerate_artifacts,
    'media': _enumerate_media,
    'transcripts': _enumerate_transcripts,
}


def _normalize_categories(categories: Optional[dict]) -> dict:
    """No categories object => full default, everything ON (spec §6). An
    explicit object opts OUT per category only — a category missing from the
    dict stays ON, matching 'the checklist is opt-out' (§4.6)."""
    out = {c: True for c in DEFAULT_CATEGORIES}
    if categories:
        for k, v in categories.items():
            if k in out:
                out[k] = v
    return out


def _unprotected_exclusions(categories: dict) -> frozenset:
    u = categories.get('unprotected')
    if isinstance(u, dict):
        return frozenset(u.get('exclude_projects') or [])
    return frozenset()


def _unprotected_enabled(categories: dict) -> bool:
    u = categories.get('unprotected')
    if isinstance(u, dict):
        return True  # dict form = "on, minus these directories"
    return bool(u)


# ── Size preview (spec §4.6 — GET /api/backup/size-preview) ─────────────────

def size_preview(categories: Optional[dict] = None) -> dict:
    cats = _normalize_categories(categories)
    paths = _paths()
    projects = _iter_registered_projects(paths['data_dir'])
    result: dict[str, Any] = {'generated_at': _now_iso(), 'categories': {}, 'warnings': [], 'total_bytes': 0}

    for name in ('records', 'artifacts', 'media', 'transcripts'):
        if not cats.get(name):
            result['categories'][name] = {'enabled': False, 'bytes': 0, 'files': 0, 'directories': []}
            continue
        entries, warns = _ENUMERATORS[name](paths, projects)
        total = 0
        n = 0
        # Same per-directory breakdown unprotected already had (§4.8), now for
        # every category: bucket by each entry's group_path (the real dir it
        # was enumerated from), computed in this same stat pass rather than a
        # second filesystem walk.
        groups: dict[str, dict] = {}
        for e in entries:
            try:
                sz = e.dest.stat().st_size
            except OSError:
                warns.append(_Warning('vanished', str(e.dest), 'disappeared during preview'))
                continue
            total += sz
            n += 1
            key = str(e.group_path) if e.group_path is not None else e.arc_prefix
            g = groups.setdefault(key, {'path': key, 'bytes': 0, 'files': 0})
            g['bytes'] += sz
            g['files'] += 1
        directories = sorted(groups.values(), key=lambda l: -l['bytes'])
        result['categories'][name] = {'enabled': True, 'bytes': total, 'files': n, 'directories': directories}
        result['warnings'] += [w.__dict__ for w in warns]
        result['total_bytes'] += total

    if _unprotected_enabled(cats):
        _, warns, lines = _enumerate_unprotected(paths, projects, _unprotected_exclusions(cats))
        total = sum(l['bytes'] for l in lines)
        result['categories']['unprotected'] = {
            'enabled': True, 'bytes': total,
            'files': sum(l['files'] for l in lines), 'directories': lines,
        }
        result['warnings'] += [w.__dict__ for w in warns]
        result['total_bytes'] += total
    else:
        result['categories']['unprotected'] = {'enabled': False, 'bytes': 0, 'files': 0, 'directories': []}

    result['categories']['vault'] = {'status': 'not_available'}
    return result


# ── Partial-archive temp files ───────────────────────────────────────────────
#
# The temp name MUST be unique per run. It used to be a pure function of the
# category set (".{fname}.partial"), so two concurrent creates with the same
# categories targeted the SAME path — measured on this install: the second
# run died with [WinError 32] after writing ~15.6GB into a file the first run
# already had open. Async create (POST /api/backup/create {"async": true})
# makes concurrent runs much likelier, so pid+time+random it is.
#
# A crashed/failed run also used to leave its .partial behind forever (one
# 15.6GB orphan was found in ~/.clayrune/backups). Both writers now unlink
# their own temp on failure, and sweep_stale_partials() clears anything older
# than STALE_PARTIAL_AGE that no live writer can still be touching.

STALE_PARTIAL_AGE = 24 * 60 * 60  # seconds; a live write updates mtime continuously


def _partial_path_for(dest_dir: Path, fname: str) -> Path:
    return dest_dir / f'.{fname}.{os.getpid()}-{uuid.uuid4().hex[:8]}.partial'


def _discard_partial(tmp_path: Path) -> None:
    """Remove a temp archive after a failed write. Best-effort and silent on
    an already-gone file; a failure to clean up must never mask the original
    exception being propagated."""
    try:
        tmp_path.unlink()
    except FileNotFoundError:
        pass
    except OSError as e:
        _log(f"[backup] could not remove partial {tmp_path}: {e}")


def sweep_stale_partials(dest_dir: Path, older_than: float = STALE_PARTIAL_AGE) -> list[dict]:
    """Delete abandoned .partial files in a backup directory, returning what
    was removed (path + bytes) so the caller can report it rather than have
    space silently appear. The age gate is the concurrency guard: a run that
    is still writing touches its temp continuously, so it can never be old
    enough to qualify."""
    removed: list[dict] = []
    if not dest_dir.is_dir():
        return removed
    now = time.time()
    for f in dest_dir.glob('.*.partial'):
        try:
            st = f.stat()
        except OSError:
            continue
        if now - st.st_mtime < older_than:
            continue
        try:
            f.unlink()
        except OSError as e:
            _log(f"[backup] stale partial {f} could not be removed: {e}")
            continue
        removed.append({'path': str(f), 'bytes': st.st_size})
        _log(f"[backup] swept stale partial {f} ({st.st_size} bytes)")
    return removed


# ── Create (spec §6 — POST /api/backup/create) ───────────────────────────────

def _filename_for(cats: dict, unprotected_excl: frozenset) -> str:
    date = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    off = [c for c in DEFAULT_CATEGORIES if not cats.get(c)]
    if unprotected_excl and cats.get('unprotected'):
        off = off + ['unprotected-partial']
    if not off:
        return f'clayrune-{date}-full.crbackup'
    return f"clayrune-{date}-full-minus-{'-'.join(off)}.crbackup"


def _read_and_maybe_reserialize(entry: _Entry) -> bytes:
    raw = entry.dest.read_bytes()
    if not entry.reserialize_json:
        return raw
    # Consistency-without-stopping-the-server (spec §6): parse, then
    # re-serialize, so a concurrent half-write surfaces as a JSONDecodeError
    # here rather than as silently archived garbage. Retry once (the write
    # may have completed a millisecond later) before giving up on this file.
    try:
        obj = json.loads(raw.decode('utf-8'))
    except Exception:
        raw = entry.dest.read_bytes()  # one retry — the write may have finished a millisecond later
        obj = json.loads(raw.decode('utf-8'))  # raises on a second failure — caller records it as unreadable
    # save_project()/write_text() write in TEXT mode, which on Windows
    # translates '\n' -> '\r\n' — every project record on this platform is
    # CRLF. json.dumps always emits bare '\n'; encoding that as-is would
    # silently flip every JSON state file's line endings on its way into the
    # archive — caught by diffing a real restored file against the live one
    # (looked like "every line changed" though the content was identical).
    # Match the newline style the file was already using rather than
    # imposing this platform's default, so a restore reproduces it exactly.
    newline = '\r\n' if b'\r\n' in raw else '\n'
    text = json.dumps(obj, indent=2, ensure_ascii=False)
    if newline != '\n':
        text = text.replace('\n', newline)
    return text.encode('utf-8')


def _archive_entry(zf: zipfile.ZipFile, arcname: str, entry: _Entry,
                   warnings: list) -> tuple[Optional[str], int, bytes]:
    """Write one file into the archive; return (sha256, bytes written, held).

    P29: only a project JSON file is held in memory (it is parsed and
    re-serialised, spec §6). Every other file is streamed, so a file too large
    to hold is archived rather than dropped as a "parse failed" warning. A JSON
    file above ``MAX_JSON_HOLD_BYTES`` cannot be re-parsed either; it is
    streamed as it is and an ``unverified`` warning says so. Raises what the
    read raises, for the caller's skip-and-log handling. For a held file the
    sha256 is None and ``held`` is its bytes: the caller hashes them outside
    its skip-and-log handler, as it did before, so a failure there aborts the
    backup instead of being logged as a skipped file."""
    if entry.reserialize_json and entry.dest.stat().st_size <= _stream.MAX_JSON_HOLD_BYTES:
        data = _read_and_maybe_reserialize(entry)
        zf.writestr(arcname, data)
        return None, len(data), data
    result = _stream.add_file(zf, arcname, entry.dest)
    if entry.reserialize_json:
        warnings.append(_Warning(
            'unverified', str(entry.dest),
            'too large to re-parse; archived as-is without the half-write check'))
    return result[0], result[1], b''


def create_backup(categories: Optional[dict] = None, dest_dir: Optional[Path] = None,
                  label: Optional[str] = None,
                  progress_cb: Optional[Callable[[dict], None]] = None,
                  cancel_cb: Optional[Callable[[], bool]] = None,
                  scheduled: bool = False) -> dict:
    """``scheduled`` stamps ``manifest['scheduled'] = True`` (Phase 4,
    docs/BACKUP_EXPORT_SPEC.md §7) — the marker retention (below) uses to
    tell a scheduled archive from a manual one, so pruning old runs can never
    touch a backup the user made by hand. Everything else about a scheduled
    create is identical to a manual one: same default categories (full,
    everything ON), same vault_status='not_available' (Phase 1 has no vault
    category for a whole-install backup at all, scheduled or not — secrets
    never travel this path regardless of trigger).

    ``progress_cb``, if given, is called after every file is written with
    ``{files_written, total_files, bytes_written, total_bytes, current_file,
    warnings_count}`` — the async job path (mc/blueprints/backup_routes.py)
    passes one so a poller can render a real progress bar; the synchronous
    CLI/test path passes none and behaves exactly as before. A callback
    exception is swallowed, never allowed to abort the write in progress.

    ``cancel_cb``, if given, is polled at the run's phase boundaries and once
    per entry inside the write loop; the first truthy return raises
    BackupCancelled. This is the ONLY safe way to stop a 48GB write — killing
    the worker thread would strand the .partial temp and could leave a
    half-flushed zip, while unwinding through the existing cleanup path
    deletes it. A cancel_cb exception is swallowed like progress_cb's: a
    broken callback must never abort a good write."""
    cats = _normalize_categories(categories)
    if not any(cats.get(c) for c in DEFAULT_CATEGORIES):
        raise BackupError('refusing to create an empty archive — untick fewer categories')

    def _cancelled() -> bool:
        if cancel_cb is None:
            return False
        try:
            return bool(cancel_cb())
        except Exception as e:
            _log(f"[backup] cancel check failed, treating as not-cancelled: {e}")
            return False

    paths = _paths()
    # Validate the destination BEFORE enumerating: the sweep walks the whole
    # memory vault and transcript tree, so a refused path used to cost a full
    # filesystem crawl before erroring out (measured: >120s on this install).
    dest_dir = validate_backup_dest_dir(dest_dir) if dest_dir else paths['backup_dir']
    projects = _iter_registered_projects(paths['data_dir'])
    unprotected_excl = _unprotected_exclusions(cats)

    all_entries: list[_Entry] = []
    warnings: list[_Warning] = []
    for name in ('records', 'artifacts', 'media', 'transcripts'):
        if cats.get(name):
            entries, warns = _ENUMERATORS[name](paths, projects)
            all_entries += entries
            warnings += warns
    if _unprotected_enabled(cats):
        entries, warns, _lines = _enumerate_unprotected(paths, projects, unprotected_excl)
        all_entries += entries
        warnings += warns

    # Enumeration alone runs for minutes on a large install, so honour a
    # cancel that arrived during it rather than starting a write nobody wants.
    if _cancelled():
        raise BackupCancelled('backup cancelled before any file was written')

    dest_dir.mkdir(parents=True, exist_ok=True)
    fname = _filename_for(cats, unprotected_excl)
    if label:
        # P28: a label is a name segment, not a path (it used to carry
        # separators and '..' straight into dest_dir / fname).
        fname = fname.replace('.crbackup', f'-{_slugify(label)}.crbackup')
    final_path = dest_dir / fname
    tmp_path = _partial_path_for(dest_dir, fname)

    # Pre-stat every entry so progress can report bytes_written/total_bytes
    # from the start, rather than only learning the total once the write
    # finishes (spec: Ron's 44.8GB default backup needs an honest percentage,
    # not a bar that jumps to 100% when it's already done). Best-effort: a
    # file that vanishes between this pass and the write pass is caught there
    # anyway (existing FileNotFoundError handling below), just under-counted
    # here.
    total_files = len(all_entries)
    total_bytes = 0
    for e in all_entries:
        try:
            total_bytes += e.dest.stat().st_size
        except OSError:
            pass

    files_manifest: dict[str, dict] = {}
    written = 0
    bytes_written = 0
    try:
        with zipfile.ZipFile(tmp_path, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            for e in all_entries:
                # Between entries, never mid-file: the abort unwinds through
                # the except-BaseException below, which deletes the .partial.
                if _cancelled():
                    raise BackupCancelled(
                        f'backup cancelled after {written} of {total_files} files')
                arcname = f"{e.arc_prefix}/{e.relpath}"
                try:
                    sha, nbytes, held = _archive_entry(zf, arcname, e, warnings)
                except FileNotFoundError:
                    warnings.append(_Warning('vanished', str(e.dest), 'gone before it could be read'))
                    continue
                except (OSError, PermissionError) as exc:
                    # File-by-file, never copytree (spec §6, the `nul` incident):
                    # one locked/unreadable file skips-and-logs, never aborts.
                    warnings.append(_Warning('unreadable', str(e.dest), f'{exc.__class__.__name__}: {exc}'))
                    continue
                except Exception as exc:  # malformed JSON that never recovered on retry
                    warnings.append(_Warning('unreadable', str(e.dest), f'parse failed: {exc}'))
                    continue
                if sha is None:
                    sha = _sha256_bytes(held)
                bytes_written += nbytes
                if progress_cb is not None:
                    try:
                        progress_cb({'files_written': written + 1, 'total_files': total_files,
                                     'bytes_written': bytes_written, 'total_bytes': total_bytes,
                                     'current_file': arcname, 'warnings_count': len(warnings)})
                    except Exception:
                        pass
                files_manifest[arcname] = {
                    'sha256': sha, 'bytes': nbytes,
                    'dest': str(e.dest), 'category': e.category,
                }
                written += 1

            manifest = {
                'format': FORMAT_VERSION,
                'created_at': _now_iso(),
                'clayrune_version': _clayrune_version(),
                'kind': 'full',
                'categories': {
                    'records': bool(cats.get('records')), 'artifacts': bool(cats.get('artifacts')),
                    'media': bool(cats.get('media')), 'transcripts': bool(cats.get('transcripts')),
                    'unprotected': _unprotected_enabled(cats), 'vault': False,
                },
                'scheduled': bool(scheduled),
                'unprotected_excluded_projects': sorted(unprotected_excl),
                'vault_status': 'not_available',
                'contains_secrets': False,
                'projects': [
                    {'id': p['id'], 'project_path': p.get('project_path', ''),
                    'git_remote': (g := _git_info(Path(p.get('project_path', '') or '.')))[0],
                    'git_head': g[1]}
                    for p in projects
                ],
                'files': files_manifest,
                'warnings': [w.__dict__ for w in warnings],
            }
            zf.writestr('manifest.json', json.dumps(manifest, indent=2, ensure_ascii=False))

        os.replace(tmp_path, final_path)  # atomic: a half-written archive never appears as a finished one
    except BaseException:
        # Anything from a disk-full to an interrupt: take the temp file
        # with us rather than leave a multi-GB orphan behind that nobody
        # knows to delete (one 15.6GB one was found in ~/.clayrune/backups).
        _discard_partial(tmp_path)
        raise
    return {'path': str(final_path), 'manifest': manifest, 'files_written': written,
           'warnings': manifest['warnings']}


# ── List ──────────────────────────────────────────────────────────────────────

def list_backups(dest_dir: Optional[Path] = None, sweep_stale: bool = True) -> list[dict]:
    """``sweep_stale`` clears abandoned .partial temps (older than
    STALE_PARTIAL_AGE) from the directory being listed — listing is the one
    call every surface makes, and an orphaned partial is invisible until
    someone notices the missing disk space. Pass False to list without
    touching anything."""
    paths = _paths()
    d = validate_backup_dest_dir(dest_dir) if dest_dir else paths['backup_dir']
    out = []
    if not d.is_dir():
        return out
    if sweep_stale:
        sweep_stale_partials(d)
    for f in sorted(d.glob('*.crbackup')):
        try:
            with zipfile.ZipFile(f) as zf:
                manifest = json.loads(zf.read('manifest.json'))
        except Exception as exc:
            out.append({'path': str(f), 'error': f'unreadable: {exc}'})
            continue
        out.append({
            'path': str(f), 'bytes': f.stat().st_size,
            'created_at': manifest.get('created_at'), 'kind': manifest.get('kind'),
            'format': manifest.get('format'), 'categories': manifest.get('categories'),
            'file_count': len(manifest.get('files', {})),
            'warning_count': len(manifest.get('warnings', [])),
        })
    return sorted(out, key=lambda r: r.get('created_at') or '', reverse=True)


# ── Scheduled auto-backup (Phase 4, spec §7/§4.2) ────────────────────────────
#
# Pure logic only — no threading, no Flask, no notification delivery. The
# daemon loop that calls this (hourly tick, boot catch-up, the concurrency
# guard against an already-running create) lives in
# mc/blueprints/backup_routes.py, same split as _update_check_loop living in
# system_routes.py rather than in a "core" module: this file must stay
# importable without server.py (module docstring), and a background thread
# is an HTTP-process concern the CLI/tests never need.
#
# State persists to ~/.clayrune/backup_schedule_state.json — NOT under
# data/projects/ (DATA_DIR pollution rule, CLAUDE.md) and not a sidecar of
# any project; same directory as the archives and restore points themselves.

_SCHEDULE_INTERVALS = {'daily': 24 * 3600, 'weekly': 7 * 24 * 3600}


def _schedule_state_path() -> Path:
    return clayrune_home() / 'backup_schedule_state.json'


def load_schedule_state() -> dict:
    """``{}`` (never run before) when the file is absent or unreadable — the
    same treat-a-missing-file-as-empty-state pattern as ``_load_schedules``
    above, not an error a scheduled run should ever fail on."""
    try:
        data = json.loads(_schedule_state_path().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        _log(f"[backup] schedule state unreadable, treating as never-run: {e}")
        return {}


def save_schedule_state(state: dict) -> None:
    p = _schedule_state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(p, state, indent=2, ensure_ascii=False)


def _parse_iso(ts: str) -> Optional[datetime]:
    try:
        return datetime.strptime(ts, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except Exception:
        return None


def is_backup_overdue(cadence: Optional[str], last_run_at: Optional[str],
                      now: Optional[datetime] = None) -> bool:
    """True when a scheduled backup is due. 'off'/unset/unknown cadence is
    never due. Never run before => due immediately (the first boot after
    the feature is turned on runs one, per spec §4). A machine that was off
    for days is exactly ONE run overdue, not N — this returns a bool, not a
    count, by construction; the caller runs at most once per check."""
    interval = _SCHEDULE_INTERVALS.get(cadence or '')
    if interval is None:
        return False
    if not last_run_at:
        return True
    last = _parse_iso(last_run_at)
    if last is None:
        return True
    now = now or datetime.now(timezone.utc)
    return (now - last).total_seconds() >= interval


def next_run_at(cadence: Optional[str], last_run_at: Optional[str]) -> Optional[str]:
    """None when there's no cadence, or nothing to count forward from yet —
    the UI shows 'due now' for that case rather than a computed timestamp."""
    interval = _SCHEDULE_INTERVALS.get(cadence or '')
    if interval is None or not last_run_at:
        return None
    last = _parse_iso(last_run_at)
    if last is None:
        return None
    from datetime import timedelta
    return (last + timedelta(seconds=interval)).strftime('%Y-%m-%dT%H:%M:%SZ')


def prune_scheduled_backups(dest_dir: Path, keep: int) -> list[dict]:
    """After a SUCCESSFUL scheduled run, delete older SCHEDULED archives
    beyond ``keep`` (newest kept first) — spec: never a manual backup, never
    a restore point. Restore points live in a wholly separate directory tree
    (~/.clayrune/restore-points/) so they're untouched by construction; manual
    archives are excluded by the ``manifest['scheduled']`` marker this module
    stamps in ``create_backup(scheduled=True)``, not by filename guessing —
    a user free-typing 'scheduled' into a manual label must not make that
    archive deletable. ``keep`` < 1 is treated as 1 (retention must never
    reach zero on its own — spec's own contract floors it at 1)."""
    removed: list[dict] = []
    keep = max(1, keep)
    if not dest_dir.is_dir():
        return removed
    scheduled: list[tuple[str, Path]] = []
    for f in sorted(dest_dir.glob('*.crbackup')):
        try:
            with zipfile.ZipFile(f) as zf:
                manifest = json.loads(zf.read('manifest.json'))
        except Exception as e:
            _log(f"[backup] retention: {f} unreadable, leaving it alone: {e}")
            continue
        if manifest.get('scheduled'):
            scheduled.append((manifest.get('created_at') or '', f))
    scheduled.sort(key=lambda t: t[0], reverse=True)  # newest first
    for _created, f in scheduled[keep:]:
        try:
            size = f.stat().st_size
            f.unlink()
        except OSError as e:
            _log(f"[backup] retention could not remove {f}: {e}")
            continue
        removed.append({'path': str(f), 'bytes': size})
        _log(f"[backup] retention removed scheduled archive {f} ({size} bytes)")
    return removed


# ── Restore (spec §4.7/§4.8/§6 — POST /api/backup/restore) ──────────────────

def _absent_categories(manifest: dict) -> list[str]:
    cats = manifest.get('categories', {})
    return [c for c in ('records', 'artifacts', 'media', 'transcripts', 'unprotected', 'vault')
           if not cats.get(c)]


def announcement_for(manifest: dict) -> str:
    absent = [c for c in _absent_categories(manifest) if c != 'vault']
    vault = manifest.get('vault_status', 'not_available')
    parts = []
    if absent:
        parts.append('This archive has no ' + ' and no '.join(absent) + '.')
    else:
        parts.append('This archive contains every category.')
    parts.append(f'The vault question was answered: {vault}.')
    return ' '.join(parts)


def _remap(dest: Path, dest_root: Optional[Path]) -> Path:
    """Sandbox hook for verification only (never used by the API/CLI's real
    restore path — spec §4.1/§8 explicitly scope Phase 1 to real absolute
    paths). Lets a round-trip test prove restore fidelity into a temp
    directory instead of overwriting the live install."""
    if dest_root is None:
        return dest
    drive, tail = os.path.splitdrive(str(dest))
    tail = tail.lstrip('\\/')
    return dest_root / (drive.rstrip(':') or 'noDrive') / tail


def _validate_records_write(dest: Path, paths: dict, manifest: dict) -> Optional[str]:
    """Refuse any restore write into DATA_DIR whose name isn't a known
    project id or an EXCLUDED_SIDECAR_SUFFIXES sidecar (spec §5) — the tamper
    defense for a hand-edited archive. Returns an error string, or None if OK."""
    try:
        dd = paths['data_dir'].resolve()
        if dest.resolve().parent != dd:
            return None  # not a DATA_DIR write at all
    except OSError:
        return None
    name = dest.name
    known_ids = {p['id'] for p in manifest.get('projects', [])}
    if name.endswith(EXCLUDED_SIDECAR_SUFFIXES) or name.endswith('.jsonl'):
        return None
    if name.endswith('.json') and name[:-5] in known_ids:
        return None
    return f'refused: {name} is not a known project id or sidecar suffix — will not write into DATA_DIR'


def _restore_allowed_roots(paths: dict) -> list[Path]:
    """Where a same-machine restore may write: every location ``_paths()``
    names, plus the project path of each project registered on this machine.
    ``root`` (the install directory, which holds the source tree) is left out;
    its one legitimate file, config.json, is its own ``_paths()`` entry."""
    roots = [v for k, v in paths.items() if k != 'root']
    for proj in _iter_registered_projects(paths['data_dir']):
        pp = proj.get('project_path')
        if pp and isinstance(pp, str):
            roots.append(Path(pp))
    return roots


def restore_backup(archive_path: Path, categories: Optional[list[str]] = None,
                   dest_root: Optional[Path] = None) -> dict:
    archive_path = Path(archive_path)
    paths = _paths()
    with zipfile.ZipFile(archive_path) as zf:
        manifest = json.loads(zf.read('manifest.json'))
        fmt = manifest.get('format', 0)
        if fmt > FORMAT_VERSION:
            raise BackupFormatError(
                'this backup was made by a newer Clayrune — update first')

        available = {c for c in ('records', 'artifacts', 'media', 'transcripts', 'unprotected')
                    if manifest.get('categories', {}).get(c)}
        selected = available if categories is None else (available & set(categories))

        # Stage: verify EVERY selected file's sha256 into memory/temp before
        # any write happens (spec §4.5/§6) — one bad hash aborts pre-write.
        # P27: a member name that could leave its root, or a recorded dest
        # outside every location a backup may write to, fails the whole
        # restore here, before the first read or write. Every member is
        # checked, selected or not: a hostile archive is refused outright.
        allowed_roots = _restore_allowed_roots(paths) if dest_root is None else [Path(dest_root)]
        # A project path named only by a record INSIDE the archive also counts
        # (the records may be the very thing that was lost); reported below.
        from_archive: list[Path] = []
        if dest_root is None:
            from_archive = [p for p in _path_guard.archive_project_paths(manifest, zf.read)
                            if not any(_path_guard.is_within(p, k) and _path_guard.is_within(k, p)
                                       for k in allowed_roots)]
            allowed_roots = allowed_roots + from_archive
        planned: dict[str, Path] = {}
        for arcname, meta in manifest.get('files', {}).items():
            refusal = _path_guard.member_name_refusal(arcname)
            if refusal:
                raise BackupError(f"refused archive member '{arcname}': {refusal}")
            recorded = meta.get('dest')
            if not recorded or not isinstance(recorded, str):
                if meta.get('category') in selected:
                    raise BackupError(f"refused archive member '{arcname}': no destination recorded")
                continue
            dest = _remap(Path(recorded), Path(dest_root) if dest_root else None)
            refusal = _path_guard.dest_refusal(arcname, dest, allowed_roots)
            if refusal:
                hint = ('' if meta.get('category') != 'unprotected' else
                        ' (an unprotected file is restored only under a project path that '
                        'a project record on this machine, or in this archive, names)')
                raise BackupError(f'refused archive member: {refusal}{hint}')
            planned[arcname] = dest

        # P29: hashed in a streaming pass, written in a second one — nothing
        # is held in memory, so a restore needs no more RAM than one chunk.
        staged: list[tuple[str, dict]] = []
        for arcname, meta in manifest.get('files', {}).items():
            if meta.get('category') not in selected:
                continue
            if _stream.sha256_member(zf, arcname) != meta.get('sha256'):
                raise BackupIntegrityError(f'sha256 mismatch for {arcname} — aborting before any write')
            staged.append((arcname, meta))

        report: dict[str, Any] = {
            'archive': str(archive_path),
            'announcement': announcement_for(manifest),
            'absent_categories': _absent_categories(manifest),
            'restored_categories': sorted(selected),
            'project_paths_from_archive': [str(p) for p in from_archive],
            'per_category': {c: {'restored': 0, 'conflicts': 0, 'refused': 0, 'errors': []} for c in selected},
        }

        for arcname, meta in staged:
            cat = meta['category']
            dest = planned[arcname]
            bucket = report['per_category'][cat]

            refusal = _validate_records_write(dest, paths, manifest) if dest_root is None else None
            if refusal:
                bucket['refused'] += 1
                bucket['errors'].append(refusal)
                continue

            if _off_record_repair.is_registry_member(arcname):
                # Union, never copy over: a backup taken before a Forget must
                # not put that conversation back on the record.
                try:
                    added = _off_record_repair.merge_archived_registry(zf.read(arcname), dest)
                    report['off_record_marks_merged'] = len(added)
                    bucket['restored'] += 1
                except (OSError, ValueError) as exc:
                    bucket['errors'].append(f'{dest}: off-the-record registry not merged: {exc}')
                continue

            try:
                if cat == 'unprotected' and dest.exists():
                    if not _stream.member_equals_file(zf, arcname, dest):
                        conflict_path = dest.with_name(dest.name + '.crbak-restored')
                        conflict_path.parent.mkdir(parents=True, exist_ok=True)
                        _stream.copy_member(zf, arcname, conflict_path)
                        bucket['conflicts'] += 1
                        continue  # existing file is kept untouched — see module docstring
                    # byte-identical: nothing to do, but still counts as restored
                dest.parent.mkdir(parents=True, exist_ok=True)
                _stream.copy_member(zf, arcname, dest)
                bucket['restored'] += 1
            except OSError as exc:
                bucket['errors'].append(f'{dest}: {exc}')

        return report


# ═══════════════════════════════════════════════════════════════════════════
# Phase 2 — per-project export/import (spec §4.1/§4.2/§4.4/§8, build order §7)
# ═══════════════════════════════════════════════════════════════════════════
#
# A project export carries only that project's own slice: its record +
# sidecars, its memory vault, AGENT_RULES.md/.mcp.json from project_path, its
# own schedules — NOT global surfaces (characters, ~/.claude/skills, other
# projects' config) the way a full backup does. That is spec §4.1's list,
# verbatim.
#
# The hivemind half of §4.1's "schedules/hivemind references" is deliberately
# NOT implemented here: spec §9 open question 3 leaves "whether hivemind
# archives travel, or only live hiveminds" explicitly unresolved, and
# data/hiveminds/<id>/ has no single project-scoping key that's safe to
# filter on without risking a silent miss. Schedules DO have one
# (`project_id` on each entry in data/schedules.json) and are the one of the
# task's three named collision classes that is genuinely archive content, so
# they're implemented; hivemind export is left for whoever answers §9 Q3.

def _project_or_raise(projects: list[dict], project_id: str) -> dict:
    p = next((x for x in projects if x['id'] == project_id), None)
    if p is None:
        raise BackupError(f"no registered project '{project_id}'")
    return p


def _load_schedules(paths: dict, *, strict: bool = False) -> list[dict]:
    """This machine's schedules. One that cannot be read counts as empty unless
    ``strict``, which raises: for a caller that saves the list back."""
    try:
        data = json.loads(read_text_with_retry(paths['schedules_json']))
        if not isinstance(data, list):
            raise ValueError('not a list')
        return data
    except FileNotFoundError:
        return []
    except Exception as e:
        if strict:
            raise
        _log(f"[backup] schedules.json unreadable, treating as empty: {e}")
        return []


def _save_schedules(paths: dict, schedules: list[dict]) -> None:
    """Written the way the scheduler writes it, whole or not at all: the
    running server reads this file on every timer tick."""
    p = paths['schedules_json']
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(p, schedules, indent=2, ensure_ascii=False)


def _merge_schedules(paths: dict, incoming: list[dict], final_id: str,
                     resolution: str, report: dict) -> None:
    """Merge an archive's schedules into the shared file — never a whole-file
    overwrite. The merged list replaces the file, so a read that failed ends
    here with a warning: taken for "no schedules" it would delete them all."""
    if not incoming:
        return
    try:
        by_id = {s.get('id'): s for s in _load_schedules(paths, strict=True)}
    except (OSError, ValueError) as exc:
        report['warnings'].append(
            f"this machine's schedules.json could not be read ({exc}); it was left as it is "
            f"and {len(incoming)} schedule(s) from the archive were not imported")
        return
    for sched in incoming:
        sid = sched.get('id')
        if sid in by_id and resolution == 'skip':
            report['schedules_skipped'] += 1
            continue
        # imported schedules never arrive live (spec §4.4)
        by_id[sid] = {**sched, 'project_id': final_id, 'enabled': False}
        report['schedules_imported'] += 1
    _save_schedules(paths, list(by_id.values()))


# ── Per-project enumeration (mirrors the full-install enumerators, but
#    scoped to one project id / one project_path instead of every registered
#    project) ───────────────────────────────────────────────────────────────

def _enumerate_project_records(paths: dict, project: dict) -> tuple[list[_Entry], list[_Warning]]:
    entries: list[_Entry] = []
    warnings: list[_Warning] = []
    pid = project['id']
    dd = paths['data_dir']
    if dd.is_dir():
        for f in sorted(dd.iterdir()):
            if not f.is_file() or f.suffix not in ('.json', '.jsonl'):
                continue
            if f.name != f'{pid}.json' and not f.name.startswith(f'{pid}_'):
                continue
            entries.append(_Entry(dest=f, category='records', arc_prefix='records/projects',
                                  relpath=f.name, reserialize_json=(f.suffix == '.json')))
    d = _memory_dir_for(project, paths)
    base = d if d is not None else paths['memory_fallback_dir']
    for f in _memory_files_for(project, paths):
        try:
            rel = f.relative_to(base).as_posix()
        except ValueError:
            rel = f.name
        entries.append(_Entry(dest=f, category='records',
                              arc_prefix=f'records/memory/{pid}', relpath=rel))
    entries += _other_memory_entries(project, paths)
    pp = project.get('project_path', '')
    if pp:
        rules = Path(pp) / 'AGENT_RULES.md'
        if rules.is_file():
            entries.append(_Entry(dest=rules, category='records',
                                  arc_prefix='records/rules', relpath='AGENT_RULES.md'))
        mcp = Path(pp) / '.mcp.json'
        if mcp.is_file():
            entries.append(_Entry(dest=mcp, category='records', arc_prefix='records/mcp_project',
                                  relpath='.mcp.json', reserialize_json=True))
    return entries, warnings


def _enumerate_project_artifacts(paths: dict, project: dict) -> tuple[list[_Entry], list[_Warning]]:
    entries: list[_Entry] = []
    pid = project['id']
    pp = project.get('project_path', '')
    if pp:
        entries += _walk_dir(Path(pp) / 'docs' / '_journal', 'artifacts', f'artifacts/journal/{pid}')
    ws = paths['data_dir'] / pid
    if ws.is_dir():
        entries += _walk_dir(ws, 'artifacts', f'artifacts/workspace/{pid}')
    return entries, []


def _enumerate_project_media(paths: dict, project: dict) -> tuple[list[_Entry], list[_Warning]]:
    """Uploads carry no per-project directory of their own; every stored
    attachment filename is prefixed ``<project_id>_<item_id>_<uuid>`` at
    upload time (project_routes.py), which is the only scoping key available."""
    entries: list[_Entry] = []
    pid = project['id']
    root = paths['uploads_dir']
    if root.is_dir():
        for f in root.iterdir():
            if f.is_file() and f.name.startswith(f'{pid}_'):
                entries.append(_Entry(dest=f, category='media', arc_prefix='media/uploads', relpath=f.name))
    return entries, []


def _enumerate_project_transcripts(paths: dict, project: dict) -> tuple[list[_Entry], list[_Warning]]:
    entries: list[_Entry] = []
    pp = project.get('project_path', '')
    if not pp:
        return entries, []
    for enc in _claude_paths.dir_names(pp):
        root = paths['claude_projects_dir'] / enc
        if not root.is_dir():
            continue
        for f in root.rglob('*.jsonl'):
            if f.is_file():
                rel = f.relative_to(root).as_posix()
                entries.append(_Entry(dest=f, category='transcripts',
                                      arc_prefix=f'transcripts/claude/{enc}', relpath=rel))
    return entries, []


# ── Vault tri-state (spec §4.2) ─────────────────────────────────────────────

def _resolve_vault_choice(vault: Optional[bool], vault_passphrase: Optional[str],
                          unattended: bool) -> str:
    """Returns the vault_status string, or raises BackupError. The question
    starts UNSET (None) and an attended export must answer it explicitly —
    no default is picked in either direction (Ron's ruling, §4.2). An
    unattended run never gets to answer 'true': secret-bearing export is
    attended-only, so it always records 'not_asked'."""
    if unattended:
        if vault is True:
            raise BackupError('vault export is attended-only — refused for this trigger type')
        return 'not_asked'
    if vault is None:
        raise BackupError(
            "the vault question is unanswered — pass vault=True (include, needs a "
            "passphrase) or vault=False (omit); the export refuses to guess (spec §4.2)")
    if vault is True:
        if not vault_passphrase:
            raise BackupError('vault=True requires a passphrase')
        return 'included'
    return 'omitted'


def repo_checklist_for(repo_pointer: dict, mapped_path: Optional[str] = None) -> list[str]:
    """The §4.1 "clone <remote> at <sha> into <mapped path>" checklist — the
    honest story for why the archive never carries the repo itself."""
    target = mapped_path or repo_pointer.get('project_path') or '<project path>'
    if repo_pointer.get('is_git_repo') and repo_pointer.get('git_remote'):
        sha = repo_pointer.get('git_head') or 'HEAD'
        return [
            f"clone {repo_pointer['git_remote']} at {sha} into {target}",
            "the project shows degraded (repo missing) until that path exists",
        ]
    if repo_pointer.get('is_git_repo'):
        return [f"this checkout had no configured remote at export time — "
               f"copy the repo directory manually into {target}"]
    return [f"project_path was not a git repo at export time — "
           f"copy the directory manually into {target}"]


# ── Export ───────────────────────────────────────────────────────────────────

def export_project(project_id: str, *, categories: Optional[dict] = None,
                   vault: Optional[bool] = None, vault_passphrase: Optional[str] = None,
                   dest_dir: Optional[Path] = None, label: Optional[str] = None,
                   unattended: bool = False) -> dict:
    paths = _paths()
    projects = _iter_registered_projects(paths['data_dir'])
    project = _project_or_raise(projects, project_id)
    cats = _normalize_categories(categories)
    if not any(cats.get(c) for c in DEFAULT_CATEGORIES):
        raise BackupError('refusing to create an empty archive — untick fewer categories')

    vault_status = _resolve_vault_choice(vault, vault_passphrase, unattended)

    per_cat_fn: dict[str, Callable] = {
        'records': _enumerate_project_records,
        'artifacts': _enumerate_project_artifacts,
        'media': _enumerate_project_media,
        'transcripts': _enumerate_project_transcripts,
    }
    all_entries: list[_Entry] = []
    warnings: list[_Warning] = []
    for name, fn in per_cat_fn.items():
        if cats.get(name):
            entries, warns = fn(paths, project)
            all_entries += entries
            warnings += warns
    if _unprotected_enabled(cats):
        entries, warns, _lines = _enumerate_unprotected(paths, [project])
        all_entries += entries
        warnings += warns

    schedules = [dict(s) for s in _load_schedules(paths) if s.get('project_id') == project_id]

    pp = project.get('project_path', '') or ''
    remote, head = _git_info(Path(pp) if pp else Path('.'))
    repo_pointer = {
        'project_path': pp, 'git_remote': remote, 'git_head': head,
        'is_git_repo': bool(pp) and _is_git_repo(Path(pp)),
    }

    dest_dir = Path(dest_dir) if dest_dir else paths['backup_dir']
    dest_dir.mkdir(parents=True, exist_ok=True)
    date = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    fname = f'clayrune-project-{project_id}-{date}.crbackup'
    if vault_status == 'included':
        fname = fname.replace('.crbackup', '-SECRETS.crbackup')
    if label:
        # P28: a label is a name segment, not a path (it used to carry
        # separators and '..' straight into dest_dir / fname).
        fname = fname.replace('.crbackup', f'-{_slugify(label)}.crbackup')
    final_path = dest_dir / fname
    tmp_path = _partial_path_for(dest_dir, fname)

    files_manifest: dict[str, dict] = {}
    written = 0
    try:
        with zipfile.ZipFile(tmp_path, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            for e in all_entries:
                arcname = f"{e.arc_prefix}/{e.relpath}"
                try:
                    data = _read_and_maybe_reserialize(e)
                except FileNotFoundError:
                    warnings.append(_Warning('vanished', str(e.dest), 'gone before it could be read'))
                    continue
                except (OSError, PermissionError) as exc:
                    warnings.append(_Warning('unreadable', str(e.dest), f'{exc.__class__.__name__}: {exc}'))
                    continue
                except Exception as exc:
                    warnings.append(_Warning('unreadable', str(e.dest), f'parse failed: {exc}'))
                    continue
                zf.writestr(arcname, data)
                files_manifest[arcname] = {'sha256': _sha256_bytes(data), 'bytes': len(data),
                                           'dest': str(e.dest), 'category': e.category}
                written += 1

            if vault_status == 'included':
                blob = _secrets_store.export_all_for_backup(
                    vault_passphrase or '', consumer='backup-export', scope_filter=project_id)
                zf.writestr('secrets/vault.enc', blob)
                files_manifest['secrets/vault.enc'] = {
                    'sha256': _sha256_bytes(blob), 'bytes': len(blob), 'category': 'vault'}
                written += 1

            manifest = {
                'format': FORMAT_VERSION,
                'created_at': _now_iso(),
                'clayrune_version': _clayrune_version(),
                'kind': 'project',
                'categories': {
                    'records': bool(cats.get('records')), 'artifacts': bool(cats.get('artifacts')),
                    'media': bool(cats.get('media')), 'transcripts': bool(cats.get('transcripts')),
                    'unprotected': _unprotected_enabled(cats), 'vault': vault_status == 'included',
                },
                'vault_status': vault_status,
                'contains_secrets': vault_status == 'included',
                'projects': [{'id': project_id, 'project_path': pp,
                             'git_remote': remote, 'git_head': head}],
                'repo_pointer': repo_pointer,
                'schedules': schedules,
                'files': files_manifest,
                'warnings': [w.__dict__ for w in warnings],
            }
            zf.writestr('manifest.json', json.dumps(manifest, indent=2, ensure_ascii=False))

        os.replace(tmp_path, final_path)
    except BaseException:
        # Anything from a disk-full to an interrupt: take the temp file
        # with us rather than leave a multi-GB orphan behind that nobody
        # knows to delete (one 15.6GB one was found in ~/.clayrune/backups).
        _discard_partial(tmp_path)
        raise
    return {'path': str(final_path), 'manifest': manifest, 'files_written': written,
           'warnings': manifest['warnings'], 'repo_checklist': repo_checklist_for(repo_pointer)}


# ── Import: dry-run collision report (spec §4.4) ────────────────────────────

def import_dry_run(archive_path: Path) -> dict:
    archive_path = Path(archive_path)
    paths = _paths()
    with zipfile.ZipFile(archive_path) as zf:
        manifest = json.loads(zf.read('manifest.json'))
        names = zf.namelist()

    fmt = manifest.get('format', 0)
    if fmt > FORMAT_VERSION:
        raise BackupFormatError('this backup was made by a newer Clayrune — update first')
    if manifest.get('kind') != 'project':
        raise BackupError(
            "import is for project-kind archives (export_project); a full-install "
            "archive restores via restore_backup instead")

    collisions: dict[str, list[dict]] = {'project_id': [], 'character_name': [], 'schedule_id': []}

    for p in manifest.get('projects', []):
        pid = p['id']
        exists = (paths['data_dir'] / f'{pid}.json').exists()
        collisions['project_id'].append({
            'id': pid, 'exists_locally': exists,
            'options': ['skip', 'replace', 'import-as-copy'], 'default': 'skip',
        })

    char_names = sorted({Path(n).name for n in names
                         if n.startswith('records/characters/') and not n.endswith('/')})
    for cname in char_names:
        exists = (paths['claude_agents_dir'] / cname).exists()
        collisions['character_name'].append({
            'name': cname, 'exists_locally': exists,
            'options': ['skip', 'replace'], 'default': 'skip',
            'note': 'byte-identical files silently skip regardless of resolution',
        })

    local_schedule_ids = {s.get('id') for s in _load_schedules(paths)}
    for s in manifest.get('schedules', []):
        sid = s.get('id')
        collisions['schedule_id'].append({
            'id': sid, 'exists_locally': sid in local_schedule_ids,
            'options': ['skip', 'replace'], 'default': 'skip',
            'note': 'imported schedules always arrive disabled, whichever option is picked',
        })

    project_paths = {p['id']: p.get('project_path', '') for p in manifest.get('projects', [])}
    path_ok = {pid: bool(pp) and Path(pp).is_dir() for pid, pp in project_paths.items()}

    return {
        'archive': str(archive_path),
        'announcement': announcement_for(manifest),
        'manifest': manifest,
        'collisions': collisions,
        'repo_checklist': repo_checklist_for(manifest.get('repo_pointer', {})),
        'path_remap_required': {pid: not ok for pid, ok in path_ok.items()},
        'vault_status': manifest.get('vault_status'),
        'contains_secrets': manifest.get('contains_secrets', False),
    }


# ── Import: apply (spec §4.4/§8) ────────────────────────────────────────────

def _safety_copy_before_replace(paths: dict, project_id: str) -> Path:
    """Minimal stand-in for the full restore-point spec §4.4 calls for on
    'replace' — restore points are Phase 3 and don't exist yet. Copies the
    project's json + sidecars into a timestamped folder so a bad 'replace'
    choice is not silently unrecoverable in the meantime. Does NOT copy the
    memory vault (Phase 3's job) — flagged in the caller's report."""
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    dest = paths['backup_dir'] / '_pre_replace' / f'{project_id}-{stamp}'
    dest.mkdir(parents=True, exist_ok=True)
    for f in paths['data_dir'].glob(f'{project_id}*.json'):
        try:
            (dest / f.name).write_bytes(f.read_bytes())
        except OSError as e:
            _log(f"[backup] pre-replace safety copy skipped {f}: {e}")
    return dest


def _remap_import_target(arcname: str, paths: dict, *,
                         old_id: str, new_id: str, new_path: str,
                         new_encoded: str,
                         new_memory_dir: Optional[Path] = None) -> Optional[tuple[Path, Path]]:
    """``(dest, root)`` for an archive member: where it would be written and
    the directory its branch computed it under, which ``dest`` must not leave
    (P27). None if no branch maps the member."""
    parts = arcname.split('/')
    if arcname.startswith('records/projects/'):
        rel = parts[-1]
        if old_id != new_id and rel.startswith(old_id):
            rel = new_id + rel[len(old_id):]
        return paths['data_dir'] / rel, paths['data_dir']
    if arcname.startswith(f'records/memory/{old_id}/'):
        root = new_memory_dir or paths['claude_projects_dir'] / new_encoded / 'memory'
        return root / '/'.join(parts[3:]), root
    if arcname == 'records/rules/AGENT_RULES.md':
        return Path(new_path) / 'AGENT_RULES.md', Path(new_path)
    if arcname == 'records/mcp_project/.mcp.json':
        return Path(new_path) / '.mcp.json', Path(new_path)
    if arcname.startswith(f'artifacts/journal/{old_id}/'):
        root = Path(new_path) / 'docs' / '_journal'
        return root / '/'.join(parts[3:]), root
    if arcname.startswith(f'artifacts/workspace/{old_id}/'):
        root = paths['data_dir'] / new_id
        return root / '/'.join(parts[3:]), root
    if arcname.startswith('media/uploads/'):
        rel = parts[-1]
        if old_id != new_id and rel.startswith(f'{old_id}_'):
            rel = f'{new_id}_' + rel[len(old_id) + 1:]
        return paths['uploads_dir'] / rel, paths['uploads_dir']
    if arcname.startswith('transcripts/claude/') and len(parts) > 3:
        root = paths['claude_projects_dir'] / new_encoded
        return root / '/'.join(parts[3:]), root
    if arcname.startswith(f'unprotected/checkout/{old_id}/') or \
       arcname.startswith(f'unprotected/nongit/{old_id}/'):
        return Path(new_path) / '/'.join(parts[3:]), Path(new_path)
    return None


def _remap_import_dest(arcname: str, paths: dict, *,
                       old_id: str, new_id: str, new_path: str,
                       new_encoded: str,
                       new_memory_dir: Optional[Path] = None) -> Optional[Path]:
    """Recompute a Phase-2 archive member's destination from the NEW id/path
    rather than trusting the manifest's recorded absolute ``dest`` (which is
    only valid for Phase 1's same-machine restore). This is the §8 remap: the
    same relpath, re-rooted under whatever this machine's project_path and
    project id turned out to be.

    Raises BackupError, naming the member, for a member name that could leave
    its root (a '..' segment, a backslash, a drive, a leading slash) or a
    destination that resolves outside the root its branch computed (P27)."""
    refusal = _path_guard.member_name_refusal(arcname)
    if refusal:
        raise BackupError(f"refused archive member '{arcname}': {refusal}")
    target = _remap_import_target(arcname, paths, old_id=old_id, new_id=new_id,
                                  new_path=new_path, new_encoded=new_encoded,
                                  new_memory_dir=new_memory_dir)
    if target is None:
        return None
    dest, root = target
    refusal = _path_guard.dest_refusal(arcname, dest, [root])
    if refusal:
        raise BackupError(f'refused archive member: {refusal}')
    return dest


def import_project(archive_path: Path, *,
                   project_resolution: str = 'skip',
                   schedule_resolution: str = 'skip',
                   new_project_path: Optional[str] = None,
                   vault_passphrase: Optional[str] = None,
                   unattended: bool = False) -> dict:
    if unattended:
        raise BackupError('import is attended-only — refused for this trigger type (spec §6)')
    if project_resolution not in ('skip', 'replace', 'import-as-copy'):
        raise BackupError(f"unknown project_resolution '{project_resolution}'")
    if schedule_resolution not in ('skip', 'replace'):
        raise BackupError(f"unknown schedule_resolution '{schedule_resolution}'")

    archive_path = Path(archive_path)
    paths = _paths()
    with zipfile.ZipFile(archive_path) as zf:
        manifest = json.loads(zf.read('manifest.json'))
        fmt = manifest.get('format', 0)
        if fmt > FORMAT_VERSION:
            raise BackupFormatError('this backup was made by a newer Clayrune — update first')
        if manifest.get('kind') != 'project':
            raise BackupError('import is for project-kind archives only')

        proj_meta = manifest['projects'][0]
        old_id = proj_meta['id']
        old_path = proj_meta.get('project_path', '')
        existing_local = paths['data_dir'] / f'{old_id}.json'

        final_id = old_id
        pre_replace_copy = None
        if existing_local.exists():
            if project_resolution == 'skip':
                return {'status': 'skipped', 'archive': str(archive_path),
                       'reason': f"project '{old_id}' already exists locally"}
            if project_resolution == 'import-as-copy':
                if not new_project_path:
                    raise BackupError(
                        "import-as-copy needs new_project_path — two projects "
                        "cannot share a project_path (it is the memory-vault key, spec §8)")
                n = 2
                final_id = f'{old_id}-imported'
                while (paths['data_dir'] / f'{final_id}.json').exists():
                    final_id = f'{old_id}-imported-{n}'
                    n += 1
            else:  # replace
                pre_replace_copy = str(_safety_copy_before_replace(paths, old_id))

        new_path = new_project_path or old_path
        if not new_path:
            raise BackupError('archive has no project_path recorded and none was supplied')
        path_changed = (new_path != old_path)
        if not Path(new_path).is_dir() and not path_changed:
            raise BackupError(
                f"project_path '{old_path}' does not exist on this machine — "
                f"pass new_project_path to remap it (spec §8)")

        new_encoded = _encode_project_path(new_path)
        if not new_encoded:
            raise BackupError(f"could not encode new_project_path '{new_path}'")
        # Chosen once, before the first write changes what the choice sees.
        new_memory_dir = _claude_paths.memory_dir(paths['claude_projects_dir'], new_path)

        report: dict[str, Any] = {
            'archive': str(archive_path), 'status': 'applied',
            'final_project_id': final_id, 'old_project_id': old_id,
            'old_project_path': old_path, 'new_project_path': new_path,
            'path_remapped': path_changed, 'pre_replace_copy': pre_replace_copy,
            'restored': {'records': 0, 'artifacts': 0, 'media': 0, 'transcripts': 0, 'unprotected': 0},
            'schedules_imported': 0, 'schedules_skipped': 0,
            'vault': {'status': manifest.get('vault_status')},
            'warnings': [],
        }

        # Stage + verify EVERY non-vault file's sha256 before any write, same
        # pre-write-abort discipline as Phase 1's restore_backup.
        # P27: every member's name and destination is checked here, before the
        # first read or write, so one hostile member fails the whole import.
        records_manifest = {'projects': [{'id': final_id}]}
        staged: list[tuple[str, dict, Optional[Path]]] = []
        for arcname, meta in manifest.get('files', {}).items():
            if meta.get('category') == 'vault':
                continue
            dest = _remap_import_dest(arcname, paths,
                                      old_id=old_id, new_id=final_id,
                                      new_path=new_path, new_encoded=new_encoded,
                                      new_memory_dir=new_memory_dir)
            if dest is not None:
                refusal = _validate_records_write(dest, paths, records_manifest)
                if refusal:
                    raise BackupError(f"refused archive member '{arcname}': {refusal}")
            # P29: streamed hash pass here, streamed copy below — no member is held.
            if _stream.sha256_member(zf, arcname) != meta.get('sha256'):
                raise BackupIntegrityError(f'sha256 mismatch for {arcname} — aborting before any write')
            staged.append((arcname, meta, dest))

        for arcname, meta, dest in staged:
            if dest is None:
                report['warnings'].append(f'could not map destination for {arcname} — skipped')
                continue
            try:
                if meta['category'] == 'unprotected' and dest.exists():
                    if not _stream.member_equals_file(zf, arcname, dest):
                        conflict_path = dest.with_name(dest.name + '.crbak-restored')
                        conflict_path.parent.mkdir(parents=True, exist_ok=True)
                        _stream.copy_member(zf, arcname, conflict_path)
                        continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                _stream.copy_member(zf, arcname, dest)
                report['restored'][meta['category']] += 1
            except OSError as exc:
                report['warnings'].append(f'{dest}: {exc}')

        _merge_schedules(paths, manifest.get('schedules', []), final_id, schedule_resolution, report)

        # Vault — decrypt under the caller's passphrase, write through
        # secrets_store so entries land under THIS machine's own master key.
        if manifest.get('contains_secrets'):
            if not vault_passphrase:
                report['vault']['imported'] = None
                report['warnings'].append(
                    'archive contains a vault section but no passphrase was given — vault NOT imported')
            else:
                blob = zf.read('secrets/vault.enc')
                vmeta = manifest.get('files', {}).get('secrets/vault.enc', {})
                if vmeta and _sha256_bytes(blob) != vmeta.get('sha256'):
                    raise BackupIntegrityError('sha256 mismatch for secrets/vault.enc — aborting')
                try:
                    result = _secrets_store.import_all_from_backup(
                        blob, vault_passphrase, consumer='backup-import',
                        rescope=(old_id, final_id) if final_id != old_id else None)
                except _secrets_store.SecretsError as e:
                    # Everything else in this import already committed by the
                    # time decryption can fail (vault runs last, deliberately,
                    # since files/schedules are independently useful even if
                    # the passphrase turns out wrong) — surfaced as a
                    # BackupError so callers don't need to know about the
                    # secrets_store exception hierarchy too.
                    raise BackupError(f'vault import failed: {e}') from e
                report['vault']['imported'] = result['imported']
                report['vault']['skipped'] = result['skipped']

        # Finalize the project record's own id/project_path (its bytes were
        # staged/written above under the possibly-renamed filename already).
        rec_path = paths['data_dir'] / f'{final_id}.json'
        if rec_path.is_file():
            try:
                rec = json.loads(rec_path.read_text(encoding='utf-8'))
                rec['id'] = final_id
                rec['project_path'] = new_path
                write_json_atomic(rec_path, rec, indent=2, ensure_ascii=False)
            except Exception as e:
                report['warnings'].append(f'could not finalize project record {rec_path}: {e}')
        else:
            report['warnings'].append(
                f'no project record was restored at {rec_path} — the "records" category '
                f'may have been excluded from this export')

        report['repo_checklist'] = repo_checklist_for(manifest.get('repo_pointer', {}), new_path)
        return report


# ═══════════════════════════════════════════════════════════════════════════
# Phase 3a — restore points (spec §4.3, build order §7 Phase 3, backend only)
# ═══════════════════════════════════════════════════════════════════════════
#
# A restore point is NOT a project export. Spec §4.3 scopes it narrowly:
# "record + sidecars + memory vault + AGENT_RULES.md" — no .mcp.json, no
# media, no transcripts, no unprotected-files sweep. Cheap and frequent
# (~1-30MB, seconds) is the point; export_project's broader slice is a
# deliberate non-goal here, so this gets its own enumerator rather than
# reusing/trimming _enumerate_project_records.
#
# Stored as a plain directory tree under restore_points_dir, not a .crbackup
# zip — same "not under data/projects/, not the repo" placement as backups
# (spec §2 finding 1), but rollback reads individual files back (the
# MEMORY.md/archive gate below) and retention prunes whole snapshots, both of
# which are directory operations, not zip-member ones.
#
# THE MEMORY-INDEX GATE (spec §4.3, tools/memory-snapshot.py precedent): a
# whole-file MEMORY.md/MEMORY_ARCHIVE.md restore silently reintroduces
# watermarks and superseded state the system already retired. Every restore
# point still snapshots both files (so the option exists at all), but
# rollback() restores topic files unconditionally and only writes the index
# files when the caller passes restore_memory_index=True explicitly. The
# "read the diff first" half of that gate is rollback(..., dry_run=True):
# computes the full report — including a unified diff of both index files —
# without writing anything, so a UI confirm dialog has real content to show
# before the toggle is even reachable.

RETENTION_KEEP = 10


def _slugify(label: Optional[str]) -> str:
    if not label:
        return 'point'
    kept = ''.join(c if (c.isalnum() or c in ('-', '_')) else '-' for c in label.strip())
    return kept.strip('-')[:40] or 'point'


def _registered_ids(paths: dict) -> list[str]:
    return [p['id'] for p in _iter_registered_projects(paths['data_dir'])]


def _restore_point_project_dir(paths: dict, project_id: str, *, require_known: bool = True) -> Path:
    """A project's restore-point directory, refused (BackupError) unless it
    is a direct child of the restore-points root and the project is registered
    or already has points on disk (P28; rules in backup_restore_point_guard)."""
    try:
        return _rp_guard.project_dir(paths['restore_points_dir'], project_id,
                                     lambda: _registered_ids(paths),
                                     require_known=require_known)
    except ValueError as exc:
        raise BackupError(str(exc)) from exc


def _restore_point_dir(paths: dict, project_id: str, snap_id: str) -> Path:
    try:
        return _rp_guard.snap_dir(paths['restore_points_dir'], project_id, snap_id,
                                  lambda: _registered_ids(paths))
    except ValueError as exc:
        raise BackupError(str(exc)) from exc


def _enumerate_restore_point_entries(paths: dict, project: dict) -> tuple[list[_Entry], list[_Warning]]:
    """spec §4.3's list, exactly: the project record + its
    EXCLUDED_SIDECAR_SUFFIXES sidecars, the memory vault (index files
    included, so they exist to diff/restore under the gate above), and
    AGENT_RULES.md. Deliberately narrower than _enumerate_project_records,
    which also carries .mcp.json — not named in §4.3."""
    entries: list[_Entry] = []
    warnings: list[_Warning] = []
    pid = project['id']
    dd = paths['data_dir']
    if dd.is_dir():
        for f in sorted(dd.iterdir()):
            if not f.is_file() or f.suffix not in ('.json', '.jsonl'):
                continue
            if f.name != f'{pid}.json' and not f.name.startswith(f'{pid}_'):
                continue
            entries.append(_Entry(dest=f, category='record', arc_prefix='records',
                                  relpath=f.name, reserialize_json=(f.suffix == '.json')))
    d = _memory_dir_for(project, paths)
    base = d if d is not None else paths['memory_fallback_dir']
    for f in _memory_files_for(project, paths):
        try:
            rel = f.relative_to(base).as_posix()
        except ValueError:
            rel = f.name
        cat = 'memory_index' if f.name in ('MEMORY.md', 'MEMORY_ARCHIVE.md') else 'memory_topic'
        entries.append(_Entry(dest=f, category=cat, arc_prefix='memory', relpath=rel))
    pp = project.get('project_path', '') or ''
    if pp:
        rules = Path(pp) / 'AGENT_RULES.md'
        if rules.is_file():
            entries.append(_Entry(dest=rules, category='rules', arc_prefix='rules',
                                  relpath='AGENT_RULES.md'))
    return entries, warnings


def _create_restore_point_for(project: dict, *, label: Optional[str] = None, pin: bool = False,
                              protect_snap_id: Optional[str] = None) -> dict:
    """Does the actual snapshot for whatever project dict it's handed —
    split out from create_restore_point() so rollback()'s auto-snapshot can
    call it without requiring the project to be a currently REGISTERED one
    (rollback exists partly to recover from a project record that got
    deleted or corrupted; refusing to snapshot 'whatever still exists' right
    before fixing that would defeat the point)."""
    paths = _paths()
    entries, warnings = _enumerate_restore_point_entries(paths, project)

    # Microsecond precision, not _now_iso()'s second precision: two points
    # created in the same second (a rollback's auto-snapshot immediately
    # followed by a manual one, or a test loop) must still sort correctly —
    # snap_id IS the sort key list_restore_points() uses, below.
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    slug = _slugify(label)
    snap_id = f'{stamp}-{slug}'
    root = _restore_point_dir(paths, project['id'], snap_id)
    n = 2
    while root.exists():  # same-second collision — never silently overwrite a prior snapshot
        snap_id = f'{stamp}-{slug}-{n}'
        root = _restore_point_dir(paths, project['id'], snap_id)
        n += 1
    root.mkdir(parents=True)

    files_manifest: dict[str, dict] = {}
    written = 0
    for e in entries:
        try:
            data = _read_and_maybe_reserialize(e)
        except FileNotFoundError:
            warnings.append(_Warning('vanished', str(e.dest), 'gone before it could be read'))
            continue
        except (OSError, PermissionError) as exc:
            # File-by-file, never copytree (spec §6): one locked/unreadable
            # file skips-and-logs, never aborts the whole snapshot.
            warnings.append(_Warning('unreadable', str(e.dest), f'{exc.__class__.__name__}: {exc}'))
            continue
        except Exception as exc:
            warnings.append(_Warning('unreadable', str(e.dest), f'parse failed: {exc}'))
            continue
        dest = root / e.arc_prefix / e.relpath
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        files_manifest[f'{e.arc_prefix}/{e.relpath}'] = {
            'sha256': _sha256_bytes(data), 'bytes': len(data), 'category': e.category}
        written += 1

    pp = project.get('project_path', '') or ''
    remote, head = _git_info(Path(pp)) if pp else (None, None)
    manifest = {
        'snap_id': snap_id, 'label': label or '', 'pinned': bool(pin),
        'created_at': _now_iso(), 'project_id': project['id'], 'project_path': pp,
        'git_remote': remote, 'git_head': head,
        'files': files_manifest, 'warnings': [w.__dict__ for w in warnings],
    }
    write_json_atomic(root / 'manifest.json', manifest, indent=2, ensure_ascii=False)

    pruned = _enforce_retention(project['id'], protect_snap_id=protect_snap_id)
    return {'snap_id': snap_id, 'path': str(root), 'manifest': manifest,
           'files_written': written, 'warnings': manifest['warnings'], 'pruned': pruned}


def create_restore_point(project_id: str, *, label: Optional[str] = None, pin: bool = False) -> dict:
    paths = _paths()
    projects = _iter_registered_projects(paths['data_dir'])
    project = _project_or_raise(projects, project_id)
    return _create_restore_point_for(project, label=label, pin=pin)


def _load_restore_point_manifest(paths: dict, project_id: str, snap_id: str) -> dict:
    root = _restore_point_dir(paths, project_id, snap_id)
    mf = root / 'manifest.json'
    if not mf.is_file():
        raise BackupError(f"no restore point '{snap_id}' for project '{project_id}'")
    return json.loads(mf.read_text(encoding='utf-8'))


def list_restore_points(project_id: str) -> list[dict]:
    paths = _paths()
    d = _restore_point_project_dir(paths, project_id, require_known=False)
    out: list[dict] = []
    if not d.is_dir():
        return out
    for sub in sorted(d.iterdir()):
        mf = sub / 'manifest.json'
        if not mf.is_file():
            continue
        try:
            manifest = json.loads(mf.read_text(encoding='utf-8'))
        except Exception as exc:
            out.append({'snap_id': sub.name, 'error': f'unreadable: {exc}'})
            continue
        out.append({
            'snap_id': manifest.get('snap_id', sub.name), 'label': manifest.get('label', ''),
            'pinned': bool(manifest.get('pinned', False)), 'created_at': manifest.get('created_at'),
            'git_head': manifest.get('git_head'), 'file_count': len(manifest.get('files', {})),
            'bytes': sum(f.get('bytes', 0) for f in manifest.get('files', {}).values()),
            'warning_count': len(manifest.get('warnings', [])),
        })
    # snap_id, not created_at, is the sort key: the stamp prefix is
    # microsecond-precision and fixed-width, so lexicographic order on it IS
    # chronological order, with no same-second ties to break arbitrarily the
    # way created_at (second precision) would have.
    return sorted(out, key=lambda r: r.get('snap_id') or '', reverse=True)


def _enforce_retention(project_id: str, keep: int = RETENTION_KEEP, *,
                       protect_snap_id: Optional[str] = None) -> list[str]:
    """Keep the last N unpinned points; every pinned point is exempt from the
    count entirely (spec §4.3: 'keep the last N=10 per project + any the
    user pins'). list_restore_points() is already newest-first, so the
    excess is simply whatever falls past index `keep`. A rollback's target
    can survive one prune so the undo point and original both remain usable."""
    points = [p for p in list_restore_points(project_id) if 'error' not in p]
    unpinned = [p for p in points if not p.get('pinned')]
    pruned: list[str] = []
    for p in unpinned[keep:]:
        if p['snap_id'] == protect_snap_id:
            continue
        try:
            delete_restore_point(project_id, p['snap_id'])
            pruned.append(p['snap_id'])
        except BackupError as exc:
            _log(f"[backup] retention prune of restore point {project_id}/{p['snap_id']} failed: {exc}")
    return pruned


def label_restore_point(project_id: str, snap_id: str, label: str) -> dict:
    paths = _paths()
    manifest = _load_restore_point_manifest(paths, project_id, snap_id)
    manifest['label'] = label
    root = _restore_point_dir(paths, project_id, snap_id)
    write_json_atomic(root / 'manifest.json', manifest, indent=2, ensure_ascii=False)
    return manifest


def pin_restore_point(project_id: str, snap_id: str, pinned: bool) -> dict:
    paths = _paths()
    manifest = _load_restore_point_manifest(paths, project_id, snap_id)
    manifest['pinned'] = bool(pinned)
    root = _restore_point_dir(paths, project_id, snap_id)
    write_json_atomic(root / 'manifest.json', manifest, indent=2, ensure_ascii=False)
    return manifest


def delete_restore_point(project_id: str, snap_id: str) -> dict:
    paths = _paths()
    root = _restore_point_dir(paths, project_id, snap_id)
    if not (root / 'manifest.json').is_file():
        raise BackupError(f"no restore point '{snap_id}' for project '{project_id}'")
    try:
        shutil.rmtree(root)
    except OSError as exc:
        raise BackupError(f'could not delete restore point {snap_id}: {exc}') from exc
    return {'snap_id': snap_id, 'deleted': True}


def _diff_lines(old: str, new: str, fromfile: str, tofile: str) -> str:
    import difflib
    return ''.join(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile=fromfile, tofile=tofile))


def _memory_index_diff(paths: dict, project: dict, manifest: dict) -> dict:
    """Unified diff for MEMORY.md / MEMORY_ARCHIVE.md, snapshot vs live —
    the 'read the diff' half of the §4.3 unsafe toggle. Always computed
    (both files are small); never written unless rollback() is called with
    restore_memory_index=True."""
    out: dict[str, Any] = {}
    d = _memory_dir_for(project, paths)
    live_base = d if d is not None else paths['memory_fallback_dir']
    root = _restore_point_dir(paths, manifest['project_id'], manifest['snap_id'])
    for name in ('MEMORY.md', 'MEMORY_ARCHIVE.md'):
        snap_meta = manifest.get('files', {}).get(f'memory/{name}')
        if snap_meta is None:
            out[name] = {'in_snapshot': False}
            continue
        snap_path = root / 'memory' / name
        try:
            snap_text = snap_path.read_text(encoding='utf-8')
        except OSError:
            out[name] = {'in_snapshot': True, 'error': 'snapshot file unreadable'}
            continue
        live_path = live_base / name
        live_text = live_path.read_text(encoding='utf-8') if live_path.is_file() else ''
        if snap_text == live_text:
            out[name] = {'in_snapshot': True, 'identical': True, 'diff': ''}
        else:
            out[name] = {'in_snapshot': True, 'identical': False,
                         'diff': _diff_lines(live_text, snap_text, f'live/{name}', f'snapshot/{name}')}
    return out


def _restore_point_dest(paths: dict, project_id: str, project_path: str,
                        arcname: str, category: str) -> Optional[Path]:
    """Resolve a snapshot member's live destination from the CURRENT
    project_path/id, not a path baked into the manifest at snapshot time —
    same-project rollback, not migration, so there is no remap step, but the
    project may still have moved between the snapshot and the rollback."""
    rel = arcname.split('/', 1)[1] if '/' in arcname else arcname
    if category == 'record':
        return paths['data_dir'] / rel
    if category in ('memory_topic', 'memory_index'):
        # Where the reader looks, even if that folder is gone and must be made
        # again. `<id>.md` is the flat fallback file and goes back there.
        d = (None if rel == f'{project_id}.md' else
             _claude_paths.memory_dir(paths['claude_projects_dir'], project_path))
        return (d or paths['memory_fallback_dir']) / rel
    if category == 'rules':
        return (Path(project_path) / 'AGENT_RULES.md') if project_path else None
    return None


def rollback(project_id: str, snap_id: str, *, restore_memory_index: bool = False,
            unattended: bool = False, dry_run: bool = False) -> dict:
    """spec §4.3: reverses the project record, its sidecars, and
    AGENT_RULES.md fully; restores memory topic files but never the index
    files unless explicitly asked; and returns, as STRUCTURED data (not a log
    line), everything it cannot and does not touch — the repo, side effects
    in the world, cross-project/global state. dry_run computes and returns
    the whole report, memory diff included, without writing anything, so a
    confirm dialog has real content before the write path ever runs.
    Attended-only unless dry_run — a preview is read-only and safe for a
    steward cycle to request; committing a rollback is not (spec §6:
    'machinery must not roll back its own history')."""
    if unattended and not dry_run:
        raise BackupError('rollback is attended-only — refused for this trigger type (spec §6)')

    paths = _paths()
    projects = _iter_registered_projects(paths['data_dir'])
    manifest = _load_restore_point_manifest(paths, project_id, snap_id)
    root = _restore_point_dir(paths, project_id, snap_id)

    # Stage + verify EVERY file's sha256 before any write — same pre-write-
    # abort discipline as restore_backup()/import_project().
    staged: list[tuple[str, dict, bytes]] = []
    for arcname, meta in manifest.get('files', {}).items():
        f = root / arcname
        try:
            data = f.read_bytes()
        except OSError as exc:
            raise BackupError(f'restore point file missing or unreadable: {arcname}: {exc}') from exc
        if _sha256_bytes(data) != meta.get('sha256'):
            raise BackupIntegrityError(f'sha256 mismatch for {arcname} — aborting before any write')
        staged.append((arcname, meta, data))

    project_now = next((p for p in projects if p['id'] == project_id), None)
    pp = (project_now or {}).get('project_path') or manifest.get('project_path') or ''
    _remote_now, head_now = _git_info(Path(pp)) if pp else (None, None)
    head_snapshot = manifest.get('git_head')
    memory_diff = _memory_index_diff(paths, project_now or {'id': project_id, 'project_path': pp}, manifest)

    cannot_reverse = [
        {'kind': 'repo', 'changed': bool(pp) and head_now != head_snapshot,
         'detail': (f"repo was at {head_snapshot or 'unknown'} when this restore point was taken, "
                   f"is now at {head_now or 'unknown'} — rollback does not touch git")},
        {'kind': 'side_effects', 'changed': None,
         'detail': 'Sent emails, social posts, API calls, fired schedules, dispensed secrets, '
                  'and files written outside the project are not undone.'},
        {'kind': 'global_state', 'changed': None,
         'detail': 'Global skills, characters, config.json, and other projects a hivemind '
                  'touched are not restored.'},
        {'kind': 'memory_index', 'changed': any(v.get('identical') is False for v in memory_diff.values()),
         'restored': bool(restore_memory_index), 'diff': memory_diff,
         'detail': ('MEMORY.md and MEMORY_ARCHIVE.md are snapshotted but restored only when '
                   'restore_memory_index=True is passed explicitly — read the diff first.')},
    ]

    report: dict[str, Any] = {
        'project_id': project_id, 'snap_id': snap_id, 'dry_run': dry_run,
        'restore_memory_index': bool(restore_memory_index),
        'cannot_reverse': cannot_reverse,
        'restored': {'record': 0, 'memory_topic': 0, 'memory_index': 0, 'rules': 0},
        'refused': [], 'errors': [],
    }
    if dry_run:
        report['would_restore'] = sorted({
            m['category'] for _a, m, _d in staged
            if m['category'] != 'memory_index' or restore_memory_index})
        return report

    pre_rollback = _create_restore_point_for(
        {'id': project_id, 'project_path': pp}, label=f'pre-rollback-{snap_id}',
        protect_snap_id=snap_id)
    report['pre_rollback_snapshot'] = pre_rollback['snap_id']

    known_ids_manifest = {'projects': [{'id': project_id}]}
    for arcname, meta, data in staged:
        cat = meta['category']
        if cat == 'memory_index' and not restore_memory_index:
            continue
        dest = _restore_point_dest(paths, project_id, pp, arcname, cat)
        if dest is None:
            report['errors'].append(f'could not resolve destination for {arcname}')
            continue
        if cat == 'record':
            refusal = _validate_records_write(dest, paths, known_ids_manifest)
            if refusal:
                report['refused'].append(refusal)
                continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            report['restored'][cat] += 1
        except OSError as exc:
            report['errors'].append(f'{dest}: {exc}')

    return report
