"""Project CRUD endpoints — blueprint 1.11 (MODERNIZATION_PLAN.md).

Moved VERBATIM from server.py (app-to-bp route-decorator swap; CONFIG reads
rewritten to state.CONFIG — the 1.7/1.9 precedent). 32 routes (plan table
said 48 — that count included /api/project-prefixed routes that belong to
OTHER families feature-wise and either moved with them already (mcp-enabled
1.4, distiller 1.5, terminal/status 1.8, scribe-stats + memory/search 1.9)
or stay for 1.12 dispatch (the 11 agent/* routes, transcript, reconstruct,
search-chats, conversations, plans)):

  • the project-record CRUD core: /api/projects, POST+DELETE
    /api/project/<id>, generate_summary, import
  • backlog CRUD ×5 (+ _append_note_to_backlog_item, its only caller)
  • github ×4 + code-sync ×5 glue (project-record mutations over the
    github_sync / project_sync modules — imported directly, top-level
    modules, the 1.3 precedent; their register() wiring stays in server.py)
  • attachments upload/delete + /api/attachments/<name> + /api/serve-image
    (+ the upload-quota helpers, shimmed back for agent_upload_image)
  • rules ×4 (project AGENT_RULES.md + shared SHARED_RULES.md editor CRUD)
  • memory editor-CRUD trio (pure file read/write over _get_memory_path —
    per the 1.9 scoping call; it does NOT touch the locked managed-region
    writers, which stay in server.py untouched)
  • /api/projects/order + /api/grid-layout (projects-grid layout)
  • _project_live_agent (single caller is /api/projects) and
    _log_agent_activity (pure project-record activity_log writer; the ~25
    dispatch/github call sites resolve the server.py inbound shim)

load_projects() carries the LOAD-BEARING sidecar suffix-exclusion
(EXCLUDED_SIDECAR_SUFFIXES) — see CLAUDE.md "LOAD-BEARING RULE — DATA_DIR
pollution" and tests/test_load_projects_sidecar_exclusions.py (which reads
both names through the server.py shims).
"""

import difflib
import json
import mimetypes
import os
import re
import subprocess
import threading
import uuid
# Bound directly, not reached through the `threading` module object: the
# project-record store must keep working when a test monkeypatches
# `project_routes.threading` to stub Thread (tests/test_project_routes.py).
from threading import RLock as _RLock, local as _thread_local
from pathlib import Path
from typing import Any, Callable

from flask import Blueprint, abort, jsonify, request, send_file

from mc import locations
import mc.agent_runtime as _agent_runtime
from mc import agent_log_file, agent_mail_deletion, project_deletion
from mc import engine_selection
from mc import job_view
from mc import project_ledger as _ledger
from mc import provider_preferences
from mc import state
from mc.human_only_gate import human_only
from mc.inline_safety import send_untrusted_file
from mc import backlog_proposals as _backlog_proposals
from mc import backlog_views
from mc.ui_field_validation import validate_project_fields, validate_backlog_fields
from mc.delegation_delivery import DeliveryStore
from mc.atomic_json import write_json_atomic
from mc.project_mutate import Unchanged, mutate_project
from mc.project_record_path import is_plain_project_id, project_record_path
from mc.project_safety_settings import refuse_agent_safety_write
from mc import steward_role_writes as _role_writes
from mc.project_routing_guard import require_human_routing_write
from mc import lead_checkin_settings
from mc import social_release_digest
from mc import project_colors, project_main_agent_default
from mc import memory_index_guard as _index_guard
from mc.project_publish_gate import require_human_publish
from mc.core import _atomic_write_text, _log, file_type, now_iso, path_is_within, record_backlog_status_change, time_ago
from mc.state import (
    _backlog_sync_lock,
    agent_sessions,
    terminal_lock,
    terminal_sessions,
)

import mc.github_sync as _gh_sync
import mc.project_sync as _proj_sync
from steward import core as _steward_core

# Cross-blueprint import (the 1.4/1.5 _resolve_project_path_or_400 precedent):
# delete_project kills this project's terminal sessions via the terminal
# family's killer. Called at request time only — terminal_routes is wired by
# server.py long before the first request.
from mc.blueprints.terminal_routes import _kill_terminal_session
# Same precedent: reused by _refuse_project_path_in_install_dir (below) to
# tell a human's Settings save from an agent's POST — same structural signal
# character_routes.py's _refuse_if_agent_caller already uses.
from mc.blueprints.workflow_routes import _is_agent_caller

bp = Blueprint('project_routes', __name__)

# ── wired by server.py (see wire()) ──────────────────────────────────────────
DATA_DIR: Path = None  # type: ignore[assignment]
_DATA_ROOT: Path = None  # type: ignore[assignment]
UPLOADS_DIR: Path = None  # type: ignore[assignment]
PROJECTS_BASE: Path = None  # type: ignore[assignment]
SHARED_RULES_PATH: Path = None  # type: ignore[assignment]
_APP_DIR: Path = None  # type: ignore[assignment]
_get_memory_path: Callable[[dict], Path] = None  # type: ignore[assignment]
_resolve_claude: Callable[[], str] = None  # type: ignore[assignment]
get_manager: Callable[[str], Any] = None  # type: ignore[assignment]
_unregister_process: Callable[[int], None] = None  # type: ignore[assignment]
_POPEN_FLAGS: int = 0
_STARTUPINFO: Any = None
_runtime_lifecycle_service: Any = None


def wire(*, data_dir, data_root, uploads_dir, projects_base,
         shared_rules_path, get_memory_path_fn, resolve_claude_fn,
         get_manager_fn, unregister_process_fn, popen_flags, startupinfo,
         app_dir=None, runtime_lifecycle_service=None):
    """Late-bind the path constants (they stay in server.py — many families
    still read them there) and the cross-family fns: _get_memory_path is
    shared with the Scribe/condense machinery, _resolve_claude + the Popen
    consts + get_manager + _unregister_process are dispatch family (1.12).

    app_dir defaults to data_root (matches _resolve_dirs()'s pre-existing
    fallback for the callers that don't pass it explicitly) so
    _refuse_project_path_in_install_dir always has a usable value."""
    global DATA_DIR, _DATA_ROOT, UPLOADS_DIR, PROJECTS_BASE, SHARED_RULES_PATH
    global _get_memory_path, _resolve_claude, get_manager, _unregister_process
    global _POPEN_FLAGS, _STARTUPINFO, _APP_DIR, _runtime_lifecycle_service
    DATA_DIR = data_dir
    _DATA_ROOT = data_root
    UPLOADS_DIR = uploads_dir
    PROJECTS_BASE = projects_base
    SHARED_RULES_PATH = shared_rules_path
    _APP_DIR = app_dir if app_dir is not None else data_root
    _get_memory_path = get_memory_path_fn
    _resolve_claude = resolve_claude_fn
    get_manager = get_manager_fn
    _unregister_process = unregister_process_fn
    _POPEN_FLAGS = popen_flags
    _STARTUPINFO = startupinfo
    _runtime_lifecycle_service = runtime_lifecycle_service


# ── Project-record store (load/save/list + attachment decoration) ────────────

_ATTACHMENT_RUNTIME_FIELDS = ('_present',)


def _decorate_attachments(project):
    """Decorate backlog-item attachments with runtime presence flags.

    Each attachment gets `_present: bool` based on whether its stored file
    still exists on disk. Lets the SPA skip <img> requests for orphaned
    records instead of generating console-error noise on 404. The flag is
    stripped before save (see save_project) so it never pollutes the JSON.
    """
    if not isinstance(project, dict):
        return project
    for item in project.get('backlog', []) or []:
        for att in item.get('attachments', []) or []:
            try:
                att['_present'] = (UPLOADS_DIR / att.get('stored_name', '')).is_file()
            except Exception:
                att['_present'] = False
    return project


# ── Lost-update guard for the shared project record ─────────────────────────
#
# THE BUG THIS EXISTS FOR (traced 2026-09-22, Desk plan step 0).
# `data/projects/<id>.json` is ONE document holding every subsystem's state —
# backlog, social queue, activity log, roster, settings. Forty-five call sites
# across ten modules mutate it as load_project() -> mutate -> save_project(),
# and NONE of them held a lock across that pair. The server runs
# `threaded=True` (server.py:2951/2993), so two requests genuinely interleave:
#
#   T0  writer B: p_b = load_project()          # queue == [a, b]
#   T1  writer A: p_a = load_project()          # queue == [a, b]
#   T2  writer A: queue.insert(0, new); save()  # disk queue == [new, a, b]
#   T3  writer B: p_b['activity_log'] = ...; save()   # disk queue == [a, b]
#
# `new` is gone. Both requests returned 200. Nothing logged. There is no
# DELETE route and no pruning for `social_queue` (verified by grep), so this
# whole-record overwrite is the only way an item can leave the file.
#
# The widest window in the tree is `generate_project_summary` (load at :648,
# provider CLI call, save at :717) — seconds to a minute of exposure. The
# highest-frequency one is `_log_agent_activity`, which fires on every agent
# event. Neither is "the" culprit; every unlocked writer is.
#
# THE FIX. Serializing save_project alone would not help — the stale read
# already happened. So save_project re-reads the record under a per-project
# lock and performs a three-way reconcile against the ID SETS the calling
# thread saw at load time:
#
#   on disk, not in my copy, NOT in my baseline -> another writer ADDED it
#                                                  while I held a stale copy
#                                                  -> restore it (and log)
#   on disk, not in my copy, IS in my baseline  -> I deleted it -> honour that
#
# The baseline is id-sets only, never a record copy: the record reaches
# megabytes and a per-load deepcopy is the cost the standing "don't cache
# load_project" position was recorded against.
#
# Tracked collections are the key-addressable, append-heavy ones where a lost
# insert is silent data loss, mapped to the field that identifies a row.
# `roster` is keyed on `character`, not `id` — a re-hire revives the existing
# row rather than appending a second one (apply_roster_hires). `activity_log`
# is excluded on purpose: no ids, capped at 20, lossy by design.
_MERGE_TRACKED_COLLECTIONS = {
    'social_queue': 'id',
    'backlog': 'id',
    'roster': 'character',
}

# Derived-for-display keys computed on the way out (load_projects /
# api_projects). They are recomputed on every read and must never reach the
# file, where they would go stale and be believed. Same contract as
# _ATTACHMENT_RUNTIME_FIELDS.
_DERIVED_RUNTIME_KEYS = (
    'social_pending_count',
    'backlog_open_count',
    'backlog_proposed_count',
    'backlog_done_count',
    'backlog_total_count',
    'backlog_next_text',
    'last_updated_relative',
    'live_agent',
)

_project_write_locks = {}
_project_write_locks_guard = _RLock()


def _record_path(project_id, suffix=''):
    """The record path for a plain project id, or None (MC-1179 P54).

    The only place in this module an id becomes a path; see
    mc/project_record_path.py. None means "no such project".
    """
    return project_record_path(DATA_DIR, project_id, suffix)
# Bumped on every save, under that project's write lock. See _record_fingerprint.
_project_write_seq = {}
# Per-thread {project_id: {collection: frozenset(ids)}} as of this thread's
# last load_project(). Flask spawns a thread per request, so a baseline never
# outlives the request that took it.
_load_baselines = _thread_local()


def _project_write_lock(project_id):
    """The write lock for one project record. Cheap to call."""
    with _project_write_locks_guard:
        lk = _project_write_locks.get(project_id)
        if lk is None:
            lk = _RLock()
            _project_write_locks[project_id] = lk
        return lk


def _collection_ids(record, collection, key):
    """The set of row keys in `record[collection]`, or None when the caller is
    not carrying that collection at all.

    None and set() are deliberately different answers: an ABSENT key means "I
    never loaded this", an EMPTY list means "I emptied it".
    """
    items = record.get(collection) if isinstance(record, dict) else None
    if not isinstance(items, list):
        return None
    return {it.get(key) for it in items if isinstance(it, dict)}


def _record_fingerprint(project_id):
    """(in-process write count, mtime_ns, size) — "has anyone written since?".

    Measured on this box: 4.9 us, against 11.1 ms to parse mission_control's
    2.31 MB record. That ratio is the whole reason save_project can afford a
    read-back at all — an unchanged fingerprint means nobody wrote since this
    thread loaded, so there is nothing to reconcile and the parse is skipped.

    The write counter leads because mtime alone is not sufficient on Windows:
    file times update at the system timer granularity (~15 ms), so two saves
    inside one tick that happen to produce the same byte count would look
    identical and the reconcile would be skipped on a record that really did
    change. Every racing writer in the bug this guards is a thread of ONE
    process, so an in-process counter closes that hole exactly. mtime+size
    stays for the cross-process case (the restart overlap spawns a second
    server that writes these same files).
    """
    path = _record_path(project_id)
    if path is None:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (_project_write_seq.get(project_id, 0), st.st_mtime_ns, st.st_size)


def _record_load_baseline(project_id, record, fingerprint=None):
    """Remember what this thread saw, so save_project can tell an item another
    writer ADDED from one this caller DELETED."""
    store = getattr(_load_baselines, 'by_project', None)
    if store is None:
        store = {}
        _load_baselines.by_project = store
    if record is None:
        store.pop(project_id, None)
        return
    store[project_id] = {
        'fingerprint': fingerprint,
        'ledger_backlog_heads': _ledger.backlog_heads(record),
        'collections': {c: _collection_ids(record, c, key)
                        for c, key in _MERGE_TRACKED_COLLECTIONS.items()},
    }


def _read_record_raw(project_id):
    """The on-disk record with no decoration, or None if absent/unparseable."""
    filepath = _record_path(project_id)
    if filepath is None or not filepath.exists():
        return None
    try:
        raw = json.loads(filepath.read_text(encoding='utf-8'))
    except Exception as exc:
        _log(f"[projects] reading record {filepath.name} failed: {exc}", flush=True)
        return None
    return raw if isinstance(raw, dict) else None


def _reconcile_concurrent_additions(project_id, data, disk):
    """Fold back items another writer added while `data` was stale.

    Mutates `data` in place. Returns the number of items restored. Loud by
    design: a rescue means a lost update really happened, and the only reason
    this class of bug survived is that it never said anything.
    """
    baseline = ((getattr(_load_baselines, 'by_project', None) or {})
                .get(project_id) or {}).get('collections')
    restored = 0
    for coll, key in _MERGE_TRACKED_COLLECTIONS.items():
        disk_items = disk.get(coll)
        if not isinstance(disk_items, list) or not disk_items:
            continue
        mine = data.get(coll)
        if not isinstance(mine, list):
            # The caller is not carrying this collection (e.g. api_projects
            # pops `social_queue` off the dicts it trims). Absent is not empty:
            # writing that record back would erase the whole collection.
            data[coll] = list(disk_items)
            _log(f"[projects] {project_id}: save without `{coll}` loaded — kept "
                 f"the {len(disk_items)} item(s) already on disk", flush=True)
            restored += len(disk_items)
            continue
        mine_ids = {it.get(key) for it in mine if isinstance(it, dict)}
        base_ids = baseline.get(coll) if baseline else None
        rescued = [it for it in disk_items
                   if isinstance(it, dict)
                   and it.get(key) not in mine_ids
                   and not (base_ids is not None and it.get(key) in base_ids)]
        if rescued:
            # Every writer of these lists inserts at index 0, so prepending
            # keeps the newest-first order both copies already assume.
            data[coll] = rescued + list(mine)
            _log(f"[projects] LOST UPDATE AVERTED on {project_id}: a concurrent "
                 f"writer added {len(rescued)} `{coll}` item(s) "
                 f"({', '.join(str(it.get(key)) for it in rescued[:5])}) after "
                 f"this caller loaded the record; restored instead of overwritten",
                 flush=True)
            restored += len(rescued)
    return restored


def load_project(project_id):
    """The project record, or None when there isn't a usable one.

    A corrupt record returns None rather than raising (MC-946). The file is
    written by save_project, which used to truncate-then-write, so a kill
    mid-write left JSON that no longer parses — and this function's bare
    json.loads turned that into a 500 on every route that touches the
    project. None is what a missing record already returns, so every caller
    already handles it; a 500 nobody handles is strictly worse than a
    project that reads as absent while the error sits in the log.
    """
    filepath = _record_path(project_id)
    if filepath is None:
        return None
    if not filepath.exists():
        _record_load_baseline(project_id, None)
        return None
    # Read the fingerprint FIRST: if it were taken after the parse, a write
    # landing in between would be stamped as "already seen" and the reconcile
    # in save_project would skip the very overwrite it exists to catch.
    fingerprint = _record_fingerprint(project_id)
    try:
        raw = json.loads(filepath.read_text(encoding='utf-8'))
    except Exception as e:
        _log(f"[projects] CORRUPT RECORD {filepath.name}: {e} — reporting the "
             f"project as absent; the file is NOT rewritten", level='error')
        _record_load_baseline(project_id, None)
        return None
    # Taken BEFORE decoration/mutation: this is what the caller is about to
    # start editing, and save_project needs it to tell an add from a delete.
    _record_load_baseline(project_id, raw, fingerprint)
    return _decorate_attachments(raw)


def save_project(project_id, data):
    filepath = _record_path(project_id)
    if filepath is None:
        return  # refused id (logged): nothing to write, nothing to raise
    # Strip runtime-only attachment fields (e.g. `_present`) before persisting
    # so they never leak into the JSON. See _decorate_attachments.
    if isinstance(data, dict):
        for item in data.get('backlog', []) or []:
            for att in item.get('attachments', []) or []:
                for k in _ATTACHMENT_RUNTIME_FIELDS:
                    att.pop(k, None)
        for k in _DERIVED_RUNTIME_KEYS:
            data.pop(k, None)
    # The whole read-back-reconcile-write runs under the project's write lock,
    # so two savers cannot both read the pre-state and both write over it.
    # See the "Lost-update guard" block above for the race and the rule.
    with _project_write_lock(project_id):
        if isinstance(data, dict):
            base = ((getattr(_load_baselines, 'by_project', None) or {})
                    .get(project_id) or {})
            seen = base.get('fingerprint')
            base_colls = base.get('collections')
            now_fp = _record_fingerprint(project_id)
            # Read the disk copy back only when it can actually matter:
            #   * the file changed since this thread read it (another writer
            #     landed — the lost-update case), or
            #   * this thread never read it at all (no baseline — e.g. a dict
            #     from load_projects(), which api_projects strips), or
            #   * this caller dropped a collection it DID load (absent is not
            #     empty; writing that back would erase it).
            # Otherwise nothing can have been added and the 11 ms parse of a
            # multi-MB record is pure waste on the common uncontended save.
            dropped = base_colls is not None and any(
                base_colls.get(c) is not None and not isinstance(data.get(c), list)
                for c in _MERGE_TRACKED_COLLECTIONS)
            if now_fp is not None and (seen is None or now_fp != seen or dropped):
                disk = _read_record_raw(project_id)
                if disk is not None:
                    try:
                        _reconcile_concurrent_additions(project_id, data, disk)
                    except Exception as e:
                        # Never let the guard block a write — a reconcile
                        # failure must degrade to the old behaviour, not to no
                        # save at all.
                        _log(f"[projects] reconcile failed for {project_id}: {e}",
                             flush=True)
        # Atomic (MC-946): this record reaches megabytes and is written by both
        # processes during the restart overlap. A truncated one makes the whole
        # project vanish from the dashboard — load_projects skips what it cannot
        # parse — so it must never be observable half-written.
        with project_colors.on_create(project_id, data, is_new=not filepath.exists(), load_projects=load_projects):
            write_json_atomic(filepath, data, indent=2, ensure_ascii=False)
        if isinstance(data, dict):
            _ledger.observe_backlog(project_id, data, (base or {}).get('ledger_backlog_heads', {}))
        _project_write_seq[project_id] = _project_write_seq.get(project_id, 0) + 1
        # The record this thread just wrote is now its baseline: a second
        # save in the same request must not re-rescue what it deliberately
        # removed a moment ago.
        _record_load_baseline(project_id, data, _record_fingerprint(project_id))


# LOAD-BEARING: every per-project sidecar file MUST be listed here, OR be
# moved outside DATA_DIR entirely. A stray non-project JSON here 500s
# _get_active_restart_blockers and the restart endpoints. See CLAUDE.md
# "LOAD-BEARING RULE — DATA_DIR pollution" and the parametric regression
# test at tests/test_load_projects_sidecar_exclusions.py (Seat 4 v2 Cond 6
# closure — single source of truth, parametric + next-sidecar canary).
EXCLUDED_SIDECAR_SUFFIXES = (
    '_agent_log.json',
    '_scribe_stats.json',
    '_router_stats.json',
    '_skill_stats.json',           # Phase 4 Distiller — D9 closure
    '_skill_stats_summary.json',   # Phase 4 Distiller cache — D3 closure
    '_topics.json',                # Topics Digest cache (topics_routes)
    '_topic_state.json',           # Topics Digest per-topic done/archived state
    # signal cold-archive `*_skill_stats_archive.jsonl` is excluded by its
    # .jsonl extension (never matches the *.json glob) — not listed because
    # the exclusion test enforces every entry here is glob-matchable.
)

# Closed backlog statuses. Everything else — open, in_progress, blocked, and any
# status a future version adds — counts as live work. Defined as the CLOSED set
# rather than an open-set whitelist, so a status nobody thought about shows up
# by default instead of disappearing — which is exactly how in_progress items
# went missing from both the tile count and the backlog tab.
_BACKLOG_CLOSED = ('done', 'wontdo')


def load_projects():
    projects = []
    for f in DATA_DIR.glob('*.json'):
        if f.name.endswith(EXCLUDED_SIDECAR_SUFFIXES):
            continue
        try:
            p = json.loads(f.read_text(encoding='utf-8'))
            if not isinstance(p, dict):
                continue
            p.setdefault('status', 'unknown')
            p.setdefault('blocked', False)
            p.setdefault('activity_log', [])
            p.setdefault('current_task', '')
            p.setdefault('next_action', '')
            p.setdefault('domain', 'general')
            p.setdefault('blocked_reason', None)
            p.setdefault('backlog', [])
            p.setdefault('social_queue', [])
            # Derived here, NOT in the /api/projects route, because it is not
            # that route's number — /api/desk/overview sums it across projects
            # (desk_routes.py) and read 0 for every project for as long as it
            # existed, because load_projects() never set the key. Any caller of
            # load_projects() is entitled to the count; stripped again on save
            # by _DERIVED_RUNTIME_KEYS so it cannot go stale in the file.
            p['social_pending_count'] = sum(
                1 for i in (p.get('social_queue') or [])
                if isinstance(i, dict) and i.get('status') == 'pending')
            p.setdefault('project_path', '')
            # Phase 4 Distiller per-project defaults (v2.1 §11 — I5 closure).
            # Mirrors the current_task / next_action precedent. Written through
            # on first session-end touch or first Settings-modal open via save_project.
            p.setdefault('distiller_mode', 'proposed')
            p.setdefault('distiller_min_recurrence', 3)
            p.setdefault('distiller_max_topics_per_session', 3)
            p.setdefault('distiller_max_preferences_per_session', 3)
            p.setdefault('distiller_max_explorations_per_session', 3)
            p.setdefault('distiller_min_turns', 5)
            p.setdefault('distiller_skip_errors', True)
            # Beacon staleness cadence (hours). 0 = no cadence expectation →
            # never flagged `stale` (avoids flooding the digest with
            # legitimately-dormant projects). Set >0 on projects you expect
            # regular activity from (e.g. scheduled scanners).
            p.setdefault('beacon_cadence_hours', 0)
            # Durable per-CONVERSATION pins: a list of Claude session ids
            # (claude_session_id) for the individual chats the user pinned —
            # chat-level, NOT a whole-project flag. Keyed on claude_session_id
            # because that's the conversation identity that survives MC's
            # internal session-id churn on revival, so a pin persists across
            # restarts; stored server-side (not per-browser localStorage) so it
            # is identical on every interface. A project is treated as "pinned"
            # in the chat list iff this list is non-empty. Distinct from the
            # modal-collapse `unpinned` pref and the status-based asking/stuck
            # sort tier — both unrelated uses of the word "pin".
            if not isinstance(p.get('pinned_conversations'), list):
                p['pinned_conversations'] = []
            # Deliberate roster membership (DRAG_TO_HIRE_SPEC.md §3.1) — a
            # field on the existing record, never a sidecar, so it needs no
            # EXCLUDED_SIDECAR_SUFFIXES entry. Absent means empty, same as
            # every other list default here.
            if not isinstance(p.get('roster'), list):
                p['roster'] = []
            _decorate_attachments(p)
            projects.append(p)
        except Exception as e:
            # Skipping is right — one bad record must not 500 the whole
            # dashboard — but it means the project silently DISAPPEARS, so
            # say so at error level with the filename (MC-946).
            _log(f"[projects] CORRUPT RECORD {f.name}: {e} — this project is "
                 f"MISSING from the dashboard until it is repaired", level='error')
    # Two stable sorts, applied least-significant first: most-recently-updated
    # within a display_order group, then display_order. (There used to be a
    # third sort ahead of these on the composite key — dead work, since both
    # sorts below overwrite its ordering entirely.)
    projects.sort(key=lambda p: p.get('last_updated', '1970-01-01T00:00:00Z'), reverse=True)
    projects.sort(key=lambda p: p.get('display_order', 9999))
    return projects


# NOT CACHED, deliberately. An mtime-keyed cache was measured and declined:
# read+parse of all 53 project files is 24.4 ms of the endpoint's ~28 ms, but
# /api/projects is a 30-second poll, so the saving is ~0.08% of a core — while
# every caller here receives a MUTABLE dict and several mutate it in place
# (api_projects alone writes live_agent, the relative timestamps, and pops
# `backlog`). A cache would have to hand out deep copies to stay correct, and
# deep-copying 5 MB of nested dicts in Python costs more than json.loads does in
# C. If this ever becomes hot, the fix is to stop re-reading the 2.2 MB
# mission_control.json — 892 backlog items, 856 of them `done` — not to cache
# around it.


def _project_live_agent(project_id):
    """Server-authoritative live-agent state for a project, from the in-memory
    agent_sessions map (the source of truth — fresh for ALL projects, every
    poll).

    The client's per-project agentHistory is only refreshed when that
    project's modal is open, so for a closed project computeLiveStatus()
    falls back to a stale errored session and mislabels an actively-running
    project as "Error/stuck" with no live presence. Surfacing this on the
    regularly-polled /api/projects lets friendlyStatus() trust server truth
    instead. Returns {'state', 'task'} or None.

    Priority: asking (needs the user) > working (a turn is running) > idle
    (process alive between turns). Housekeeping/incognito sessions are
    excluded so the public indicator respects incognito gating.

    `reason` distinguishes the asking sub-state ('plan' = awaiting plan
    approval, 'question' = awaiting an answer, else None) so the client can
    label a CLOSED project's attention item correctly without its
    lazily-refreshed agentStatusCache (which is only fresh for projects
    whose modal this client has open — the same staleness this helper exists
    to defeat).
    """
    best, best_rank = None, -1
    # A turn outranks a background job; a job outranks a quiet process.
    rank = {'idle': 0, 'working': 2, 'asking': 3}
    for s in list(agent_sessions.values()):
        if s.get('project_id') != project_id:
            continue
        if s.get('housekeeping') or s.get('incognito'):
            continue
        st = s.get('status')
        job = job_view.running_label(s.get('session_id', '')) if st != 'running' else ''
        if st not in ('running', 'idle') and not job:
            continue
        reason = None
        if s.get('waiting_for_plan_approval'):
            state, reason = 'asking', 'plan'   # turn done, awaiting approval
        elif s.get('waiting_for_question'):
            state, reason = 'asking', 'question'  # awaiting an answer
        elif st == 'running':
            state = 'working'  # a turn is actively running
        else:
            state = 'idle'     # process alive, between turns, not waiting
        job = job if state == 'idle' else ''
        order = 1 if job else rank[state]
        if order > best_rank:
            best_rank = order
            best = {'state': 'working' if job else state, 'reason': reason,
                    'task': (s.get('task') or '').strip()[:80]}
            if job:
                best['job'] = job
    return best


def _log_agent_activity(project_id, msg, bump_updated=True):
    """Add an entry to the project's activity_log.

    bump_updated: when True (default) also refresh `last_updated`, which drives
    the recency sort in both the desktop list and the mobile chat list. Pass
    False for background machinery (e.g. GitHub auto-sync) that should be
    *logged* without floating the project to the top of the recency sort.
    """
    def _apply(p):
        log = p.setdefault('activity_log', [])
        log.insert(0, {'ts': now_iso(), 'msg': msg})
        p['activity_log'] = log[:20]
        if bump_updated:
            p['last_updated'] = now_iso()
        return True

    # Applied to the record re-read under the project lock (MC-1179 P55): this
    # runs on every agent event and must not carry a stale copy of the backlog.
    mutate_project(project_id, _apply)


# ── Project endpoints ────────────────────────────────────────────────────────

@bp.route('/api/projects')
def api_projects():
    projects = load_projects()
    for p in projects:
        p['last_updated_relative'] = time_ago(p.get('last_updated'))
        p['live_agent'] = _project_live_agent(p.get('id'))
        for entry in p.get('activity_log', []):
            entry['ts_relative'] = time_ago(entry.get('ts'))
        # The backlog is not in this payload at all — only a summary of it.
        #
        # An earlier pass trimmed note/attachment BODIES to counts, which helped
        # but left the item bodies themselves: measured 2026-08-06, `backlog`
        # was 748.7 KB of a 789 KB response (91.3%), 438 KB of it from
        # mission_control's 892 items (856 already `done`). The dashboard list
        # reads exactly three things out of all that — the open count, the done
        # count, and the first open item's text. ~60 bytes of information, on
        # boot and again every 30 s, per open tab, forever.
        #
        # Everything that renders item BODIES already lazy-loads them per
        # project from /api/project/<id>/backlog: the project modal on open
        # (modal-manager.js), and the cross-project view on open
        # (cross-backlog.js). So the full array has no reader here.
        # (load_projects() returns fresh per-request dicts, so mutating is safe.)
        backlog = p.get('backlog') or []
        # "Open" means NOT CLOSED, not literally status=='open'. The PATCH route
        # accepts in_progress and blocked (they're in the documented API), so an
        # item moved to either used to vanish from the tile count AND from the
        # backlog tab — the work list silently lost the items being worked on.
        # A proposal (an agent's add awaiting a person) is listed but is not work:
        # outside the open count and the next-action line.
        open_items = [i for i in backlog if i.get('status') not in _BACKLOG_CLOSED
                      and not _backlog_proposals.is_proposed(i)]
        p['backlog_open_count'] = len(open_items)
        p['backlog_proposed_count'] = sum(1 for i in backlog
                                          if _backlog_proposals.is_proposed(i))
        p['backlog_done_count'] = sum(1 for i in backlog
                                      if i.get('status') in _BACKLOG_CLOSED)
        p['backlog_total_count'] = len(backlog)
        # Same source the tile's next-action line used: the FIRST open item, in
        # stored order. Sliced generously — the client truncates for display.
        p['backlog_next_text'] = ((open_items[0].get('text') or '')[:200]
                                  if open_items else '')
        p.pop('backlog', None)
        # Same trim, same reason, for the social queue — the Social tab
        # lazy-loads full bodies from GET .../social/queue on modal open.
        # The count itself is set by load_projects(), so every caller gets it,
        # not just this route.
        p.pop('social_queue', None)
    return jsonify(projects)


def _refuse_project_path_in_install_dir(candidate_path: str, previous_path):
    """None if `candidate_path` is fine; else a (jsonify(...), status) tuple to
    return straight from the route.

    Blocks a project's workspace from being the running Clayrune install's own
    source tree (or anywhere under it) — see the CLAUDE.md UPDATES-MUST-NEVER-
    BE-BLOCKED task and `allow_project_in_install_dir`'s docstring in
    server.py's config defaults. Root-caused 2026-09-14 (Amit): nothing ever
    stopped `project_path` from pointing there, an agent dispatched against
    that project did real feature work, and Settings -> Update Clayrune came
    up permanently "Blocked: local changes" with no self-service way out for
    someone who doesn't use git.

    Two escape hatches, both required so this box (and any other legitimate
    source-checkout dev install) keeps working:
      1. `allow_project_in_install_dir` config — explicit, off by default.
      2. Grandfathering: a path a project ALREADY had before this guard
         existed is not a new assignment, so re-saving unrelated fields (name,
         description, ...) on that project must not suddenly start failing.
    Only a genuinely NEW assignment of the install dir (a fresh project, or an
    existing one whose path is CHANGING to land there) is refused.
    """
    if not candidate_path or _APP_DIR is None:
        return None
    if not path_is_within(candidate_path, _APP_DIR):
        return None
    if str(previous_path or '').strip() == candidate_path:
        return None  # grandfathered — this project already pointed here
    if bool(state.CONFIG.get('allow_project_in_install_dir')):
        return None
    return jsonify({
        'error': (f'"{candidate_path}" is the Clayrune install directory (or inside it) — '
                  'a project workspace can\'t point at the app\'s own source, or an agent '
                  'dispatched against it will edit Clayrune itself. If this really is your '
                  'own source checkout you want to develop Clayrune with, turn on '
                  '"allow_project_in_install_dir" in Settings first.'),
    }), 400


@bp.route('/api/project/<project_id>', methods=['POST'])
@provider_preferences.serialized_write
@_role_writes.project_write
def update_project(project_id):
    data = request.get_json()
    if not data:
        return jsonify({'error': 'no data'}), 400

    refusal = refuse_agent_safety_write(data)
    if refusal is not None:
        return refusal

    error = validate_project_fields(project_id, {})
    if error:
        return jsonify({'error': error}), 400

    filepath = _record_path(project_id)
    if filepath is None:
        return jsonify({'error': 'project not found'}), 404
    is_new = not filepath.exists()
    refusal = require_human_routing_write(data, is_new=is_new)
    if refusal is not None:
        return refusal
    error = validate_project_fields(project_id, data)
    if error:
        return jsonify({'error': error}), 400
    routing_data = data.copy()  # keep original fields and proof for the creation race
    data.pop('passcode', None)  # request proof must never become project data

    # ── Pick an automatic workspace path, then create it after validation.
    auto_workspace = None
    if is_new:
        provided_path = (data.get('project_path') or '').strip()
        if not provided_path:
            base = locations.projects_folder(state.CONFIG.get('auto_workspace_base'))
            try:
                candidate = base / project_id
                n = 1
                while candidate.exists():
                    candidate = base / f'{project_id}_{n}'
                    n += 1
                auto_workspace = candidate
                data['project_path'] = str(candidate)
            except Exception as e:
                return jsonify({'error': f'could not create workspace folder: {e}'}), 500

    def _apply(existing, *, check_install_path=True):
        if not isinstance(existing, dict):
            return Unchanged((jsonify({'error': 'project record is unreadable'}), 409))
        changes = data.copy()
        existing.setdefault('backlog', [])
        if 'provider_overrides' in changes:
            try:
                changes['provider_overrides'] = provider_preferences.patch_preferences(
                    existing, changes['provider_overrides'], project=True)
            except ValueError as exc:
                return Unchanged((jsonify({'error': str(exc)}), 400))
            changes['provider_preferences_version'] = provider_preferences.SCHEMA_VERSION
        if (isinstance(existing.get('provider_overrides'), dict) or 'provider_overrides' in changes) and any(
                key in changes for key in ('agent_model', 'agent_effort')):
            return Unchanged((jsonify({'error': 'Use provider_overrides for project engine preferences'}), 409))

        # ── Refuse a workspace inside the running install's own source tree.
        if check_install_path:
            install_dir_refusal = _refuse_project_path_in_install_dir(
                (changes.get('project_path') or '').strip(), existing.get('project_path'))
            if install_dir_refusal:
                return Unchanged(install_dir_refusal)

        # ── Prevent two projects from sharing the same folder.
        candidate_path = (changes.get('project_path') or '').strip()
        if candidate_path:
            try:
                resolved = str(Path(candidate_path).resolve()).lower() if os.name == 'nt' else str(Path(candidate_path).resolve())
            except Exception as e:
                _log(f"[project] resolving workspace path failed: {e}")
                resolved = candidate_path
            for pf in DATA_DIR.glob('*.json'):
                if pf.stem == project_id or pf.name.endswith(EXCLUDED_SIDECAR_SUFFIXES):
                    continue
                try:
                    with open(pf, encoding='utf-8') as f:
                        other = json.load(f)
                    op = (other.get('project_path') or '').strip()
                    if not op:
                        continue
                    other_resolved = str(Path(op).resolve()).lower() if os.name == 'nt' else str(Path(op).resolve())
                    if other_resolved == resolved:
                        name = other.get('name') or pf.stem
                        return Unchanged((jsonify({'error': f'Path already used by project "{name}". Each project needs its own folder.'}), 409))
                except Exception as e:
                    _log(f"[project] checking workspace record {pf.name} failed: {e}")
                    continue

        # ── A hand-set backlog key must stay unique and well-formed.
        # It is the visible half of every item handle (MC-01), so a duplicate would
        # make one key name two items in different projects — the single property
        # the prefix exists to provide. Validated here rather than on the backlog
        # routes because this is the only path that can set it by hand.
        if 'backlog_key' in changes:
            key = re.sub(r'[^A-Za-z0-9]', '', str(changes.get('backlog_key') or '')).upper()
            if not key:
                # Blank means "give it back to the deriver" — cheaper than a
                # separate reset action, and _ensure_backlog_numbers re-stamps.
                changes.pop('backlog_key', None)
                existing.pop('backlog_key', None)
            elif not key[0].isalpha() or len(key) > 8:
                return Unchanged((jsonify({'error': 'Backlog key must start with a letter and '
                                         'be at most 8 letters/digits.'}), 400))
            elif key in _taken_backlog_keys(project_id):
                return Unchanged((jsonify({'error': f'Backlog key "{key}" is already used by '
                                                    'another project.'}), 409))
            else:
                changes['backlog_key'] = key

        # ── The project's default agent type (docs/AGENT_TYPES_DESIGN.md §4).
        # Shape-checked only: whether the character still EXISTS is deliberately
        # not verified here. A character can be deleted long after this is set, so
        # a check at write time would prove nothing at read time — dispatch resolves
        # it best-effort and logs a miss instead. Blank clears it.
        if 'default_character' in changes:
            dc = str(changes.get('default_character') or '').strip()
            if not dc:
                changes.pop('default_character', None)
                existing.pop('default_character', None)
            else:
                scope, _, cname = dc.partition(':')
                if scope.strip().lower() not in ('project', 'global') or not cname.strip():
                    return Unchanged((jsonify({'error': 'default_character must look like '
                                             '"project:name" or "global:name"'}), 400))
                changes['default_character'] = f'{scope.strip().lower()}:{cname.strip()}'

        if 'provider_overrides' in changes:
            try:
                provider_preferences.backup_legacy_preferences(existing, identity=project_id, project=True)
            except OSError as exc:
                return Unchanged((jsonify({'error': f'Could not back up engine preferences: {exc}'}), 500))
        if 'provider' in changes:
            provider = changes['provider']
            if not isinstance(provider, str):
                return Unchanged((jsonify({'error': 'Provider must be a string'}), 400))
            provider = provider.strip().lower()
            if provider:
                try:
                    engine_selection.resolve_provider({}, override=provider)
                except engine_selection.EngineSelectionError as exc:
                    return Unchanged((jsonify({'error': str(exc)}), 400))
            changes['provider'] = provider

        if lead_checkin_settings.KEYS.intersection(changes):
            try:
                lead_checkin_settings.validate(existing, changes)
            except ValueError as exc:
                return Unchanged((jsonify({'error': str(exc)}), 400))

        for k, v in changes.items():
            if k not in ('log_msg', 'backlog'):
                existing[k] = v

        existing['last_updated'] = now_iso()

        if 'log_msg' in changes:
            log = existing.setdefault('activity_log', [])
            log.insert(0, {'ts': existing['last_updated'], 'msg': changes['log_msg']})
            existing['activity_log'] = log[:20]

        return True

    if not is_new:
        result = mutate_project(project_id, _apply)
        if result is None:
            return jsonify({'error': 'project record is unreadable'}), 409
        return jsonify({'ok': True, 'id': project_id}) if result is True else result

    existing = {'id': project_id}
    # A create body with no `default_character` gets Claydo (if installed) as
    # its main agent; set on the record, not `data`, so the lost-race branch
    # below can never overwrite an existing project's choice.
    project_main_agent_default.seed(existing, data)
    result = _apply(existing)
    if isinstance(result, Unchanged):
        return result.result

    # Hold the delete/recreate guard until the new record and generation land.
    with get_manager(project_id).lock, agent_log_file.process_lock(
            filepath.with_name(f'{project_id}_agent_log.json')):
        if filepath.exists():
            # A creation exception must not authorize an existing-record edit.
            refusal = require_human_routing_write(routing_data, is_new=False)
            if refusal is not None:
                return refusal
            if auto_workspace is not None:
                data.pop('project_path', None)
            # The candidate already passed the install-dir guard as a new
            # assignment, without relying on a grandfathered path.
            result = mutate_project(project_id, lambda current: _apply(current, check_install_path=False))
            if result is None:
                return jsonify({'error': 'project record is unreadable'}), 409
            return jsonify({'ok': True, 'id': project_id}) if result is True else result

        if auto_workspace is not None:
            try:
                auto_workspace.mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                return jsonify({'error': f'could not create workspace folder: {exc}'}), 500
        save_project(project_id, existing)
        DeliveryStore(Path(DATA_DIR).parent / 'delegation_delivery.sqlite3').recreate_project(project_id)
        if _runtime_lifecycle_service is not None:
            _runtime_lifecycle_service.recreate_project(project_id)

    # Install the steward reversibility fence's PreToolUse hook on every NEW
    # project with a real path (2026-09-14, UNATTENDED_AGENT_PERMISSIONS_AUDIT
    # §7) — without this, the next project Ron adds starts with zero coverage
    # for its schedules/workflow steps/dispatched agents/hivemind workers,
    # reopening the exact gap §4 closed for existing projects. Steward itself
    # stays OFF for the project (install_fence_to_project only ever writes the
    # hook; it never enables steward or a schedule) — the hook self-gates on
    # trigger_type/the [Steward cycle] marker either way (fence.py), so this is
    # inert until the project actually dispatches something unattended.
    # Idempotent, merges into (never clobbers) an existing .claude/settings.json,
    # and refuses rather than guesses on an unparseable one — install_fence_to_project's
    # own contract. Best-effort: a failure here must never fail project creation.
    new_path = existing.get('project_path', '')
    if new_path and Path(new_path).is_dir():
        try:
            _steward_core.install_fence_to_project(new_path)
        except Exception as e:
            _log(f"[project] fence auto-install for new project {project_id} failed: {e}")

    return jsonify({'ok': True, 'id': project_id})


@bp.route('/api/project/<project_id>/conversation-pin', methods=['POST'])
def set_conversation_pin(project_id):
    """Pin / unpin a SINGLE conversation within a project — chat-level, not the
    whole project.

    Keys on the Claude session id (`conversation_id` == claude_session_id), the
    stable conversation identity that survives MC's internal session-id churn on
    revival, so the pin persists across restarts; stored in the project JSON so
    it is identical on every interface. Deliberately does NOT touch
    `last_updated`: pinning is a view preference, not activity.

    Body: {"session_id": "<mc_session_id>", "conversation_id": "<claude_session_id>",
    "pinned": true|false}. For a LIVE session pass session_id and the server
    resolves the authoritative claude_session_id itself (the client's cached copy
    can lag, esp. Mode B); conversation_id is the fallback for closed/historical
    chats. Omit "pinned" to toggle.
    """
    filepath = _record_path(project_id)
    if filepath is None or not filepath.exists():
        return jsonify({'error': 'project not found'}), 404
    body = request.get_json(silent=True) or {}
    csid = (body.get('conversation_id') or '').strip()
    # Server-authoritative resolution for a live session beats the client's
    # (possibly stale) cached claude_session_id.
    sid = (body.get('session_id') or '').strip()
    if sid:
        s = agent_sessions.get(sid)
        if s and s.get('project_id') == project_id and s.get('claude_session_id'):
            csid = s['claude_session_id']
    if not csid:
        return jsonify({'error': 'no resolvable conversation id (chat has no saved session yet)'}), 400

    def _apply(existing):
        pinned = existing.get('pinned_conversations')
        if not isinstance(pinned, list):
            pinned = []
        is_pinned = csid in pinned
        want = bool(body['pinned']) if 'pinned' in body else (not is_pinned)
        if want and not is_pinned:
            pinned.append(csid)
        elif not want and is_pinned:
            pinned = [c for c in pinned if c != csid]
        existing['pinned_conversations'] = pinned
        return pinned

    # The toggle is decided on the record re-read under the project lock, so a
    # second pin or any other writer between our read and write is not undone.
    pinned = mutate_project(project_id, _apply)
    if pinned is None:
        return jsonify({'error': 'project not found'}), 404
    return jsonify({'ok': True, 'pinned_conversations': pinned, 'pinned': csid in pinned})


@bp.route('/api/project/<project_id>/generate_summary', methods=['POST'])
def generate_project_summary(project_id):
    """Use the selected provider to generate an emoji and one-line summary."""
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404

    body = request.get_json(silent=True) or {}
    overwrite_emoji = bool(body.get('overwrite_emoji'))

    name = p.get('name') or project_id
    description = (p.get('description') or '').strip()
    domain = p.get('domain') or 'general'
    activity = p.get('activity_log', [])[:5]
    activity_str = '\n'.join(f"- {a.get('msg', '')}" for a in activity if a.get('msg'))

    prompt = (
        "You are generating a project profile for a dashboard. "
        "Return ONLY a JSON object (no markdown, no code fences, no other text) "
        "with exactly two fields:\n"
        '- "emoji": a single emoji character that matches the project theme\n'
        '- "summary": one short sentence (12-20 words) describing what the project is about\n\n'
        f"Project name: {name}\n"
        f"Description: {description or '(none)'}\n"
        f"Domain: {domain}\n"
        f"Recent activity:\n{activity_str or '(no activity yet)'}\n\n"
        'Example: {"emoji":"\u26bd","summary":"Tracks soccer match results and ranks teams across league tables."}'
    )

    # Profile generation follows the project's selected provider through one
    # toolless transform seam. Feature code never builds a provider CLI command.
    resolved = engine_selection.resolve_engine(
        state.CONFIG, p,
        provider_override=body.get('provider') or '',
        model_override=body.get('model') if 'model' in body else None,
        legacy_default='claude',
    )
    try:
        model = (resolved.model if 'model' in body else provider_preferences.background_model(
            state.CONFIG, resolved.provider, 'condense_model', default='haiku'))
        content = _agent_runtime.run_text_transform(
            resolved.provider, prompt=prompt, model=model,
            effort=str(body.get('effort') or '').strip(),
            cwd=p.get('project_path') or str(Path.home()),
        ).strip()
        # Strip optional ```json fences if the model added them despite instructions
        if content.startswith('```'):
            lines = content.splitlines()
            if lines and lines[0].startswith('```'):
                lines = lines[1:]
            if lines and lines[-1].strip() == '```':
                lines = lines[:-1]
            content = '\n'.join(lines).strip()
        data = json.loads(content)
    except (json.JSONDecodeError, KeyError, AttributeError, TypeError, ValueError) as e:
        return jsonify({'error': f'could not parse model output: {e}'}), 500
    except TimeoutError as e:
        # Master answered a timed-out model call with 504; keep that contract.
        return jsonify({'error': f'model call timed out: {e}'}), 504
    except Exception as e:
        return jsonify({'error': str(e)}), 500

    emoji = (data.get('emoji') or '').strip()
    summary = (data.get('summary') or '').strip()

    # The model call is done; apply its result to the record as it is NOW, not
    # to the copy loaded before the call (MC-1179 P55). The lock is taken only
    # here, never across the call.
    def _apply(fresh):
        if emoji and (overwrite_emoji or not fresh.get('emoji')):
            fresh['emoji'] = emoji
        if summary:
            fresh['summary'] = summary
        fresh['last_updated'] = now_iso()
        return {'emoji': fresh.get('emoji', ''), 'summary': fresh.get('summary', '')}

    applied = mutate_project(project_id, _apply)
    if applied is None:
        return jsonify({'error': 'project not found'}), 404
    return jsonify({'ok': True, **applied})


@bp.route('/api/project/<project_id>', methods=['DELETE'])
@human_only('delete a project')
@_role_writes.project_delete
def delete_project(project_id):
    filepath = _record_path(project_id)
    if filepath is None or not filepath.exists():
        return jsonify({'error': 'not found'}), 404

    project_id = project_deletion.canonical_id(filepath)
    log = filepath.with_name(f'{project_id}_agent_log.json')

    def revoke():
        agent_mail_deletion.revoke_project(project_id)
        DeliveryStore(Path(DATA_DIR).parent / 'delegation_delivery.sqlite3').revoke_project(project_id)
        if _runtime_lifecycle_service is not None:
            _runtime_lifecycle_service.revoke_project(project_id)

    with (get_manager(project_id).lock, _project_write_lock(project_id),
          agent_log_file.process_lock(log)):
        if not filepath.exists():
            return jsonify({'error': 'not found'}), 404
        p = load_project(project_id) or {}
        attachments = [UPLOADS_DIR / att['stored_name']
                       for item in p.get('backlog', []) for att in item.get('attachments', [])]
        chats = [(sid, session) for sid, session in list(agent_sessions.items())
                 if project_deletion.belongs_to(filepath, session['project_id'])]
        with terminal_lock:
            terminals = [sid for sid, session in terminal_sessions.items()
                         if project_deletion.belongs_to(filepath, session['project_id'])]
        try:
            project_deletion.delete_files(filepath, log, attachments, revoke,
                                          [session for _, session in chats])
        except agent_mail_deletion.DeletionRefused as exc:
            return jsonify({'error': 'agent_mail_revocation_failed', 'reason': exc.reason}), 503
        except OSError as exc:
            _log(f'[project-delete] {project_id}: {exc}')
            return jsonify({'error': 'Project files could not be removed. Retry the deletion.'}), 503
        for sid, session in chats:
            if session['status'] == 'running' and session.get('proc'):
                try:
                    session['proc'].kill()
                except Exception as exc:
                    _log(f'[project-delete] could not stop chat {sid}: {exc}')
                _unregister_process(session['proc'].pid)
            agent_sessions.pop(sid, None)
        try:  # closes a bind that raced the first pass; the intent is durable on failure
            agent_mail_deletion.revoke_project(project_id)
        except agent_mail_deletion.DeletionRefused as exc:
            _log(f'[project-delete] mail recheck for {project_id} failed: {exc.reason}')
        with terminal_lock:
            for sid in terminals:
                session = terminal_sessions.pop(sid, None)
                if session and session['status'] == 'running':
                    _kill_terminal_session(session)
    return jsonify({'ok': True})


# ── Backlog item keys (MC-01) + relations ────────────────────────────────────
#
# Items carry an 8-char uuid slice as `id` — stable, but unspeakable: nobody
# says "see 4b7738a1" out loud, so there was no way for a human OR an agent to
# point one item at another. The human handle is a JIRA-style key: a short
# per-project prefix, a dash, and a sequential number — `MC-01`, `MC-02`.
#
# The prefix matters more than it looks. A bare `#12` is ambiguous the moment
# two projects are on screen together, which the cross-project backlog view
# does by default. `MC-12` names exactly one item on the whole machine, so it
# survives being pasted into a chat, an email, or another project's item.
#
# Numbering is backfilled lazily rather than migrated: every project file is
# untracked user data, so a migration script would have to be run per install
# and would silently skip anyone who never ran it. `_ensure_backlog_numbers`
# is idempotent and cheap, and runs on the paths that can observe a missing
# number (full GET, and add).

# Stored direction -> (label on the source item, label on the target item).
# Only ONE direction is ever persisted; the frontend renders the inverse from
# the full list. A half-written pair is therefore not representable.
BACKLOG_LINK_TYPES = {
    'blocked_by':   ('Blocked by',    'Blocks'),
    'duplicate_of': ('Duplicate of',  'Duplicated by'),
    'continues':    ('Continues',     'Continued by'),
    'relates_to':   ('Relates to',    'Relates to'),
}

# Numbers are zero-padded to this width, so a young backlog reads MC-01 rather
# than MC-1 and a column of keys lines up. Past 99 they simply get wider
# (MC-100) — truncating would collide two items on one key.
BACKLOG_NUM_PAD = 2

# A key looks like PREFIX-NUMBER. The prefix is letters/digits only so it can
# never contain the separator or a character that needs escaping in a URL.
_BACKLOG_KEY_RE = re.compile(r'^([A-Za-z][A-Za-z0-9]{0,7})-0*(\d+)$')


def _derive_backlog_key(name, taken=()):
    """Pick a short prefix for a project: initials if it reads as several words,
    otherwise the leading letters. 'Mission Control' -> MC, 'clayrune_website'
    -> CW, 'MarketReplay' -> MR, 'engulfing-analyst' -> EA.

    `taken` is the set of prefixes already in use. Two projects sharing one
    prefix would make MC-12 mean two different items, which is the entire
    property the prefix exists to provide — so a collision widens the key
    rather than being tolerated.
    """
    raw = str(name or '').strip()
    # Split on separators AND on camelCase humps, so MarketReplay reads as two
    # words rather than one long token.
    words = [w for w in re.split(r'[^A-Za-z0-9]+', raw) if w]
    parts = []
    for w in words:
        parts.extend(re.findall(r'[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+', w) or [w])
    parts = [p for p in parts if p]

    if len(parts) >= 2:
        base = ''.join(p[0] for p in parts[:3]).upper()
    elif parts:
        base = parts[0][:3].upper()
    else:
        base = 'PRJ'
    base = re.sub(r'[^A-Z0-9]', '', base) or 'PRJ'
    if not base[0].isalpha():
        base = 'P' + base

    taken = {str(t).upper() for t in taken}
    if base not in taken:
        return base
    # Lengthen before numbering: MCO reads better than MC2, and only falls back
    # to a digit when the name has no more letters to give.
    flat = re.sub(r'[^A-Za-z0-9]', '', raw).upper()
    for n in range(len(base) + 1, min(len(flat), 8) + 1):
        cand = flat[:n]
        if cand and cand not in taken:
            return cand
    for i in range(2, 100):
        cand = f'{base[:6]}{i}'
        if cand not in taken:
            return cand
    return base


def _taken_backlog_keys(exclude_id=None):
    """Prefixes already claimed by other projects. Read straight off the store —
    the alternative is a registry file, and a registry that drifts out of sync
    with the projects it indexes is worse than no registry."""
    taken = set()
    try:
        for other in load_projects():
            if exclude_id and other.get('id') == exclude_id:
                continue
            k = other.get('backlog_key')
            if k:
                taken.add(str(k).upper())
    except Exception as e:
        _log(f"[backlog] could not read sibling keys: {e}", flush=True)
    return taken


def _ensure_backlog_key(p):
    """Give the project a stable `backlog_key`. Returns True if it was added.

    Derived ONCE and then persisted, deliberately. Re-deriving on every read
    would silently re-key every item the day the project is renamed, and every
    `MC-12` already written down would stop resolving.
    """
    if p.get('backlog_key'):
        return False
    p['backlog_key'] = _derive_backlog_key(
        p.get('name') or p.get('id'), _taken_backlog_keys(p.get('id')))
    return True


def _format_backlog_key(key, num):
    if not key or not isinstance(num, int):
        return ''
    return f'{key}-{num:0{BACKLOG_NUM_PAD}d}'


def _ensure_backlog_numbers(p):
    """Give the project a key and every item a stable `num` + rendered `key`.
    Returns True if the project dict was modified (caller decides whether to save).

    Numbers are handed out in `created_at` order so the oldest item is 01 and
    the sequence reads chronologically, which is what a person expects from a
    ticket number. `backlog_seq` is a high-water mark, never decremented — a
    deleted item's number is retired, not recycled, or every existing link to
    it would silently re-point at a different item.
    """
    changed = _ensure_backlog_key(p)
    backlog = p.get('backlog') or []
    seq = int(p.get('backlog_seq') or 0)
    missing = [it for it in backlog if not isinstance(it.get('num'), int)]
    # Adopt any numbers already present (e.g. a project restored from backup)
    # so we never re-issue one that is already in use.
    for it in backlog:
        if isinstance(it.get('num'), int):
            seq = max(seq, it['num'])
    for it in sorted(missing, key=lambda x: (x.get('created_at') or '', x.get('id') or '')):
        seq += 1
        it['num'] = seq
        changed = True
    if p.get('backlog_seq') != seq:
        p['backlog_seq'] = seq
        changed = True
    # `key` is denormalised onto each item so every consumer — the modal, the
    # cross-project list, an agent reading the JSON — renders the same string
    # without having to know the padding rule or carry the project record.
    pkey = p.get('backlog_key')
    for it in backlog:
        want = _format_backlog_key(pkey, it.get('num'))
        if want and it.get('key') != want:
            it['key'] = want
            changed = True
    return changed


def _resolve_backlog_target(p, target):
    """Resolve a user/agent-typed link target to an item in THIS project.

    Accepts every form someone actually types: 'MC-12', 'mc-12', 'MC-012',
    '#12', '12', or the raw 8-char id. A key carrying a DIFFERENT project's
    prefix returns None rather than falling through to the number — resolving
    `CW-3` against this backlog would silently link to the wrong item, which is
    exactly the confusion the prefix exists to prevent.
    """
    backlog = p.get('backlog') or []
    t = str(target or '').strip()
    if not t:
        return None

    m = _BACKLOG_KEY_RE.match(t)
    if m:
        prefix, digits = m.group(1).upper(), int(m.group(2))
        if prefix != str(p.get('backlog_key') or '').upper():
            return None
        return next((i for i in backlog if i.get('num') == digits), None)

    t = t.lstrip('#')
    if t.isdigit():
        return next((i for i in backlog if i.get('num') == int(t)), None)
    return next((i for i in backlog if i.get('id') == t), None)


# ── Backlog endpoints ────────────────────────────────────────────────────────

@bp.route('/api/project/<project_id>/backlog', methods=['GET'])
def get_backlog(project_id):
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    # Lazy backfill before either list view displays ticket numbers.
    if _ensure_backlog_numbers(p):
        try:
            save_project(project_id, p)
        except Exception as e:
            _log(f"[backlog] number backfill save failed for {project_id}: {e}", flush=True)
    backlog = p.get('backlog', [])
    return jsonify(backlog_views.list_rows(backlog) if request.args.get('view') == 'list' else backlog)


@bp.get('/api/project/<project_id>/backlog/<item_id>')
def get_backlog_item(project_id, item_id):
    p = load_project(project_id)
    item = backlog_views.find_item(p, item_id)
    if item is None:
        return jsonify({'error': 'not found'}), 404
    return jsonify(item)


@bp.route('/api/project/<project_id>/backlog', methods=['POST'])
def add_backlog_item(project_id):
    data = request.get_json()
    if not data or not data.get('text', '').strip():
        return jsonify({'error': 'text required'}), 400

    error = validate_backlog_fields(data)
    if error:
        return jsonify({'error': error}), 400

    item = {
        'id': str(uuid.uuid4())[:8],
        'text': data['text'].strip(),
        'priority': data.get('priority', 'normal'),
        'status': 'open',
        'created_at': now_iso(),
        'done_at': None,
        'source': 'dashboard',
        'attachments': [],
        'links': [],
    }
    proposer = _backlog_proposals.proposer_from_request()
    if proposer is not None:
        _backlog_proposals.stamp_agent_item(item, proposer, data.get('status', 'open'))
        if item['status'] in _BACKLOG_CLOSED:
            item['done_at'] = item['created_at']

    def _append(p):
        # Backfill old numbers and allocate the next one under the same lock.
        _ensure_backlog_numbers(p)
        seq = int(p.get('backlog_seq') or 0) + 1
        p['backlog_seq'] = item['num'] = seq
        item['key'] = _format_backlog_key(p.get('backlog_key'), seq)
        p.setdefault('backlog', []).insert(0, item)
        p['last_updated'] = now_iso()
        return True

    if not mutate_project(project_id, _append):
        return jsonify({'error': 'not found'}), 404
    return jsonify({'ok': True, 'item': item})


@bp.route('/api/project/<project_id>/backlog/<item_id>', methods=['PATCH'])
@_role_writes.charter_write
def update_backlog_item(project_id, item_id):
    data = request.get_json()
    if not isinstance(data, dict) or not data:
        return jsonify({'error': 'no data'}), 400
    if 'text' in data and not isinstance(data['text'], str):
        return jsonify({'error': 'text must be a string'}), 400

    error = validate_backlog_fields(data)
    if error:
        return jsonify({'error': error}), 400

    def _apply(p):
        backlog = p.get('backlog', [])
        item = next((i for i in backlog if i['id'] == item_id), None)
        if item is None:
            return Unchanged((jsonify({'error': 'item not found'}), 404))

        refusal = _backlog_proposals.refuse_proposal_patch(item, data)
        if refusal is not None:
            return Unchanged(refusal)

        if 'text' in data:
            item['text'] = data['text'].strip()
        if 'priority' in data:
            item['priority'] = data['priority']
        if 'status' in data:
            now = now_iso()
            by = str(data.get('by') or 'user')[:80]
            status_changed = record_backlog_status_change(item, data['status'], by=by, ts=now)
            if status_changed:
                item['updated_at'] = now
            item['status'] = data['status']
            # done_at tracks CLOSURE, not the literal 'done' string — a wontdo item
            # is closed too, and left without a timestamp it sorted as if it were
            # still fresh. Any non-closed status (open, in_progress, blocked) clears
            # it: an item that came back to life has no closure date.
            if data['status'] in _BACKLOG_CLOSED:
                if not item.get('done_at'):
                    item['done_at'] = now_iso()
            else:
                item['done_at'] = None
            # MC-944 step 7 (Condition 21, trigger 2) — an item transitioning
            # INTO 'done' (not already done, and not 'wontdo' — a declined item
            # is a position, not new ground truth) mints a thin topic node.
            # trigger_type is deliberately left '' (unknown): this route has no
            # session/trigger_type of its own — an attended human closing a card
            # in the UI and an unattended steward closing the same item over
            # curl hit byte-identical JSON here — so origin fails SAFE to
            # 'unattended' per _stamp_origin's own documented default, same
            # posture used everywhere else in mc/memory.py when provenance is
            # unknown.
            if status_changed and data['status'] == 'done':
                try:
                    from mc import memory as _mem
                    _mem.mint_topic_node(
                        p, trigger_kind='backlog_done', subject=item.get('text', ''),
                        artifact_path=f'backlog:{item_id}', actor=f'backlog:{item_id}')
                except Exception as _mint_err:
                    _log(f"[mint] backlog_done mint failed for {project_id}/{item_id}: {_mint_err}")
                # MC-944 step 8 (Condition 11/12) — same close point, same
                # fail-safe-unattended origin as the mint above (this route has
                # no session/trigger_type of its own). Scans the item's own
                # text AND its notes — a closed item's "why we're not doing X"
                # commonly lives in a note added right before the status flip,
                # not in the task text itself.
                try:
                    from mc import memory as _mem
                    _artifact_text = '\n'.join(
                        [item.get('text', '')] +
                        [str(n.get('text', '')) for n in (item.get('notes') or [])
                         if isinstance(n, dict)])
                    _mem.scan_for_negation_obligations(
                        p, trigger_kind='backlog_done', artifact_text=_artifact_text,
                        artifact_path=f'backlog:{item_id}')
                except Exception as _neg_err:
                    _log(f"[negation] backlog_done scan failed for {project_id}/{item_id}: {_neg_err}")
        # Wholesale notes replacement — the only way to REMOVE a note. Added 2026-08-15
        # for the journal migration: unattended cycles had been using notes as their
        # running log, so items carried 8x more log than task. There is deliberately no
        # single-note DELETE: the caller must send the list it wants to keep, which
        # makes an accidental clear a visible act rather than a stray id in a URL.
        # Export first (tools/backlog-journal-export.py) — this drops the rest on the
        # floor and the project file is untracked, so there is nothing to recover from.
        if 'notes' in data and isinstance(data['notes'], list):
            notes = data['notes']
            if len(notes) > 50:
                _log(f"[backlog] note cap on {project_id}/{item_id}: evicting "
                     f"{len(notes) - 50} oldest note(s), unrecoverable", flush=True)
            item['notes'] = notes[-50:]

        p['last_updated'] = now_iso()
        return jsonify({'ok': True, 'item': item})

    result = mutate_project(project_id, _apply)
    if result is None:
        return jsonify({'error': 'project not found'}), 404
    return result


def _append_note_to_backlog_item(project_id, item_id, text, agent_code='user'):
    """Append a dated, signed note to a backlog item. Returns True on success."""
    text = (text or '').strip()
    if not text or not project_id or not item_id:
        return False
    def _append(p):
        for it in p.get('backlog', []) or []:
            if it.get('id') == item_id:
                notes = it.setdefault('notes', [])
                # Both caps below DESTROY data and used to do it in total silence.
                # That is how ~3 weeks of steward findings went missing before
                # anyone noticed (2026-08-15 audit): the charter item sat at 50
                # notes with 24 of them cut mid-sentence, and the agent's own
                # workaround — splitting a long finding into "(cont.)" notes —
                # spent extra slots out of the same 50 and sped the eviction up.
                # Still capped (an unbounded list bloats every project read), but
                # never again without saying so. Long-form logs belong in a
                # journal file now, not here — see AGENT_RULES.md.
                if len(text) > 2000:
                    _log(f"[backlog] note on {project_id}/{item_id} truncated: "
                         f"{len(text)} bytes -> 2000, {len(text) - 2000} lost", flush=True)
                notes.append({
                    'ts': now_iso(),
                    'agent_code': (agent_code or 'user')[:32],
                    'text': text[:2000],
                })
                if len(notes) > 50:
                    _log(f"[backlog] note cap on {project_id}/{item_id}: evicting "
                         f"{len(notes) - 50} oldest note(s), unrecoverable", flush=True)
                    it['notes'] = notes[-50:]
                it['updated_at'] = now_iso()
                p['last_updated'] = now_iso()
                return True
        return Unchanged(False)

    with _backlog_sync_lock:
        try:
            return bool(mutate_project(project_id, _append))
        except Exception as exc:
            _log(f"[backlog] saving note {project_id}/{item_id} failed: {exc}", flush=True)
            return False


@bp.route('/api/project/<project_id>/backlog/<item_id>/note', methods=['POST'])
def add_backlog_note(project_id, item_id):
    data = request.get_json() or {}
    text = (data.get('text') or '').strip()
    if not text:
        return jsonify({'error': 'text required'}), 400
    agent_code = (data.get('agent_code') or 'user').strip() or 'user'
    if _append_note_to_backlog_item(project_id, item_id, text, agent_code):
        return jsonify({'ok': True})
    return jsonify({'error': 'item not found'}), 404


@bp.route('/api/project/<project_id>/backlog/<item_id>/links', methods=['POST'])
def add_backlog_link(project_id, item_id):
    """Link one backlog item to another: {"type": "blocked_by", "target": "#12"}.

    Same-project only in v1 — the cross-project view lists many backlogs and
    `#12` is ambiguous across them without a project key.
    """
    data = request.get_json() or {}
    ltype = (data.get('type') or '').strip()
    if ltype not in BACKLOG_LINK_TYPES:
        return jsonify({'error': f'unknown link type: {ltype or "(none)"}'}), 400

    def _apply(p):
        backlog = p.get('backlog') or []
        _ensure_backlog_numbers(p)

        item = next((i for i in backlog if i.get('id') == item_id), None)
        if item is None:
            return Unchanged((jsonify({'error': 'item not found'}), 404))

        target = _resolve_backlog_target(p, data.get('target'))
        if target is None:
            return Unchanged((jsonify({'error': f'no item in this project matching '
                                     f'{data.get("target")!r}'}), 404))
        if target.get('id') == item_id:
            return Unchanged((jsonify({'error': 'an item cannot link to itself'}), 400))

        links = item.setdefault('links', [])
        if any(l.get('type') == ltype and l.get('target') == target['id'] for l in links):
            return Unchanged(jsonify({'ok': True, 'item': item, 'duplicate': True}))
        links.append({'type': ltype, 'target': target['id'], 'ts': now_iso()})
        item['updated_at'] = now_iso()
        p['last_updated'] = now_iso()
        return jsonify({'ok': True, 'item': item})

    result = mutate_project(project_id, _apply)
    if result is None:
        return jsonify({'error': 'project not found'}), 404
    return result


@bp.route('/api/project/<project_id>/backlog/<item_id>/links', methods=['DELETE'])
def delete_backlog_link(project_id, item_id):
    """Remove one link. Type + target both required — an item can carry several
    links to the same target, and dropping all of them on a type-only match
    would be a surprise."""
    ltype = (request.args.get('type') or '').strip()
    target = (request.args.get('target') or '').strip()
    if not ltype or not target:
        return jsonify({'error': 'type and target required'}), 400

    def _apply(p):
        backlog = p.get('backlog') or []
        item = next((i for i in backlog if i.get('id') == item_id), None)
        if item is None:
            return Unchanged((jsonify({'error': 'item not found'}), 404))

        resolved = _resolve_backlog_target(p, target)
        target_id = resolved['id'] if resolved else target.lstrip('#')

        before = len(item.get('links') or [])
        item['links'] = [l for l in (item.get('links') or [])
                         if not (l.get('type') == ltype and l.get('target') == target_id)]
        if len(item['links']) == before:
            return Unchanged((jsonify({'error': 'link not found'}), 404))

        item['updated_at'] = now_iso()
        p['last_updated'] = now_iso()
        return jsonify({'ok': True, 'item': item})

    result = mutate_project(project_id, _apply)
    if result is None:
        return jsonify({'error': 'project not found'}), 404
    return result


@bp.route('/api/project/<project_id>/backlog/<item_id>', methods=['DELETE'])
@_role_writes.charter_write
def delete_backlog_item(project_id, item_id):
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404

    # Also delete any attachments for this item
    item = next((i for i in p.get('backlog', []) if i['id'] == item_id), None)
    if item:
        for att in item.get('attachments', []):
            att_path = UPLOADS_DIR / att['stored_name']
            if att_path.exists():
                att_path.unlink()

    before = len(p.get('backlog', []))
    p['backlog'] = [i for i in p.get('backlog', []) if i['id'] != item_id]
    if len(p['backlog']) == before:
        return jsonify({'error': 'item not found'}), 404

    # Sweep inbound links to the item we just removed. The frontend already
    # skips a target it can't resolve, but leaving the reference behind would
    # let it silently re-attach if the number were ever recycled — which is
    # exactly why `backlog_seq` is a high-water mark and never decremented.
    for other in p['backlog']:
        links = other.get('links')
        if links:
            kept = [l for l in links if l.get('target') != item_id]
            if len(kept) != len(links):
                other['links'] = kept

    p['last_updated'] = now_iso()
    save_project(project_id, p)
    return jsonify({'ok': True})


# ── Roster — deliberate hire/un-hire (docs/DRAG_TO_HIRE_SPEC.md) ────────────
# Membership is a field on the EXISTING project record (`roster`), never a
# sidecar — see the DATA_DIR-pollution rule in CLAUDE.md and spec §3.1.
# Entries are never deleted; un-hire sets `removed_at` (§5). Hiring is
# presence, not permission: `_roster_block()` (agent_routes.py) is unchanged,
# and dispatch stays callable on any project regardless of this list (§3.3).

def _character_ref_of_session(s):
    """The 'scope:name' a live session was hired as, or None (no persona)."""
    ch = s.get('character')
    if not isinstance(ch, dict) or not ch.get('name'):
        return None
    return f"{ch.get('scope') or 'global'}:{ch.get('name')}"


def _character_has_live_session(project_id, character_ref):
    """True if `character_ref` is mid-run on this project right now.

    Backs the un-hire refusal (§5): "Fenn is working here right now — remove
    after her run ends." Reads the shared in-memory map directly, the same
    source /api/floor and /agent/status use for liveness.
    """
    for s in agent_sessions.values():
        if s.get('project_id') != project_id:
            continue
        if s.get('status') != 'running':
            continue
        if _character_ref_of_session(s) == character_ref:
            return True
    return False


@bp.route('/api/project/<project_id>/roster/hire', methods=['POST'])
def hire_to_roster(project_id):
    """Add (or revive) a roster entry — the deliberate-hire path.

    `{"character": "global:<name>"}`. Idempotent: hiring an already-hired,
    non-removed character writes nothing and returns `already_hired: true` —
    the drag-drop and the no-drag "Hire to project…" path both rely on this
    to show the same "already hired" toast instead of erroring (spec §6
    cases 2/3).

    404 for any ref that does not resolve to a real character FILE, which
    also covers a `project:` ref belonging to a DIFFERENT project (§6 case
    4): `read_character` is scoped to search inside THIS project's own
    `project_path`, so a foreign project-local character simply isn't found
    there — no separate cross-project check needed.
    """
    data = request.get_json(silent=True) or {}
    character = (data.get('character') or '').strip()
    scope, _, name = character.partition(':')
    scope = (scope or '').strip().lower()
    name = (name or '').strip()
    if scope not in ('global', 'project') or not name:
        return jsonify({'error': f"character {character!r} is not a valid "
                                  f"'global:<name>' or 'project:<name>' reference"}), 400

    def _apply(p):
        try:
            from mc import characters as _characters
            rec = _characters.read_character(
                scope, name,
                project_path=(p.get('project_path') if scope == 'project' else None),
                include_body=False)
        except Exception as e:
            _log(f"[roster] character resolve failed for {character!r}: {e}")
            rec = None
        if not rec:
            return Unchanged((jsonify({'error': f"character '{character}' not found"}), 404))

        ref = f'{scope}:{name}'
        hired, _ = apply_roster_hires(p, [ref], data.get('hired_by') or 'drag')
        if not hired:
            return Unchanged(jsonify({'roster': p['roster'], 'already_hired': True}))
        p['last_updated'] = now_iso()
        return jsonify({'roster': p['roster'], 'already_hired': False})

    result = mutate_project(project_id, _apply)
    if result is None:
        return jsonify({'error': 'project not found'}), 404
    return result


def apply_roster_hires(p, refs, hired_by):
    """Add or revive roster rows for already-resolved character refs, on the
    in-memory project record only. Returns (newly_hired, already_hired); the
    caller saves. Shared by the hire route and the team-create route so a team
    hire is the same roster write as a drag-drop, not a second copy of it.
    """
    roster = p.setdefault('roster', [])
    hired, already = [], []
    for ref in refs:
        live = next((r for r in roster if r.get('character') == ref and not r.get('removed_at')), None)
        if live is not None:
            already.append(ref)
            continue
        # Revive a previously-removed row rather than append a second one —
        # un-hire never deletes (§3.1), so a re-hire finds its old entry.
        revived = next((r for r in roster if r.get('character') == ref), None)
        if revived is not None:
            revived['removed_at'] = None
            revived['hired_at'] = now_iso()
            revived['hired_by'] = hired_by
        else:
            roster.append({'character': ref, 'hired_at': now_iso(),
                           'hired_by': hired_by, 'removed_at': None})
        hired.append(ref)
    return hired, already


@bp.route('/api/project/<project_id>/roster/<character_ref>', methods=['DELETE'])
def unhire_from_roster(project_id, character_ref):
    """Un-hire: sets `removed_at`, never deletes the row (§5).

    Refused (409) while the character has a live session on this project —
    removal must not silently evict a running agent's address mid-turn.
    """
    def _apply(p):
        roster = p.get('roster', [])
        entry = next((r for r in roster if r.get('character') == character_ref and not r.get('removed_at')), None)
        if entry is None:
            return Unchanged((jsonify({'error': 'not hired'}), 404))

        if _character_has_live_session(project_id, character_ref):
            _, _, name = character_ref.partition(':')
            return Unchanged((jsonify({'error': f"{name or character_ref} is working here right now "
                                      f"— remove after the run ends"}), 409))

        entry['removed_at'] = now_iso()
        p['last_updated'] = now_iso()
        return jsonify({'ok': True, 'roster': roster})

    result = mutate_project(project_id, _apply)
    if result is None:
        return jsonify({'error': 'project not found'}), 404
    return result


# ── Social approvals queue (Phase 1 — no outbound posting) ──────────────────
# Mirrors the backlog CRUD shape above: records live on the project dict
# (`social_queue`), updated through mutate_project.
# Phase 1 stops at "approved" — there is deliberately no /post endpoint here;
# nothing in this file ever calls out to Discord/LinkedIn/etc.

_SOCIAL_STATUSES = ('pending', 'approved', 'posted', 'rejected', 'needs_changes')

# The exact line AGENT_RULES.md requires on any post an agent originated
# (as opposed to a reply, which carries no claim of authorship to attribute).
_ATTRIBUTION_LINE = 'Written by me - Edited by Claude'


def _attribution_violation(item):
    """True if an originated draft is missing the required attribution line.

    Replies (`originated: False`) are exempt — pushing back on a reply for a
    line that only makes sense on an original post would just be noise.
    """
    return bool(item.get('originated')) and _ATTRIBUTION_LINE not in (item.get('body') or '')


def _media_violation(media):
    """First entry in `media` that does not resolve under the Desk's media
    allowlist, or None if every entry is fine.

    Same allowlist `/api/serve-file` renders from (UPLOADS_DIR, data/media —
    project_routes.py's `serve_file`), checked here at write time instead of
    only at render time: an unresolvable path stored on a draft renders as a
    broken image only when a human opens it later, which is a worse moment to
    discover the mistake than a 400 on the POST/PATCH that stored it.
    """
    if not media:
        return None
    allowed = [str(UPLOADS_DIR), str(Path(_DATA_ROOT) / 'data' / 'media')]
    for raw in media:
        try:
            real = os.path.realpath(raw)
        except Exception:
            return raw
        rn = os.path.normcase(real)
        ok = False
        for a in allowed:
            try:
                ar = os.path.normcase(os.path.realpath(a))
            except Exception:
                continue
            if rn == ar or rn.startswith(ar + os.sep):
                ok = True
                break
        if not ok:
            return raw
    return None


def _diff_line_count(before: str, after: str) -> int:
    """How many lines changed between two draft bodies — the Queue's "edited ·
    N lines" readout (UI brief §3). Most drafts are a single unbroken
    paragraph, so a literal `.splitlines()` diff would almost always read "1
    line changed" regardless of how much text moved; splitting on sentence
    boundaries instead gives a number that actually tracks what a human edit
    looks like ("cut two sentences" -> 2).
    """
    b_lines = before.splitlines() or [before]
    a_lines = after.splitlines() or [after]
    if len(b_lines) <= 1 and len(a_lines) <= 1:
        b_lines = re.split(r'(?<=[.!?])\s+', before.strip()) or ['']
        a_lines = re.split(r'(?<=[.!?])\s+', after.strip()) or ['']
    sm = difflib.SequenceMatcher(None, b_lines, a_lines)
    return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != 'equal')


@bp.route('/api/project/<project_id>/social/queue', methods=['GET'])
def get_social_queue(project_id):
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    return jsonify(social_release_digest.for_list(p.get('social_queue', [])))


@bp.route('/api/project/<project_id>/social/queue', methods=['POST'])
def add_social_queue_item(project_id):
    data = request.get_json() or {}
    if not (data.get('body') or '').strip():
        return jsonify({'error': 'body required'}), 400

    media = data.get('media', [])
    if not isinstance(media, list):
        return jsonify({'error': 'media must be a list of paths'}), 400
    bad = _media_violation(media)
    if bad:
        return jsonify({'error': f'media path not allowed: {bad}'}), 400

    item = {
        'id': str(uuid.uuid4())[:8],
        'project_id': project_id,
        'platform': data.get('platform', ''),
        'body': data['body'].strip(),
        'media': media,
        'originated': bool(data.get('originated', True)),
        'status': 'pending',
        'created_by': data.get('created_by', 'agent'),
        'created_at': now_iso(),
        'decided_at': None,
        'decided_by': None,
        'note': data.get('note', ''),
        'external_id': data.get('external_id'),
        # The Desk's two additions (docs/THE_DESK_SPEC.md, "Draft queue"):
        #   signal_id — what this claim came FROM, so Ron can check it before
        #     releasing. Untraceable claims are the fastest way to lose trust in
        #     the whole system, so a Desk-authored draft always carries one.
        #   teaching  — why this angle, this platform, now. Read at the moment of
        #     judgement, which is the only moment it teaches anything.
        #   voice     — which of the two identities wrote it; also tells the PATCH
        #     below which voice profile to teach when Ron edits the body.
        'signal_id': data.get('signal_id'),
        'teaching': data.get('teaching', ''),
        'voice': data.get('voice'),
        # Set only when this draft is a REWORK of a pushed-back one — links the
        # new draft back to the one it supersedes so Ron can see what changed.
        # See reject_social_queue_item / mc.blueprints.desk_routes.dispatch_rework.
        'reworked_from': data.get('reworked_from'),
        # The Queue's soft-lock (UI brief §3): Release is dimmed until the body
        # has been edited at least once IN THIS ITEM'S HISTORY. Tracked here,
        # not on the voice profile — release-readiness is per-draft, and a
        # voice's rewrite count says nothing about whether THIS body was ever
        # touched. `edited_lines` backs the "edited · N lines" readout;
        # `released_unedited` is set on approve if the human overrode the lock.
        'edited': False,
        'edit_count': 0,
        'edited_lines': 0,
        'released_unedited': False,
    }

    def _append(p):
        p.setdefault('social_queue', []).insert(0, item)
        p['last_updated'] = now_iso()
        return True

    if not mutate_project(project_id, _append):
        return jsonify({'error': 'not found'}), 404
    return jsonify({'ok': True, 'item': item})


@bp.route('/api/project/<project_id>/social/queue/<item_id>', methods=['PATCH'])
def update_social_queue_item(project_id, item_id):
    data = request.get_json()
    if not data:
        return jsonify({'error': 'no data'}), 400

    def _apply(p):
        queue = p.get('social_queue', [])
        item = next((i for i in queue if i['id'] == item_id), None)
        if item is None:
            return Unchanged((jsonify({'error': 'item not found'}), 404))

        if 'body' in data:
            # THIS IS THE LEARNING LOOP, and it is the whole differentiator — do not
            # quietly drop it in a refactor. The 2026-09-09 field scan could not
            # verify a closed learning loop in ANY surveyed product; Typefully, the
            # closest, INFERS voice from post history rather than exposing it. An
            # edit is the human saying, in their own words, what the right output
            # was, and until now it was discarded on save.
            #
            # Best-effort on purpose: a voice-store failure must never cost Ron the
            # edit he just made. The body is saved either way.
            before, after = item.get('body') or '', data['body'].strip()
            voice = item.get('voice')
            if voice and before != after:
                try:
                    from mc import desk as _desk
                    _desk.record_edit(voice, before, after, draft_id=item['id'])
                except Exception as e:
                    _log(f'[desk] could not learn from the edit to {item["id"]}: {e}')
            # THE QUEUE'S SOFT-LOCK, tracked independently of record_edit's
            # cosmetic-edit threshold: ANY real change to the body — even one
            # record_edit ignores as too small to teach the voice — still counts
            # as "you looked at this and changed it," which is what unlocks
            # Release. before/after are compared unstripped so trailing-whitespace
            # noise from a contenteditable blur doesn't falsely flip the lock.
            if before.strip() != after:
                item['edited'] = True
                item['edit_count'] = item.get('edit_count', 0) + 1
                item['edited_lines'] = item.get('edited_lines', 0) + _diff_line_count(before, after)
            item['body'] = after
        if 'platform' in data:
            item['platform'] = data['platform']
        if 'media' in data:
            if not isinstance(data['media'], list):
                return Unchanged((jsonify({'error': 'media must be a list of paths'}), 400))
            bad = _media_violation(data['media'])
            if bad:
                return Unchanged((jsonify({'error': f'media path not allowed: {bad}'}), 400))
            item['media'] = data['media']
        if 'note' in data:
            item['note'] = data['note']
        if 'status' in data and data['status'] in _SOCIAL_STATUSES:
            item['status'] = data['status']

        p['last_updated'] = now_iso()
        return jsonify({'ok': True, 'item': item})

    result = mutate_project(project_id, _apply)
    if result is None:
        return jsonify({'error': 'project not found'}), 404
    return result


@bp.route('/api/project/<project_id>/social/queue/<item_id>/approve', methods=['POST'])
@human_only('approve a social draft: it records that a person released it')
def approve_social_queue_item(project_id, item_id):
    data = request.get_json(silent=True) or {}

    def _apply(p):
        queue = p.get('social_queue', [])
        item = next((i for i in queue if i['id'] == item_id), None)
        if item is None:
            return Unchanged((jsonify({'error': 'item not found'}), 404))

        # Only the draft the person was shown can be released (MC-1246).
        refused = social_release_digest.refusal(item, data)
        if refused:
            return Unchanged((jsonify(refused[0]), refused[1]))

        # The attribution guard is the whole point of Phase 1 gating on a human
        # click rather than posting straight through — refuse BEFORE the status
        # flips, so a missing line never silently becomes an approved draft.
        if _attribution_violation(item):
            return Unchanged((jsonify({
                'error': f"Originated posts must include the line \"{_ATTRIBUTION_LINE}\" "
                         f"before they can be released.",
            }), 400))

        item['status'] = 'approved'
        item['decided_at'] = now_iso()
        item['decided_by'] = data.get('decided_by', 'user')
        # The Queue's soft-lock is enforced client-side (the button is dimmed and
        # non-clickable) — this route stays permissive so a legitimate release
        # never 409s on a stale `edited` read. What it DOES do is record the fact
        # for the receipt: `released_unedited` is true only when the draft reaches
        # here having never been edited, which is what the small "release unedited
        # anyway" link on the rail confirms before calling this.
        item['released_unedited'] = not item.get('edited')
        p['last_updated'] = now_iso()
        return item

    item = mutate_project(project_id, _apply)
    if item is None:
        return jsonify({'error': 'project not found'}), 404
    if not isinstance(item, dict):
        return item
    _log_agent_activity(project_id, f"Social: released a {item.get('platform') or 'draft'} post")
    return jsonify({'ok': True, 'item': item})


@bp.route('/api/project/<project_id>/social/queue/<item_id>/posted', methods=['POST'])
@human_only('record a social draft as posted: it records that a person posted it')
def mark_social_queue_item_posted(project_id, item_id):
    """Record that a released draft actually went out. THIS CLOSES THE RECEIPT CHAIN.

    Found 2026-09-10 by a design audit of the shipped Desk: `approve` flips the
    status to `approved` and nothing ever called `desk.record_published`, so the
    story ledger was only ever written by tests. That made three things
    impossible at once — the repetition guard had nothing to compare against,
    the Calendar and Ledger surfaces rendered empty forever, and there was no row
    for engagement to attach to. `posted` was already in `_SOCIAL_STATUSES` and
    was never set by any code path.

    This is NOT a publish route and must not become one. It records that a human
    already posted, which is why it takes a permalink rather than a body. The
    approval gate is a platform TERM (Pinterest requires per-item human choice,
    YouTube prior express consent), not a stage to outgrow.

    The permalink is OPTIONAL but it is the thing that makes reactions readable
    later — without it the ledger row exists and can never be enriched. The
    response says so explicitly rather than silently degrading.
    """
    data = request.get_json(silent=True) or {}
    url = (data.get('url') or '').strip() or None

    def _apply(p):
        item = next((i for i in p.get('social_queue', []) if i['id'] == item_id), None)
        if item is None:
            return Unchanged((jsonify({'error': 'item not found'}), 404))

        # Idempotent: a double-click must not write a second ledger row. The link is
        # stored on the item, so the second call returns the first row's id.
        if item.get('status') == 'posted' and item.get('ledger_post_id'):
            return Unchanged(jsonify({'ok': True, 'item': item, 'already': True,
                                      'post_id': item['ledger_post_id']}))

        # You cannot have posted something you never released. Refusing here keeps
        # the approval gate meaningful instead of letting `posted` route around it.
        if item.get('status') != 'approved':
            return Unchanged((jsonify({
                'error': 'only an approved draft can be marked as posted',
                'status': item.get('status'),
            }), 409))

        post = None
        try:
            from mc import desk as _desk
            post = _desk.record_published(
                platform=item.get('platform') or 'unspecified',
                voice=item.get('voice') or _desk.default_voice() or '',
                body=item.get('body') or '',
                signal_id=item.get('signal_id'),
                project_id=project_id,
                url=url,
                published_at=data.get('published_at'))
            # Spend the signal so it stops being offered as raw material. Harmless
            # if the draft came from a human rather than a harvested signal.
            if item.get('signal_id'):
                _desk.mark_signal_consumed(item['signal_id'], post['id'])
        except Exception as e:
            # Best-effort, deliberately: the human DID post: refusing to record the
            # status because the ledger write failed would leave the queue lying
            # about the state of the world, which is worse than a missing row.
            _log(f'[desk] could not write the ledger for {item_id}: {e}')

        item['status'] = 'posted'
        item['posted_at'] = now_iso()
        item['url'] = url
        if post:
            item['ledger_post_id'] = post['id']
        p['last_updated'] = now_iso()
        return {
            'ok': True, 'item': item,
            'post_id': (post or {}).get('id'),
            'ledger_written': post is not None,
            # The caller can explain why reactions will never appear for this row.
            'reactions_readable': bool(url),
        }

    result = mutate_project(project_id, _apply)
    if result is None:
        return jsonify({'error': 'project not found'}), 404
    if not isinstance(result, dict):
        return result
    _log_agent_activity(project_id,
                        f"Social: posted a {result['item'].get('platform') or 'draft'} post")
    return jsonify(result)


@bp.route('/api/project/<project_id>/social/queue/<item_id>/reject', methods=['POST'])
def reject_social_queue_item(project_id, item_id):
    data = request.get_json(silent=True) or {}
    note = (data.get('note') or '').strip()

    def _apply(p):
        queue = p.get('social_queue', [])
        item = next((i for i in queue if i['id'] == item_id), None)
        if item is None:
            return Unchanged((jsonify({'error': 'item not found'}), 404))

        # A push-back with no instruction is worse than none: the writer learns
        # "wrong" and not why. Measured 2026-09-10 on mission_control queue item
        # 9b8bb91e — pushed back with note: '' because the UI read a field the
        # user never touched. Refuse here too, not just client-side.
        if not note:
            return Unchanged((jsonify({'error': 'A push-back needs a note telling the writer what to change.'}), 400))
        # "Push back" — sent back for changes, not killed outright. A hard kill
        # is still reachable via PATCH {"status": "rejected"} if that's ever needed.
        item['status'] = 'needs_changes'
        item['note'] = note
        item['decided_at'] = now_iso()
        item['decided_by'] = data.get('decided_by', 'user')
        p['last_updated'] = now_iso()
        return item

    item = mutate_project(project_id, _apply)
    if item is None:
        return jsonify({'error': 'project not found'}), 404
    if not isinstance(item, dict):
        return item

    # Close the push-back loop (Ron, 2026-09-11): a push-back should put the
    # writer straight back on the story instead of sitting on the queue until
    # a human notices the row and re-dispatches by hand. The push-back above
    # is already saved — everything from here is best-effort ON TOP of it, so
    # a dispatch failure (agent unavailable, project missing) never costs the
    # note that was just recorded. See mc.blueprints.desk_routes.dispatch_rework
    # for why some drafts (no signal_id/voice — pre-Desk drafts) can't be
    # reworked automatically; those still succeed here, just without a rework.
    from mc.blueprints import desk_routes as _desk_routes
    rework = _desk_routes.dispatch_rework(project_id, item, note)
    if rework['dispatched']:
        decided_at = item['decided_at']

        def _stamp_receipt(p):
            current = next((i for i in p.get('social_queue', []) if i['id'] == item_id), None)
            if (current is None or current.get('status') != 'needs_changes'
                    or current.get('decided_at') != decided_at
                    or current.get('note') != note):
                return Unchanged(current)
            current['rework_session_id'] = rework['session_id']
            current['rework_dispatched_at'] = now_iso()
            return current

        item = mutate_project(project_id, _stamp_receipt) or item

    return jsonify({'ok': True, 'item': item,
                    'rework_dispatched': rework['dispatched'],
                    'rework_session_id': rework['session_id'],
                    'rework_reason': rework['reason']})


# ── GitHub sync endpoints ────────────────────────────────────────────────────

@bp.route('/api/project/<project_id>/github/setup', methods=['POST'])
def github_setup(project_id):
    """Validate repo, save config, trigger initial sync. Human-only (SF22)."""
    data = request.get_json(silent=True) or {}
    refusal = require_human_publish(data, 'connect a GitHub repo')
    if refusal is not None:
        return refusal
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    repo = (data.get('repo') or '').strip()
    if not repo:
        return jsonify({'error': 'repo required'}), 400

    ok, err = _gh_sync.validate_repo(repo)
    if not ok:
        return jsonify({'error': err}), 400

    def _apply(rec):
        rec['github_repo'] = repo
        rec['github_sync_enabled'] = True
        rec['last_updated'] = now_iso()
        return True

    if not mutate_project(project_id, _apply):
        return jsonify({'error': 'not found'}), 404
    _log_agent_activity(project_id, f"GitHub: Connected to {repo}")

    # Trigger initial sync in background
    def _initial():
        _gh_sync.sync_project(project_id)
    threading.Thread(target=_initial, daemon=True).start()

    return jsonify({'ok': True, 'repo': repo})


@bp.route('/api/project/<project_id>/github/disconnect', methods=['POST'])
def github_disconnect(project_id):
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    repo = p.get('github_repo', '')

    def _apply(rec):
        rec['github_sync_enabled'] = False
        rec['github_repo'] = ''
        rec['github_last_sync'] = None
        rec['last_updated'] = now_iso()
        return True

    mutate_project(project_id, _apply)
    if repo:
        _log_agent_activity(project_id, f"GitHub: Disconnected from {repo}")
    return jsonify({'ok': True})


@bp.route('/api/project/<project_id>/github/sync', methods=['POST'])
def github_sync_now(project_id):
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    ok, summary = _gh_sync.sync_project(project_id)
    if not ok:
        return jsonify({'error': summary}), 429 if 'Rate' in summary else 400
    return jsonify({'ok': True, 'summary': summary})


@bp.route('/api/project/<project_id>/github/status')
def github_status(project_id):
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    return jsonify({
        'repo': p.get('github_repo', ''),
        'enabled': p.get('github_sync_enabled', False),
        'last_sync': p.get('github_last_sync'),
    })


# ── Code sync endpoints (spike — read-only) ─────────────────────────────────

@bp.route('/api/project/<project_id>/code-sync/enable', methods=['POST'])
def code_sync_enable(project_id):
    """Turn on code sync for a project. Creates the hidden worktree on
    the sync branch and pushes it to the remote (best-effort). Human-only (SF22)."""
    refusal = require_human_publish(request.get_json(silent=True) or {},
                                    'turn on code sync')
    if refusal is not None:
        return refusal
    if load_project(project_id) is None:
        return jsonify({'error': 'not found'}), 404
    ok, msg = _proj_sync.enable(project_id)
    if not ok:
        return jsonify({'error': msg}), 400
    return jsonify({'ok': True, 'message': msg})


@bp.route('/api/project/<project_id>/code-sync/disable', methods=['POST'])
def code_sync_disable(project_id):
    if load_project(project_id) is None:
        return jsonify({'error': 'not found'}), 404
    ok, msg = _proj_sync.disable(project_id)
    if not ok:
        return jsonify({'error': msg}), 400
    return jsonify({'ok': True, 'message': msg})


@bp.route('/api/project/<project_id>/code-sync/sync', methods=['POST'])
def code_sync_sync_now(project_id):
    if load_project(project_id) is None:
        return jsonify({'error': 'not found'}), 404
    ok, summary = _proj_sync.sync_now(project_id)
    if not ok:
        return jsonify({'error': summary}), 429 if 'rate limited' in summary else 400
    return jsonify({'ok': True, 'summary': summary})


@bp.route('/api/project/<project_id>/code-sync/status')
def code_sync_status(project_id):
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'not found'}), 404
    return jsonify(_proj_sync.compute_status(p))


@bp.route('/api/project/<project_id>/code-sync/dismiss', methods=['POST'])
def code_sync_dismiss(project_id):
    """Reject a remote commit so it stops appearing in incoming. Spike
    has no Accept yet — Reject is the only review action wired so far."""
    if load_project(project_id) is None:
        return jsonify({'error': 'not found'}), 404
    data = request.get_json() or {}
    sha = (data.get('sha') or '').strip()
    ok, msg = _proj_sync.dismiss_commit(project_id, sha)
    if not ok:
        return jsonify({'error': msg}), 400
    return jsonify({'ok': True, 'message': msg})


# ── Attachment endpoints ─────────────────────────────────────────────────────

# P2-2 (IMPROVEMENT_PLAN_V2.md): per-project upload quota.

def _upload_limit(project, key):
    """Resolve an upload limit: per-project override → global config → 0.
    0 (or missing/invalid) means unlimited."""
    val = None
    if project is not None:
        val = project.get(key)
    if val is None:
        val = state.CONFIG.get(key, 0)
    try:
        val = int(val)
    except (TypeError, ValueError):
        return 0
    return val if val > 0 else 0


def _incoming_file_size(f):
    """Size of a werkzeug FileStorage without consuming it."""
    try:
        pos = f.stream.tell()
        f.stream.seek(0, os.SEEK_END)
        size = f.stream.tell()
        f.stream.seek(pos)
        return size
    except (OSError, AttributeError):
        return 0


def _project_attachment_usage(project):
    """Sum of recorded attachment sizes across all backlog items."""
    total = 0
    for item in project.get('backlog', []):
        for a in item.get('attachments', []):
            try:
                total += int(a.get('size', 0))
            except (TypeError, ValueError):
                pass
    return total


@bp.route('/api/project/<project_id>/backlog/<item_id>/attachments', methods=['POST'])
def upload_attachment(project_id, item_id):
    """Upload a file and attach it to a backlog item."""
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'project not found'}), 404

    item = next((i for i in p.get('backlog', []) if i['id'] == item_id), None)
    if item is None:
        return jsonify({'error': 'item not found'}), 404

    if 'file' not in request.files:
        return jsonify({'error': 'no file'}), 400

    f = request.files['file']
    if not f.filename:
        return jsonify({'error': 'empty filename'}), 400

    # P2-2: enforce per-file + per-project cumulative upload limits before
    # touching disk. Limits default to 0 (unlimited) so this is a no-op
    # unless Ron sets upload_max_file_bytes / upload_quota_bytes globally
    # or per-project.
    incoming = _incoming_file_size(f)
    max_file = _upload_limit(p, 'upload_max_file_bytes')
    if max_file and incoming > max_file:
        _log_agent_activity(
            project_id,
            f"Upload rejected: '{f.filename}' is {incoming} B, over the "
            f"{max_file} B per-file limit")
        return jsonify({'error': 'file too large',
                        'limit_bytes': max_file,
                        'file_bytes': incoming}), 413
    quota = _upload_limit(p, 'upload_quota_bytes')
    if quota:
        used = _project_attachment_usage(p)
        if used + incoming > quota:
            _log_agent_activity(
                project_id,
                f"Upload rejected: project attachment quota exceeded "
                f"({used}+{incoming} B > {quota} B)")
            return jsonify({'error': 'project upload quota exceeded',
                            'quota_bytes': quota, 'used_bytes': used,
                            'file_bytes': incoming}), 413

    original_name = f.filename
    ext = Path(original_name).suffix.lower()
    stored_name = f'{project_id}_{item_id}_{uuid.uuid4().hex[:8]}{ext}'
    dest = UPLOADS_DIR / stored_name
    f.save(str(dest))

    att = {
        'id': str(uuid.uuid4())[:8],
        'original_name': original_name,
        'stored_name': stored_name,
        'size': dest.stat().st_size,
        'type': file_type(original_name),
        'uploaded_at': now_iso(),
    }

    item.setdefault('attachments', []).append(att)
    p['last_updated'] = now_iso()
    save_project(project_id, p)
    return jsonify({'ok': True, 'attachment': att})


@bp.route('/api/attachments/<stored_name>')
def serve_attachment(stored_name):
    """Serve an attachment file."""
    safe = Path(stored_name).name  # prevent path traversal
    att_path = UPLOADS_DIR / safe
    if not att_path.exists():
        abort(404)
    return send_untrusted_file(str(att_path))


_IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp',
               '.svg', '.ico', '.tif', '.tiff', '.avif'}


@bp.route('/api/serve-image')
def serve_image():
    """Serve an image file referenced in agent output.

    Security model (this is a localhost dashboard, but still): the
    realpath-resolved target MUST be an image extension AND must live
    under a known project working dir, the uploads dir, or the data
    root. realpath() collapses any `..` so the prefix check can't be
    escaped. Anything else 403/404/415s.
    """
    raw = (request.args.get('path') or '').strip()
    if not raw:
        abort(400)
    try:
        real = os.path.realpath(raw)
    except Exception:
        abort(400)
    if os.path.splitext(real)[1].lower() not in _IMAGE_EXTS:
        abort(415)
    if not os.path.isfile(real):
        abort(404)
    if not _image_path_allowed(real):
        abort(403)
    return send_untrusted_file(real, max_age=3600)


def _image_path_allowed(real: str) -> bool:
    """The serve-image allowlist, factored out so /api/serve-image/siblings
    (and anything else that needs to check a REALPATH-resolved image path)
    shares this instead of re-deriving it. `real` must already be
    os.path.realpath()-resolved by the caller — that's what collapses `..`
    so the prefix check below can't be escaped."""
    allowed = [str(UPLOADS_DIR), str(_DATA_ROOT)]
    try:
        for p in load_projects():
            pp = (p.get('project_path') or '').strip()
            if pp:
                # Don't let a project rooted at a filesystem/drive root (C:\, /,
                # C:\Users, /home) turn serve-image into a whole-disk image read.
                try:
                    if len(Path(os.path.realpath(pp)).parts) < 3:
                        continue
                except Exception:
                    continue
                allowed.append(pp)
    except Exception as exc:
        _log(f"[projects] loading image allowlist failed: {exc}", flush=True)
    rn = os.path.normcase(real)
    for a in allowed:
        try:
            ar = os.path.normcase(os.path.realpath(a))
        except Exception:
            continue
        if rn == ar or rn.startswith(ar + os.sep):
            return True
    return False


@bp.route('/api/serve-image/siblings')
def serve_image_siblings():
    """List the image files in the same folder as `path`, sorted by name, for
    the chat image viewer's prev/next nav. Same allowlist as /api/serve-image
    (reused via _image_path_allowed) — a folder is only listable through here
    if a single file in it would already be servable through serve_image."""
    raw = (request.args.get('path') or '').strip()
    if not raw:
        abort(400)
    try:
        real = os.path.realpath(raw)
    except Exception:
        abort(400)
    if not _image_path_allowed(real):
        abort(403)
    folder = os.path.dirname(real)
    try:
        names = os.listdir(folder)
    except Exception:
        abort(404)
    files = sorted(
        os.path.join(folder, n) for n in names
        if os.path.splitext(n)[1].lower() in _IMAGE_EXTS
        and os.path.isfile(os.path.join(folder, n))
    )
    try:
        index = next(i for i, f in enumerate(files)
                      if os.path.normcase(f) == os.path.normcase(real))
    except StopIteration:
        index = 0
    return jsonify({'files': files, 'index': index})


# Secrets denylist for /api/serve-file. Deep links are more exposed than an
# agent tool-read (logged, cached, shoulder-surfed), so obvious credential
# material is refused even when it lives inside an allowed root — matches the
# scope Ron chose (2026-07-15). basename-based; realpath is resolved first so a
# `..` can't smuggle a name past it.
_SECRET_EXTS = {'.key', '.pem', '.p12', '.pfx', '.pkcs12', '.keystore', '.jks', '.ppk'}
_SECRET_NAMES = {'id_rsa', 'id_dsa', 'id_ecdsa', 'id_ed25519', '.netrc', '.htpasswd'}


def _is_secret_file(real_path):
    name = os.path.basename(real_path)
    low = name.lower()
    if low == '.env' or low.startswith('.env.'):
        return True
    if os.path.splitext(low)[1] in _SECRET_EXTS:
        return True
    if low in _SECRET_NAMES:
        return True
    if 'credential' in low or 'secret' in low:
        return True
    return False


# Rendered inline, these types execute as a first-party document on
# Clayrune's own origin — an agent-written .html dropped into an allowlisted
# root and opened via ?inline=1 gets a real same-origin fetch() against every
# other Clayrune API (Wren, 2026-09-15 security review, blocker B; carried
# forward from clayrune/agent/37aaa8c923bb-vault-review-fixes f6a8159's
# parent c49e61e). That first version applied unconditionally and broke
# model-web-viewer's per-model HTML pages (they downloaded instead of
# rendering) — the same shape of agent-writable content the fix targeted, but
# a sanctioned one. Narrowed here (MC backlog 503edfe4) to only allow inline
# HTML/SVG/XML for a path actually served from a REGISTERED PROJECT's own
# working dir — never from UPLOADS_DIR/media (arbitrary uploaded content, more
# exposed) and never from inside ~/.clayrune (vault state) even if a
# misconfigured project_path somehow pointed there.
_INLINE_UNSAFE_TYPES = {
    'text/html', 'application/xhtml+xml', 'image/svg+xml',
    'application/xml', 'text/xml',
}

# The narrowing above decides WHETHER such a file renders inline; this decides
# what it can do once it does. Every inline response of an unsafe type gets a
# CSP `sandbox`, which gives the document an opaque origin: it can no longer
# read any Clayrune API, cookies or storage as same-origin (the SneakPeek shape,
# Noma Security 2026-10-14). connect-src never names 'self', so it cannot fire
# fetch/XHR at Clayrune at all, not even a no-cors write.
#
# _CSP_INLINE_PAGE is for HTML from a registered project's own dir (the only
# HTML that renders inline at all): scripts run, so model-web-viewer's pages
# still work — inline script, a <model-viewer> module from a CDN over https,
# the glTF embedded as a data: URL. So do a new-tab link (the new tab is an
# ordinary one, hence escape-sandbox), a download link and a picture served by
# Clayrune. Residual, stated rather than hidden: over
# the tunnel Clayrune itself is https:, so a script/img/style GET at it is
# still possible; with the opaque origin it cannot read the answer, and a
# cross-site subresource is not sent the SameSite=Lax Access cookie.
# _CSP_INLINE_DOC is for the SVG/XML this route serves inline: no script at all.
# Neither header affects an <img>: a CSP on an image response is ignored when it
# is drawn as an image. Uploads and /api/serve-image have their own policy, in
# mc/inline_safety.py.
_CSP_INLINE_PAGE = (
    "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads; "
    "default-src 'none'; "
    "script-src 'unsafe-inline' https: blob:; "
    "style-src 'unsafe-inline' https:; "
    "img-src 'self' data: blob: https:; font-src data: https:; "
    "media-src data: blob: https:; connect-src data: blob:; "
    "worker-src blob:; form-action 'none'; base-uri 'none'"
)
_CSP_INLINE_DOC = (
    "sandbox; default-src 'none'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:; form-action 'none'; base-uri 'none'"
)


def _with_served_file_csp(resp, real_path: str, allow_scripts: bool = False):
    """Attach the sandboxing CSP to an inline response whose type would render
    as an active document. Attachments (downloads) and inert types pass
    through unchanged apart from nosniff, so a mislabelled file is never
    sniffed up into HTML."""
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    # startswith, not `in`: a file NAMED attachment.html is still inline.
    if (resp.headers.get('Content-Disposition') or '').lower().startswith('attachment'):
        return resp
    ctype = (resp.mimetype or '').lower()
    guessed, _ = mimetypes.guess_type(real_path)
    if ctype in _INLINE_UNSAFE_TYPES or (guessed or '').lower() in _INLINE_UNSAFE_TYPES:
        resp.headers['Content-Security-Policy'] = (
            _CSP_INLINE_PAGE if allow_scripts and ctype in ('text/html', 'application/xhtml+xml')
            else _CSP_INLINE_DOC)
    return resp


def _clayrune_home_realpath() -> str | None:
    try:
        from mc.secrets_store import clayrune_home
        return os.path.normcase(os.path.realpath(str(clayrune_home())))
    except Exception:
        return None


@bp.route('/api/serve-file')
def serve_file():
    """Serve ANY file the agent deep-links, for local + remote consoles.

    Generalises /api/serve-image beyond images. Same realpath + prefix guard,
    but a PROJECT-SCOPED allowlist (project working dirs + uploads/media — NOT
    the whole data root, so project records/rules stay unreachable) plus a
    secrets denylist. Serves as an attachment (download) by default; ?inline=1
    lets the browser render it, except for HTML/SVG/XML outside a registered
    project's own dir — see _INLINE_UNSAFE_TYPES. Query: ?path=<abs>&inline=<0|1>.
    """
    raw = (request.args.get('path') or '').strip()
    if not raw:
        abort(400)
    try:
        real = os.path.realpath(raw)
    except Exception:
        abort(400)
    if not os.path.isfile(real):
        abort(404)
    if _is_secret_file(real):
        abort(403)
    # Allowlist: uploads + media (siblings under data/), and each project's
    # working dir. Deliberately NOT _DATA_ROOT — that would expose data/projects
    # JSON, rules, other sidecars as downloadable links. Kept as two separate
    # lists (rather than one merged list) so the inline-HTML gate below can
    # tell which kind of root actually matched.
    allowed_static = [str(UPLOADS_DIR), str(Path(_DATA_ROOT) / 'data' / 'media')]
    allowed_projects = []
    try:
        for p in load_projects():
            pp = (p.get('project_path') or '').strip()
            if not pp:
                continue
            # Same drive-root guard as serve-image: a project rooted at C:\ or /
            # must not turn this into a whole-disk read.
            try:
                if len(Path(os.path.realpath(pp)).parts) < 3:
                    continue
            except Exception:
                continue
            allowed_projects.append(pp)
    except Exception as exc:
        _log(f"[projects] loading file allowlist failed: {exc}", flush=True)
    rn = os.path.normcase(real)
    ok = False
    matched_project = False
    for a in allowed_static:
        try:
            ar = os.path.normcase(os.path.realpath(a))
        except Exception:
            continue
        if rn == ar or rn.startswith(ar + os.sep):
            ok = True
            break
    if not ok:
        for a in allowed_projects:
            try:
                ar = os.path.normcase(os.path.realpath(a))
            except Exception:
                continue
            if rn == ar or rn.startswith(ar + os.sep):
                ok = True
                matched_project = True
                break
    if not ok:
        abort(403)
    inline = request.args.get('inline') in ('1', 'true', 'yes')
    if inline:
        guessed_type, _ = mimetypes.guess_type(real)
        if (guessed_type or '').lower() in _INLINE_UNSAFE_TYPES:
            home = _clayrune_home_realpath()
            under_clayrune_home = bool(home) and (rn == home or rn.startswith(home + os.sep))
            if not matched_project or under_clayrune_home:
                inline = False
    resp = send_file(real, as_attachment=not inline,
                     download_name=os.path.basename(real), max_age=0)
    # Only HTML that passed the project-dir gate above is still inline here.
    return _with_served_file_csp(resp, real, allow_scripts=matched_project)


@bp.route('/api/project/<project_id>/backlog/<item_id>/attachments/<att_id>', methods=['DELETE'])
def delete_attachment(project_id, item_id, att_id):
    p = load_project(project_id)
    if p is None:
        return jsonify({'error': 'project not found'}), 404

    item = next((i for i in p.get('backlog', []) if i['id'] == item_id), None)
    if item is None:
        return jsonify({'error': 'item not found'}), 404

    atts = item.get('attachments', [])
    att = next((a for a in atts if a['id'] == att_id), None)
    if att is None:
        return jsonify({'error': 'attachment not found'}), 404

    att_path = UPLOADS_DIR / att['stored_name']
    if att_path.exists():
        att_path.unlink()

    item['attachments'] = [a for a in atts if a['id'] != att_id]
    p['last_updated'] = now_iso()
    save_project(project_id, p)
    return jsonify({'ok': True})


# ── Project import ────────────────────────────────────────────────────────────

def _parse_changelog(text):
    """Parse the most recent CHANGELOG.md entry into structured sections."""
    lines = text.split('\n')
    # Find first ## heading (most recent entry)
    start = None
    for i, line in enumerate(lines):
        if line.startswith('## '):
            if start is None:
                start = i
            else:
                # Hit the next entry, stop
                lines = lines[start:i]
                break
    else:
        if start is not None:
            lines = lines[start:]
        else:
            return {}

    title = lines[0].lstrip('# ').strip() if lines else ''
    sections = {}
    current_section = None
    current_lines = []

    for line in lines[1:]:
        if line.startswith('### '):
            if current_section:
                sections[current_section] = current_lines
            current_section = line.lstrip('# ').strip().lower()
            current_lines = []
        elif current_section:
            stripped = line.strip()
            if stripped and stripped != '---':
                # Remove leading "- " or "* "
                if stripped.startswith('- ') or stripped.startswith('* '):
                    stripped = stripped[2:]
                if stripped:
                    current_lines.append(stripped)

    if current_section:
        sections[current_section] = current_lines

    return {'title': title, 'sections': sections}


@bp.route('/api/project/<project_id>/import', methods=['POST'])
def import_from_project(project_id):
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404

    pp = p.get('project_path', '')
    if not pp or not Path(pp).is_dir():
        return jsonify({'error': 'project_path not set or invalid'}), 400

    imported = {}

    # Parse CHANGELOG.md
    changelog_path = Path(pp) / 'CHANGELOG.md'
    if changelog_path.exists():
        parsed = _parse_changelog(changelog_path.read_text(encoding='utf-8'))
        sections = parsed.get('sections', {})
        title = parsed.get('title', '')

        # Done → activity log entries
        done_items = sections.get('done', [])
        if done_items:
            log = p.setdefault('activity_log', [])
            ts = now_iso()
            for item in done_items:
                if not any(e.get('msg') == item for e in log):
                    log.insert(0, {'ts': ts, 'msg': item})
            p['activity_log'] = log[:50]
            imported['activity_log'] = len(done_items)

        # State → description
        state_items = sections.get('state', [])
        if state_items:
            p['description'] = '\n'.join(state_items)
            imported['description'] = True

        # Next → backlog + next_action
        next_items = sections.get('next', [])
        if next_items:
            p['next_action'] = next_items[0]
            backlog = p.setdefault('backlog', [])
            existing_texts = {i['text'] for i in backlog}
            added = 0
            for item in next_items:
                if item not in existing_texts:
                    backlog.insert(0, {
                        'id': str(uuid.uuid4())[:8],
                        'text': item,
                        'priority': 'normal',
                        'status': 'open',
                        'created_at': now_iso(),
                        'done_at': None,
                        'source': 'changelog',
                        'attachments': [],
                    })
                    added += 1
            imported['backlog'] = added

        # Title → current_task if present
        if title and not p.get('current_task'):
            p['current_task'] = title
            imported['current_task'] = True

    p['last_updated'] = now_iso()
    save_project(project_id, p)
    return jsonify({'ok': True, 'imported': imported})


# ── Rules endpoints ─────────────────────────────────────────────────────────

def _validate_project_path(pp):
    """Ensure path is under PROJECTS_BASE to prevent traversal."""
    try:
        resolved = Path(pp).resolve()
        return resolved.is_relative_to(PROJECTS_BASE.resolve())
    except Exception:
        return False


@bp.route('/api/project/<project_id>/rules')
def get_rules(project_id):
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404

    agent_rules = ''
    pp = p.get('project_path', '')
    if pp and _validate_project_path(pp):
        agent_path = Path(pp) / 'AGENT_RULES.md'
        if agent_path.exists():
            agent_rules = agent_path.read_text(encoding='utf-8')

    shared_rules = ''
    if SHARED_RULES_PATH.exists():
        shared_rules = SHARED_RULES_PATH.read_text(encoding='utf-8')

    return jsonify({'agent_rules': agent_rules, 'shared_rules': shared_rules})


@bp.route('/api/project/<project_id>/rules', methods=['PUT'])
def save_rules(project_id):
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'project not found'}), 404

    pp = p.get('project_path', '')
    if not pp or not _validate_project_path(pp):
        return jsonify({'error': 'project_path not set or invalid'}), 400

    data = request.get_json() or {}
    agent_rules = data.get('agent_rules')
    if agent_rules is None:
        return jsonify({'error': 'agent_rules required'}), 400

    agent_path = Path(pp) / 'AGENT_RULES.md'
    agent_path.write_text(agent_rules, encoding='utf-8')
    return jsonify({'ok': True})


@bp.route('/api/rules/shared')
def get_shared_rules():
    content = ''
    if SHARED_RULES_PATH.exists():
        content = SHARED_RULES_PATH.read_text(encoding='utf-8')
    return jsonify({'shared_rules': content})


@bp.route('/api/rules/shared', methods=['PUT'])
def save_shared_rules():
    data = request.get_json() or {}
    content = data.get('shared_rules')
    if content is None:
        return jsonify({'error': 'shared_rules required'}), 400

    SHARED_RULES_PATH.parent.mkdir(parents=True, exist_ok=True)
    SHARED_RULES_PATH.write_text(content, encoding='utf-8')
    return jsonify({'ok': True})


# ── Memory endpoints ────────────────────────────────────────────────────────
# Editor-CRUD only (the 1.9 scoping call): raw read/replace/append over the
# file at _get_memory_path. The locked managed-region writers
# (_commit_managed_entry / _condense_apply / _get_mem_write_lock) are NOT
# touched and stay in server.py — see CLAUDE.md memory-system rules.
#
# PUT and POST are the only two write paths into MEMORY.md with NO byte-cap
# awareness at all (MC-917): they write straight to disk with no lock and no
# size check, unlike every other writer in mc/memory.py. That makes them the
# right (and only necessary) place for a HARD refusal — a human editing via
# the Settings UI or an agent calling /memory/append gets a synchronous
# response it can act on in the same turn. See mc.memory._enforce_index_cap.

def _index_cap_error(ex):
    """MemoryCapExceeded -> the 413 JSON body: the numbers plus a
    consolidation path the caller can actually take before retrying."""
    body = {
        'error': 'index budget exceeded',
        'current_bytes': ex.current_bytes,
        'budget_bytes': ex.budget_bytes,
        'overflow_bytes': ex.overflow_bytes,
        'consolidate': (
            'Trim or merge curated pointer lines, or move detail into a '
            'topic file in the memory dir and leave a one-line pointer here '
            '(the existing MEMORY.md convention), then retry.'),
    }
    if getattr(ex, 'detail', ''):
        # MC-1134: under the byte budget, over what the Claude CLI loads.
        body['detail'] = ex.detail
    return body

def _index_nul_error(p, what):
    """The 409 body: MEMORY.md must never gain or keep NUL bytes (MC-1085).
    Logged so the refusal is visible server-side, not just to the caller."""
    _log(f"[memory] {p.get('id', '')}: refusing MEMORY.md write; {what}")
    return {
        'error': 'MEMORY.md NUL bytes refused',
        'detail': what,
        'guidance': (
            'NUL bytes mean the index was zero-filled by a crash or the '
            'content is corrupt. Restore the index from a backup, or PUT '
            'clean content (which replaces the file) - do not append.'),
    }

@bp.route('/api/project/<project_id>/memory')
def get_memory(project_id):
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'not found'}), 404
    mem_path = _get_memory_path(p)
    content = ''
    if mem_path.exists():
        content = mem_path.read_text(encoding='utf-8')
    return jsonify({'content': content, 'path': str(mem_path)})

@bp.route('/api/project/<project_id>/memory', methods=['PUT'])
def save_memory(project_id):
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'not found'}), 404
    data = request.get_json() or {}
    content = data.get('content')
    if content is None:
        return jsonify({'error': 'content required'}), 400
    from mc import memory as _mem
    nuls = _mem._index_nul_count(content)
    if nuls:
        return jsonify(_index_nul_error(p, f'the submitted content holds {nuls} NUL bytes')), 409
    mem_path = _get_memory_path(p)
    try:
        _mem._enforce_index_cap(content, mem_path)
    except _mem.MemoryCapExceeded as ex:
        return jsonify(_index_cap_error(ex)), 413
    mem_path.parent.mkdir(parents=True, exist_ok=True)
    # Same leaf lock the scribe/condense writers hold, and an atomic write:
    # a bare write_text truncates in place (MC-1085).
    with _mem._get_mem_write_lock(project_id):
        _atomic_write_text(mem_path, content)
    return jsonify({'ok': True})

@bp.route('/api/project/<project_id>/memory/append', methods=['POST'])
def append_memory(project_id):
    p = load_project(project_id)
    if not p:
        return jsonify({'error': 'not found'}), 404
    data = request.get_json() or {}
    content = (data.get('content') or '').strip()
    if not content:
        return jsonify({'error': 'content required'}), 400
    from mc import memory as _mem
    nuls = _mem._index_nul_count(content)
    if nuls:
        return jsonify(_index_nul_error(p, f'the submitted content holds {nuls} NUL bytes')), 409
    mem_path = _get_memory_path(p)
    mem_path.parent.mkdir(parents=True, exist_ok=True)
    # Read-modify-write under the scribe's leaf lock so a concurrent
    # commit/condense cannot interleave with it (MC-1085).
    with _mem._get_mem_write_lock(project_id):
        existing = ''
        if mem_path.exists():
            raw = mem_path.read_text(encoding='utf-8')
            nuls = _mem._index_nul_count(raw)
            if nuls:
                return jsonify(_index_nul_error(
                    p, f'MEMORY.md on disk holds {nuls} NUL bytes')), 409
            existing = raw.rstrip()
        # MC-1266: this route is the agent-facing append, so what it adds is
        # machine-written. Each line of `content` goes in through the one
        # guarded append (mc/memory_index_guard.py): stamped, shortened to
        # the line limit, left out when the index already carries it, and
        # with the oldest stamped lines moved to the fold file first when the
        # index would go over budget. `require_fit` keeps MC-917: if the new
        # lines still cannot fit, nothing is written and the caller gets the
        # numbers.
        res = _index_guard.guarded_append(
            existing, content.splitlines(),
            fold_path=_index_guard.fold_path_for(mem_path),
            budget=_mem._index_byte_cap(), target=_mem._index_byte_floor(),
            tokens=_mem._mem_tokens, require_fit=True, project_id=project_id)
        outcome = {
            'added': len(res.added),
            'folded_out': len(res.folded),
            'shortened': [{'line': short, 'full_text_in': res.fold_file}
                          for _full, short in res.shortened],
            'duplicates': [{'line': ln, 'existing': ex.strip()[:400]}
                           for ln, ex in res.duplicates],
            'too_long': [ln[:200] for ln in res.too_long],
        }
        if res.error:
            return jsonify({'error': 'index append failed',
                            'detail': res.error}), 500
        if res.no_room:
            return jsonify(_index_cap_error(
                _mem.MemoryCapExceeded(*(res.over_budget or (0, 0, 0))))), 413
        if not res.added:
            if not (res.duplicates or res.too_long):
                return jsonify({'error': 'content required'}), 400
            if res.duplicates:
                return jsonify({
                    'error': 'duplicate index line', **outcome,
                    'guidance': (
                        'The index already holds this. Leave it, or replace '
                        'the existing line through PUT /memory.'),
                }), 409
            return jsonify({
                'error': 'index line too long', **outcome,
                'limit_bytes': _index_guard.LINE_BYTE_CAP,
                'guidance': (
                    'The line could not be cut to the limit without losing a '
                    'link. Put the detail in a topic file and append a short '
                    'line that names it.'),
            }), 413
        _atomic_write_text(mem_path, res.text)
    return jsonify({'ok': True, **outcome})


# ── Project order ────────────────────────────────────────────────────────────

@bp.route('/api/projects/order', methods=['POST', 'OPTIONS'])
def save_project_order():
    if request.method == 'OPTIONS':
        return '', 204
    data = request.get_json()
    if not data or 'order' not in data:
        return jsonify({'error': 'order array required'}), 400
    order = data['order']
    # Ids from the body become file paths below; refuse the request, before any
    # write, if one is not a plain id (MC-1179 P54). None is a spacer.
    if not isinstance(order, list) or not all(
            pid is None or is_plain_project_id(pid) for pid in order):
        return jsonify({'error': 'order must be a list of project ids or null'}), 400
    # Save full grid layout (with nulls for spacers)
    layout_path = DATA_DIR.parent / 'grid_layout.json'
    write_json_atomic(layout_path, {'order': order}, indent=2, ensure_ascii=False)
    # Update display_order on each project
    for i, project_id in enumerate(order):
        if project_id is None:
            continue
        # One field per record, applied to the record re-read under its lock:
        # this loop touches every project and must not carry stale backlogs.
        mutate_project(project_id, lambda p, i=i: p.__setitem__('display_order', i) or True)
    return jsonify({'ok': True})

@bp.route('/api/grid-layout')
def get_grid_layout():
    layout_path = DATA_DIR.parent / 'grid_layout.json'
    if layout_path.exists():
        try:
            return jsonify(json.loads(layout_path.read_text(encoding='utf-8')))
        except Exception as exc:
            _log(f"[projects] reading grid layout failed: {exc}", flush=True)
    return jsonify({'order': []})
