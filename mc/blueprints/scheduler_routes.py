"""Scheduler family — blueprint 1.13 (MODERNIZATION_PLAN.md).

Moved VERBATIM from server.py (app-to-bp route-decorator swap is the only
edit applied to the moved text, plus the single Phase-2 obs.heartbeat line in
_scheduler_loop). 6 routes:

  * POST /api/schedule/<id>/run-now  (schedule_run_now)
  * GET  /api/schedule/<id>/runs     (schedule_runs)
  * GET  /api/schedules              (get_schedules)
  * POST /api/schedules              (create_schedule)
  * PUT  /api/schedules/<id>         (update_schedule)
  * DEL  /api/schedules/<id>         (delete_schedule)

Plus the `## -- Scheduled Tasks --` section: cron parser
(_parse_cron_field/_next_cron_match), _compute_next_run, the background
_scheduler_loop (which ALSO drives GitHub auto-sync, code-sync auto-fetch,
stale-session purge, and the process-tracker liveness sweep — all moved
verbatim with it), _start_scheduler (thread-start-once, daemon thread named
'scheduler'), the schedule continuation helpers
(_latest_claude_sid_for_schedule, _latest_session_id_for_schedule,
_newest_run_session_id_for_schedule, _scheduled_run_marker,
_scheduled_continue), and the schedules store (_load_schedules/_save_schedules).

_scheduler_stop lives in mc/state.py since Phase 0 — imported, not moved.

Phase 2: _scheduler_loop heartbeats as 'scheduler' in /api/system/loops (the
only intentional behavior addition; everything else is byte-verbatim).

THE LOAD-BEARING NOTE: _dispatch_agent_internal (the run-now + cron dispatch
path) is wired in from agent_routes (1.12); the scheduler never imports the
memory/scribe/condense machinery. github_sync/project_sync are imported
directly (top-level modules, the 1.3/1.11 precedent) — their register() wiring
stays in server.py.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from pathlib import Path
import copy
import json
import os
import sys
import threading
import time as _time
import uuid

from mc import api_credits_session as _credits_session
from mc import native_chat_freshness as _native_chat_freshness
from flask import Blueprint, jsonify, request

from mc import obs, regular_chat as _regular_chat
from mc import state
from mc.lead_checkin import tick as _lead_checkin_tick
from mc.atomic_json import read_text_with_retry, write_json_atomic
from mc.core import _log, now_iso
from mc.state import (
    _scheduler_stop,
    agent_sessions,
    process_tracker_lock,
    terminal_lock,
    terminal_sessions,
    tracked_processes,
)

# Top-level sync modules (no Flask dep, no import side effects — verified);
# their register() wiring stays in server.py. Same module object via sys.modules.
import mc.github_sync as _gh_sync
import mc.project_sync as _proj_sync
import mc.distiller as _distiller           # exploration read-floor (steward cycle refresh)
from mc import workflows as _wf             # MC-871 Q4: a schedule may invoke a workflow run
from mc import workflow_human_gate as _wf_gate  # MC-1188: human-only workflow schedule/run
from mc import memory as _mem            # memory read-floor (steward cycle refresh)
from mc import isolated_launch as _isolated_launch  # MC-1165 r6: typed revival refusal
from mc import engine_fallback as _engine_fallback  # MC-961: blocked-run pointer on a timer fire
from mc import engine_pace_dispatch as _engine_pace_dispatch  # usage reader for run conditions
from mc import schedule_conditions as _schedule_conditions    # "spend leftover weekly allowance"
from mc import schedule_skip_log as _skip_log                 # skipped ticks, shown in Runs
from mc import schedule_delivery_failure as _delivery_failure
from mc import schedule_claims as _claims
from mc.triggered_turns import SCHEDULED_LABEL, user_turn_line
from mc import steward_role_model as _role_model, steward_role_writes as _role_writes
from mc import steward_role_dispatch as _role_dispatch
from mc import steward_role_channel as _role_channel
from mc.blueprints.push_mobile import _notify_push  # MC-961: same pointer, the notify/inbox surface
from steward import core as _steward_core  # cycle-task builder + skills delta
# NOTE: `steward.core` is a leaf (no Flask, no blueprint imports), so this does
# NOT create a cycle with mc.blueprints.steward_routes, which imports THIS
# module. Do not import steward_routes here.

bp = Blueprint('scheduler_routes', __name__)

# -- wired by server.py (see wire()) ------------------------------------------
# SCHEDULES_PATH is a server.py module constant -> wired placeholder (the 1.7
# SESSION_LABELS_PATH pattern). The rest are cross-family call seams.
SCHEDULES_PATH: Path = None  # type: ignore[assignment]
load_project: Callable[[str], Optional[dict]] = None  # type: ignore[assignment]
save_project: Callable[[str, dict], Any] = None  # type: ignore[assignment]
load_projects: Callable[[], list] = None  # type: ignore[assignment]
_log_agent_activity: Callable[[str, str], Any] = None  # type: ignore[assignment]
# agent-dispatch family (re-homed onto _bp_agent at 1.12):
_dispatch_agent_internal: Callable[..., str] = None  # type: ignore[assignment]
_load_agent_log: Callable[[str], list] = None  # type: ignore[assignment]
_enrich_run_entries: Callable[[list], list] = None  # type: ignore[assignment]
get_manager: Callable[[str], Any] = None  # type: ignore[assignment]
all_managers: Callable[[], list] = None  # type: ignore[assignment]
_pid_is_alive: Callable[[int], bool] = None  # type: ignore[assignment]
_revive_from_agent_log: Callable[..., bool] = None  # type: ignore[assignment]
_revive_non_claude_from_agent_log: Callable[..., Any] = None  # type: ignore[assignment]
_record_usage_breakdown_turn_started: Optional[Callable[[dict], Any]] = None
_isolated_resume_kwargs: Callable[..., dict] = None  # type: ignore[assignment]  # MC-1165 r7


def wire(*, schedules_path, load_project_fn, load_projects_fn,
         log_agent_activity_fn, dispatch_agent_internal_fn, load_agent_log_fn,
         enrich_run_entries_fn, get_manager_fn, all_managers_fn,
         pid_is_alive_fn, revive_from_agent_log_fn,
         revive_non_claude_from_agent_log_fn, save_project_fn=None,
         record_usage_breakdown_turn_started_fn=None,
         isolated_resume_kwargs_fn=None):
    """Late-bind cross-family deps. Called once by server.py before
    register_blueprint + _start_scheduler()."""
    global SCHEDULES_PATH, load_project, save_project, load_projects, _log_agent_activity
    global _dispatch_agent_internal, _load_agent_log, _enrich_run_entries
    global get_manager, all_managers, _pid_is_alive, _revive_from_agent_log
    global _revive_non_claude_from_agent_log, _record_usage_breakdown_turn_started
    global _isolated_resume_kwargs
    _isolated_resume_kwargs = isolated_resume_kwargs_fn  # type: ignore[assignment]
    SCHEDULES_PATH = schedules_path
    load_project = load_project_fn
    save_project = save_project_fn  # type: ignore[assignment]  # optional kwarg (steward cycle stamp)
    load_projects = load_projects_fn
    _log_agent_activity = log_agent_activity_fn
    _dispatch_agent_internal = dispatch_agent_internal_fn
    _load_agent_log = load_agent_log_fn
    _enrich_run_entries = enrich_run_entries_fn
    get_manager = get_manager_fn
    all_managers = all_managers_fn
    _pid_is_alive = pid_is_alive_fn
    _revive_from_agent_log = revive_from_agent_log_fn
    _revive_non_claude_from_agent_log = revive_non_claude_from_agent_log_fn
    _record_usage_breakdown_turn_started = record_usage_breakdown_turn_started_fn


def steward_role_lifecycle(project: dict, schedule: dict, event: str, detail: dict) -> str:
    """SR-3 channel gate; child drain and journaling remain in their services."""
    return _role_channel.require_ready(project, schedule, event, detail)


def _load_schedules():
    if SCHEDULES_PATH.exists():
        try:
            return json.loads(read_text_with_retry(SCHEDULES_PATH))
        except Exception as e:
            # Still reads as "no schedules" (callers tolerate that). One that
            # would save the empty answer back reads with
            # steward_role_writes._schedules, which raises instead.
            _log(f"[scheduler] schedules file unreadable, treating as empty: {e}", flush=True)
    return []

def _save_schedules(schedules):
    SCHEDULES_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(SCHEDULES_PATH, schedules, indent=2, ensure_ascii=False)


# ── One-fire-per-slot claim (MC-909, MC-1284) ────────────────────────────────
# The mechanism is mc/schedule_claims.py; only the directory is decided here.
# Resolved lazily: SCHEDULES_PATH is injected by wire() and is still None at
# import time, so this cannot be a module-level constant.
CLAIMS_DIR = None


def _claims_dir():
    return CLAIMS_DIR or (SCHEDULES_PATH.parent / '.schedule_claims')


def _claim_slot(sched_id, slot):
    """True if THIS process may dispatch (sched_id, slot). A True answer must
    be followed by _settle_slot once the fire is dealt with."""
    return _claims.claim(_claims_dir, sched_id, slot)


def _settle_slot(sched_id, slot):
    _claims.settle(sched_id, slot)


def _prune_claims(keep_days=7):
    _claims.prune(_claims_dir, keep_days)


# ── Scheduled Tasks ──────────────────────────────────────────────────────────


def _parse_cron_field(field, min_val, max_val):
    """Parse a single cron field into a set of valid integers."""
    values = set()
    for part in field.split(','):
        part = part.strip()
        if '/' in part:
            base, step = part.split('/', 1)
            step = int(step)
            if base == '*':
                start, end = min_val, max_val
            elif '-' in base:
                start, end = (int(x) for x in base.split('-', 1))
            else:
                start, end = int(base), max_val
            for v in range(start, end + 1, step):
                if min_val <= v <= max_val:
                    values.add(v)
        elif part == '*':
            values.update(range(min_val, max_val + 1))
        elif '-' in part:
            lo, hi = (int(x) for x in part.split('-', 1))
            values.update(range(lo, hi + 1))
        else:
            v = int(part)
            if min_val <= v <= max_val:
                values.add(v)
    return values


def _next_cron_match(cron_expr, after_dt):
    """Find the next datetime matching a 5-field cron expression after after_dt.
    Fields: minute hour day-of-month month day-of-week (0/7=Sun)."""
    fields = cron_expr.strip().split()
    if len(fields) != 5:
        return None
    try:
        minutes = _parse_cron_field(fields[0], 0, 59)
        hours = _parse_cron_field(fields[1], 0, 23)
        doms = _parse_cron_field(fields[2], 1, 31)
        months = _parse_cron_field(fields[3], 1, 12)
        dows_raw = _parse_cron_field(fields[4], 0, 7)
        dows = {d % 7 for d in dows_raw}  # Normalize 7 -> 0 (both = Sunday)
    except Exception:
        return None
    dom_any = fields[2] == '*'
    dow_any = fields[4] == '*'
    candidate = after_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = after_dt + timedelta(days=366)
    while candidate <= end:
        if candidate.month not in months:
            if candidate.month == 12:
                candidate = candidate.replace(year=candidate.year + 1, month=1, day=1, hour=0, minute=0)
            else:
                candidate = candidate.replace(month=candidate.month + 1, day=1, hour=0, minute=0)
            continue
        # cron dow: 0=Sun,1=Mon..6=Sat; Python weekday(): 0=Mon..6=Sun
        py_dow = (candidate.weekday() + 1) % 7
        if dom_any and dow_any:
            day_ok = True
        elif dom_any:
            day_ok = py_dow in dows
        elif dow_any:
            day_ok = candidate.day in doms
        else:
            day_ok = candidate.day in doms or py_dow in dows
        if not day_ok:
            candidate = candidate.replace(hour=0, minute=0) + timedelta(days=1)
            continue
        if candidate.hour not in hours:
            candidate += timedelta(hours=1)
            candidate = candidate.replace(minute=0)
            continue
        if candidate.minute not in minutes:
            candidate += timedelta(minutes=1)
            continue
        return candidate
    return None


# ── Local wall time across clock changes ─────────────────────────────────────
# `datetime.now().astimezone()` attaches the offset in force NOW, as a fixed
# offset. Adding days to that kept today's offset, so a slot past a clock
# change came out an hour wrong. MEASURED 2026-10-27 (US Pacific host): every
# daily/weekly/cron row fired twice at its first slot after clocks went back
# (an hour early, then on time) and an hour late after they went forward.
# The fix: all calendar arithmetic is on NAIVE wall time, and each candidate
# gets the offset valid on its own date only when it is converted to UTC.
#
# Two rules, both as Vixie cron does it:
#   * Repeated hour (clocks go back; 01:00-01:59 happens twice): a wall time
#     fires ONCE, at its first occurrence. A cron row whose hour field is '*'
#     is therefore idle through the second pass of that hour.
#   * Skipped hour (clocks go forward; 02:00-02:59 never happens): a wall time
#     inside it fires once, at the first valid minute after the gap (03:00).
#
# None = the host's own zone, which needs no tzdata (the product venv has
# none, so zoneinfo cannot load America/Los_Angeles there). Tests set a tzinfo.
_LOCAL_TZ = None


def _now_utc():
    """The scheduler's idea of now, tz-aware UTC. A seam for tests."""
    return datetime.now(timezone.utc)


def _utc_to_wall(dt_utc):
    """Aware datetime -> naive local wall time."""
    local = dt_utc.astimezone(_LOCAL_TZ) if _LOCAL_TZ else dt_utc.astimezone()
    return local.replace(tzinfo=None, fold=0)


def _wall_to_utc(wall):
    """Naive local wall time -> aware UTC, per the two rules above.

    fold=0 picks the FIRST occurrence of a repeated wall time. A wall time in
    a skipped hour does not round-trip, so it moves to the first minute that
    does, which is the end of the gap.
    """
    probe = wall.replace(tzinfo=None, fold=0)
    for _ in range(24 * 60):        # no real gap is longer than a few hours
        aware = probe.replace(tzinfo=_LOCAL_TZ) if _LOCAL_TZ else probe.astimezone()
        utc = aware.astimezone(timezone.utc)
        if _utc_to_wall(utc) == probe:
            return utc
        probe = probe.replace(second=0, microsecond=0) + timedelta(minutes=1)
    aware = wall.replace(tzinfo=_LOCAL_TZ) if _LOCAL_TZ else wall.astimezone()
    return aware.astimezone(timezone.utc)


def _reconcile_wall_clock_rows(schedules, now=None):
    """Re-derive future next_run values on daily/weekly/cron rows. -> ids changed.

    Rows stored before the wall-time fix carry the offset in force when they
    were computed, so a slot past a clock change sits an hour off; left alone,
    such a row fires early once and then again on time. Only rows whose stored
    next_run is still in the FUTURE are touched: a past one is a missed fire
    and must still catch up on restart, as it always has. For a correct row
    this is a no-op, because no slot has passed between the time it was
    computed and now, so recomputing from now gives the same slot.
    """
    now = now or _now_utc()
    changed = []
    for sched in schedules:
        if not sched.get('enabled', True):
            continue
        if sched.get('schedule_type') not in ('daily', 'weekly', 'cron'):
            continue
        stored = sched.get('next_run') or ''
        try:
            dt = datetime.fromisoformat(stored.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if dt <= now:
            continue
        fresh = _compute_next_run(sched)
        if fresh and fresh != stored:
            _log(f"[scheduler] {sched.get('id')}: next_run {stored} -> {fresh} "
                 f"(re-derived on local wall time)")
            sched['next_run'] = fresh
            changed.append(sched.get('id'))
    return changed


# Every type `_compute_next_run` can actually schedule. Keep the two in step —
# a type listed here that it cannot compute is an enabled schedule that never
# fires, and a type it can compute that is missing here is rejected at create.
SCHEDULE_TYPES = frozenset({'once', 'daily', 'weekly', 'interval', 'cron'})

_DAY_NAMES = {
    'mon': 1, 'monday': 1, 'tue': 2, 'tues': 2, 'tuesday': 2,
    'wed': 3, 'weds': 3, 'wednesday': 3, 'thu': 4, 'thur': 4, 'thurs': 4,
    'thursday': 4, 'fri': 5, 'friday': 5, 'sat': 6, 'saturday': 6,
    'sun': 7, 'sunday': 7,
}


def _normalize_days(days):
    """`days` -> a set of ISO weekdays (1=Mon..7=Sun). Unknown entries dropped.

    Accepts names as well as numbers because nothing tells a caller which one
    to send. The API reference an agent reads every prompt documents `days` as
    a bare list, and the two rows that existed when this was written disagreed
    with each other — one held `[1]`, the other `["sunday"]`. Silently ignoring
    the string form meant the schedule ran on no day at all.
    """
    out = set()
    for d in (days or []):
        if isinstance(d, bool):
            continue
        if isinstance(d, int):
            if 1 <= d <= 7:
                out.add(d)
            continue
        n = _DAY_NAMES.get(str(d).strip().lower())
        if n:
            out.add(n)
        else:
            try:
                v = int(str(d).strip())
                if 1 <= v <= 7:
                    out.add(v)
            except Exception:
                pass
    return out


def _compute_next_run(schedule):
    """Compute the next run time for a schedule. Returns UTC ISO string or None.

    Time-of-day fields ("daily" `time` and "cron" expressions) are interpreted
    in the host's LOCAL timezone — the user enters "09:00" meaning their wall
    clock, not UTC. The returned ISO string is normalized to UTC (with `Z`
    suffix) so the scheduler loop and storage stay tz-agnostic.

    Storage choice: ISO+Z is what the loop's `now > next_run` comparison and
    the frontend's `new Date(...)` call both expect. The frontend already
    displays `next_run` via `d.getHours()` / `d.getMinutes()` which auto-
    converts to local — so the user sees their wall clock end-to-end.
    """
    stype = schedule.get('schedule_type', 'once')
    # Calendar arithmetic is done on naive local WALL time, and each candidate
    # gets the offset valid on its own date (see _wall_to_utc). Never add days
    # to an aware local time: that keeps today's offset across a clock change.
    now_utc = _now_utc()
    now_wall = _utc_to_wall(now_utc)

    def _to_utc_z(dt):
        """Normalize a tz-aware datetime to a UTC ISO 8601 string with Z."""
        return dt.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')

    if stype == 'once':
        run_at = schedule.get('run_at', '')
        if not run_at:
            return None
        try:
            dt = datetime.fromisoformat(run_at.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return _to_utc_z(dt) if dt > now_utc else None
        except Exception:
            return None

    elif stype in ('daily', 'weekly'):
        # 'weekly' shares this branch: it is daily-restricted-to-days. It used
        # to fall off the end of this function to `return None`, which is a
        # SILENT death — the row stores fine, the API returns 201, the UI shows
        # enabled, and it never runs. Measured 2026-08-24: the weekly MEMORY
        # HEALTH CHECK had been enabled with next_run null and zero runs ever.
        # The type is in the API reference every agent reads, so agents kept
        # choosing it; only the UI (daily/interval/once/cron) never offered it.
        time_str = schedule.get('time', '09:00')
        days = _normalize_days(schedule.get('days'))
        try:
            h, m = int(time_str.split(':')[0]), int(time_str.split(':')[1])
        except Exception:
            h, m = 9, 0
        # A weekly schedule with no usable day would silently become daily,
        # which is 7x the runs the caller asked for. Monday is the arbitrary
        # part; running-something-weekly is what they actually asked for.
        if stype == 'weekly' and not days:
            _log(f"[scheduler] weekly schedule {schedule.get('id')} has no valid "
                 f"days ({schedule.get('days')!r}); defaulting to Monday")
            days = {1}
        # Build candidates in local WALL time (matches the user's input intent).
        for offset in range(8):
            wall = now_wall.replace(hour=h, minute=m, second=0, microsecond=0) \
                           + timedelta(days=offset)
            if days and wall.isoweekday() not in days:
                continue
            candidate = _wall_to_utc(wall)
            if candidate <= now_utc:
                continue
            return _to_utc_z(candidate)
        return None

    elif stype == 'interval':
        interval_min = schedule.get('interval_minutes', 60)
        if interval_min <= 0:
            return None
        last_run = schedule.get('last_run', '')
        if last_run:
            try:
                last_dt = datetime.fromisoformat(last_run.replace('Z', '+00:00'))
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                nxt = last_dt + timedelta(minutes=interval_min)
                if nxt <= now_utc:
                    nxt = now_utc + timedelta(seconds=5)
                return _to_utc_z(nxt)
            except Exception:
                pass
        return _to_utc_z(now_utc + timedelta(seconds=5))

    elif stype == 'cron':
        expr = schedule.get('cron_expr', '')
        if not expr:
            return None
        # Cron fields are also local-time-of-day per user intent. Match on
        # naive wall time, then convert each match with its own date's offset.
        # A match can land at or before now in UTC (the second pass of a
        # repeated hour, or several gap minutes moved to the same end-of-gap
        # instant), so keep stepping past those.
        after = now_wall
        for _ in range(200):
            nxt = _next_cron_match(expr, after)
            if not nxt:
                return None
            utc = _wall_to_utc(nxt)
            if utc > now_utc:
                return _to_utc_z(utc)
            after = nxt
        return None

    # The failure that hid 'weekly' for as long as it did: an unhandled type
    # returned None indistinguishably from "this once-schedule is in the past",
    # so an enabled row simply never fired and nothing anywhere said why.
    _log(f"[scheduler] schedule {schedule.get('id')} has unknown "
         f"schedule_type {stype!r}; it will never run")
    return None


# _scheduler_stop moved to mc/state.py (Phase 0).


def _steward_cycle_running(project_id):
    """True if a steward cycle is still in flight for this project.

    The stdin-append path (_scheduled_continue) has its own busy check, which
    is what stops cadence ticks from piling overlapping turns onto one thread.
    The respawn path skips that function, so it must not skip the guard: a cold
    respawn while the prior cycle is still working would run two stewards over
    the same worktree.
    """
    for s in agent_sessions.values():
        if (s.get('project_id') == project_id
                and s.get('status') == 'running'
                and not s.get('housekeeping')):
            return True
    return False


def _steward_cycle_task(project_id):
    """Rebuild a steward's cycle prompt at fire time. Returns (task, respawn).

    Two things a long-running steward could not see before this:

      1. LEARNING. Its prompt was frozen into the schedule row at enable time.
         The refresh block (below) rides in the TASK TEXT so it reaches even
         the cheap stdin-append continue path — a LIVE process whose system
         prompt cannot change mid-flight. (Historical note: this block predates
         the 2026-07-11 fix that re-appends context on `-r` respawns; it stays
         because the no-respawn stdin path still has no other channel.)

      2. SKILLS. The CLI discovers skills from disk at PROCESS SPAWN. The cheap
         continue path appends the next cycle to a LIVE process's stdin, so a
         skill promoted between cycles would never load. `respawn=True` tells the
         caller to take the cold `-r` path instead — same conversation, same
         thread, fresh process that re-reads the skills dir. We only pay that
         (a KV-cache miss) when there is genuinely a new skill to pick up.

    _UNATTENDED_LOOP_RULE holds: the exploration read-floor is queried with
    consumer_unattended=True, so the steward is fed only interactive-origin
    artifacts. Its OWN output reaches it the long way round — via a human
    promoting it, which turns it into a skill on disk, which (1) and (2) then
    deliver. A human stays on one side of the loop.
    """
    p = load_project(project_id)
    if not p:
        return None
    charter = _steward_core.find_charter(p)
    since = (p.get('steward_last_cycle_at') or '').strip()
    blocks = []

    new_skills = _steward_core.new_skills_since(p, since) if since else []
    if new_skills:
        lines = "\n".join(
            f"  • {s['name']} [{s['scope']}] — {s['description']}"
            for s in new_skills[:10])
        blocks.append(
            "--- NEW SKILLS SINCE YOUR LAST CYCLE (now loaded; use them) ---\n"
            + lines)

    # Task-relevant memory + prior explorations, recomputed per cycle.
    objective = _steward_core.get_objective(p) or ''
    if objective:
        try:
            hits = _mem._memory_search(
                p, objective,
                int(state.CONFIG.get('read_floor_topk', 6) or 6),
                expand=int(state.CONFIG.get('read_floor_link_expand', 2) or 0),
                consumer_unattended=True)  # _UNATTENDED_LOOP_RULE
            if hits:
                blocks.append(
                    "--- RELEVANT MEMORY (auto-surfaced for your charter; use "
                    "the mc-memory-search skill to dig deeper) ---\n"
                    + "\n".join(
                        f"  • [{h['file']}] {h['snippet']}" if not h.get('via')
                        else (f"  • [{h['file']}] (linked from {h['via']}) "
                              f"{h['snippet']}")
                        for h in hits))
        except Exception as e:
            _log(f"[steward] memory read-floor failed for {project_id}: {e}")
        # Honour the readback kill switch here too — a switch that the agent
        # path obeys but the steward path ignores is not a kill switch.
        try:
            expl = _distiller.exploration_read_floor(
                project_id, objective,
                int(state.CONFIG.get('exploration_read_floor_topk', 2) or 2),
                consumer_unattended=True,   # _UNATTENDED_LOOP_RULE
            ) if state.CONFIG.get('exploration_readback_enabled', True) else []
            if expl:
                blocks.append(
                    "--- RELEVANT PAST EXPLORATIONS (read the full file before "
                    "re-deriving) ---\n" + "\n".join(
                        f"  • [{e['scope']}] {e['snippet']}  (full: {e['path']})"
                        for e in expl))
        except Exception as e:
            _log(f"[steward] exploration read-floor failed for {project_id}: {e}")

    task = _steward_core.build_cycle_task(p, charter, refresh="\n\n".join(blocks))
    # Stamp the cycle boundary so the NEXT fire's skills delta is computed from
    # here. Written even when nothing was new — otherwise `since` never advances
    # and every cycle re-announces the same skills.
    try:
        p['steward_last_cycle_at'] = now_iso()
        save_project(project_id, p)
    except Exception as e:
        _log(f"[steward] could not stamp steward_last_cycle_at for "
             f"{project_id}: {e}")
    return task, bool(new_skills)


def _skipped_by_condition(sched, now):
    """True if a due tick must not fire because its run condition fails.

    The verdict logic lives in mc/schedule_conditions.py; this is only the
    scheduler-side effect: log the skip with its reason (server log + the
    schedule's Runs panel via mc/schedule_skip_log.py) and roll `next_run`
    forward WITHOUT touching `last_run` — nothing ran, and an interval row
    computes its next fire from `last_run`, hence the explicit roll.
    """
    verdict = _schedule_conditions.check(
        sched, config=state.CONFIG, load_project=load_project,
        read_character=_read_character, usage_for=_engine_pace_dispatch.provider_usage,
        now=now)
    if verdict is None or verdict.fire:
        return False
    sid = sched.get('id', '')
    _log(f"[scheduler] Skipped {sid}: {verdict.reason}")
    _skip_log.record(SCHEDULES_PATH, sid, verdict.reason, 'condition')
    if sched.get('schedule_type') == 'interval':
        mins = sched.get('interval_minutes', 60) or 60
        sched['next_run'] = (now + timedelta(minutes=mins)).isoformat().replace('+00:00', 'Z')
    else:
        sched['next_run'] = _compute_next_run(sched)
    return True


def _parse_utc(iso):
    try:
        dt = datetime.fromisoformat(str(iso).replace('Z', '+00:00'))
    except Exception:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _slots_between(sched, start, end, cap=1000):
    """How many times `sched` was due in (start, end]. Capped; None if unknown.

    Used to say what a pause cost. Mirrors _compute_next_run's reading of each
    type (daily/weekly/cron in host-local time) without its "from now" anchor.
    """
    if not start or not end or end <= start:
        return 0
    stype = sched.get('schedule_type', 'once')
    if stype == 'once':
        run_at = _parse_utc(sched.get('run_at', ''))
        return 1 if run_at and start < run_at <= end else 0
    if stype == 'interval':
        mins = sched.get('interval_minutes', 60) or 60
        if mins <= 0:
            return None
        return min(cap, int((end - start).total_seconds() // (mins * 60)))
    if stype in ('daily', 'weekly'):
        try:
            h, m = (int(x) for x in str(sched.get('time', '09:00')).split(':')[:2])
        except Exception:
            h, m = 9, 0
        days = _normalize_days(sched.get('days'))
        if stype == 'weekly' and not days:
            days = {1}
        s_local, e_local = start.astimezone(), end.astimezone()
        day = s_local.replace(hour=h, minute=m, second=0, microsecond=0)
        n = 0
        while day <= e_local and n < cap:
            if day > s_local and (not days or day.isoweekday() in days):
                n += 1
            day += timedelta(days=1)
        return n
    if stype == 'cron':
        expr = sched.get('cron_expr', '')
        if not expr:
            return None
        t, n = start.astimezone(), 0
        while n < cap:
            t = _next_cron_match(expr, t)
            if t is None or t > end:
                break
            n += 1
        return n
    return None


def _note_enabled_change(sched, was_enabled, data):
    """Stamp a pause on disable; on re-enable, record what the pause skipped.

    2026-10-24: six daily schedules were switched off on 10-17 to save the
    weekly allowance, the one-shot meant to switch them back on was itself
    switched off by a bulk PUT on 10-18, and after a hand re-enable on 10-23
    each card showed a healthy row with last_error null. Seven days of slots
    left no trace anywhere. A disabled row now says since when and why, and
    re-enabling writes the skipped-slot count to the Runs panel and to
    `last_pause` on the row.
    """
    now_enabled = bool(sched.get('enabled', True))
    if was_enabled and not now_enabled:
        sched['disabled_at'] = now_iso()
        sched['disabled_reason'] = str(data.get('disabled_reason') or '').strip()[:300]
    elif not was_enabled and now_enabled:
        since = sched.pop('disabled_at', None)
        reason = sched.pop('disabled_reason', '') or ''
        start = _parse_utc(since) if since else None
        if not start:
            return
        now = datetime.now(timezone.utc)
        missed = _slots_between(sched, start, now)
        sched['last_pause'] = {'from': since, 'to': now_iso(),
                               'reason': reason, 'missed_slots': missed}
        if missed:
            why = f" ({reason})" if reason else ''
            _skip_log.record(SCHEDULES_PATH, sched.get('id', ''),
                             f"disabled from {since} to re-enable{why}: "
                             f"{missed} slot(s) did not run", 'disabled')


def _read_character(scope, name, project_path=None):
    from mc import characters as _chars
    return _chars.read_character(scope, name, project_path=project_path)


def _scheduler_loop():
    """Background daemon: check schedules every 30s and dispatch due tasks."""
    was_paused = None
    reconciled = False
    while not _scheduler_stop.is_set():
        obs.heartbeat('scheduler')
        try:
            # ── Master kill-switch (`scheduler_paused`) ───────────────────
            # When set, NOTHING scheduled dispatches — no schedule, no
            # steward, at any hour. Only agents the user starts by hand (the
            # dispatch route, "Run Now") still run. Per-schedule `enabled`
            # flags are left untouched, so unpausing restores exactly the
            # prior state without having to remember what was on.
            paused = bool(state.CONFIG.get('scheduler_paused'))
            if paused != was_paused:
                _log("[scheduler] PAUSED — scheduled dispatch suspended "
                     "(manual runs still work)" if paused else
                     "[scheduler] resumed — schedules dispatch normally")
                was_paused = paused
            schedules = _load_schedules()
            loaded = copy.deepcopy(schedules)
            now = datetime.now(timezone.utc)
            changed = False
            to_delete = []  # ids of once+delete_after_run schedules to drop post-fire
            if not reconciled:
                # Once per process: rows stored before the wall-time fix may
                # sit an hour off past a clock change. See the helper.
                if _reconcile_wall_clock_rows(schedules, now):
                    changed = True
                reconciled = True
            for sched in schedules:
                if _role_model.is_role(sched):
                    _role_dispatch.timer_tick(sys.modules[__name__], sched, now, paused)
                    continue
                if not sched.get('enabled', True):
                    continue
                next_run = sched.get('next_run', '')
                if not next_run:
                    # Compute and save next_run
                    nr = _compute_next_run(sched)
                    if nr:
                        sched['next_run'] = nr
                        changed = True
                    continue
                try:
                    nr_dt = datetime.fromisoformat(next_run.replace('Z', '+00:00'))
                    if nr_dt.tzinfo is None:
                        nr_dt = nr_dt.replace(tzinfo=timezone.utc)
                except Exception:
                    continue
                if now >= nr_dt and paused:
                    # Due, but the master switch is off. Roll `next_run`
                    # forward instead of leaving it in the past, so resuming
                    # doesn't stampede every slot missed while paused. A
                    # `once` row is left pending — it is a one-shot the user
                    # asked for, and fires on resume rather than never.
                    stype = sched.get('schedule_type', 'once')
                    if stype == 'once':
                        continue
                    # The slot is gone for good; say so where the row's runs
                    # are listed, or a paused week reads as a healthy one.
                    _skip_log.record(SCHEDULES_PATH, sched.get('id', ''),
                                     f"slot {next_run} skipped: scheduler paused "
                                     f"(master switch)", 'paused')
                    if stype == 'interval':
                        mins = sched.get('interval_minutes', 60) or 60
                        sched['next_run'] = (now + timedelta(minutes=mins)) \
                            .isoformat().replace('+00:00', 'Z')
                    else:
                        sched['next_run'] = _compute_next_run(sched)
                    changed = True
                    continue
                if now >= nr_dt and _skipped_by_condition(sched, now):
                    changed = True
                    continue
                if now >= nr_dt:
                    # An earlier schedule of this tick may have taken seconds to
                    # start, and somebody may have switched this one off or
                    # deleted it meanwhile: `schedules` was loaded at tick start.
                    # Ask the file again (strict: an unreadable store is not
                    # "deleted"; the slot then waits for the next tick).
                    try:
                        now_row = next((r for r in _role_writes._schedules()
                                        if r.get('id') == sched.get('id')), None)
                    except OSError as e:
                        _log(f"[scheduler] schedule {sched.get('id')} not fired this "
                             f"tick, schedules not re-read: {e}")
                        continue
                    if now_row is None or not now_row.get('enabled', True):
                        _log(f"[scheduler] schedule {sched.get('id')} not fired: "
                             f"{'deleted' if now_row is None else 'switched off'} "
                             f"while this tick ran")
                        continue
                    # Time to dispatch — but claim this exact slot first, so a
                    # second scheduler (another live instance) can't dispatch it
                    # too. See mc/schedule_claims.py. Every way out of this
                    # branch settles the claim. MC-909, MC-1284.
                    if not _claim_slot(sched.get('id', ''), next_run):
                        sched['last_run'] = now_iso()
                        sched['next_run'] = _compute_next_run(sched)
                        changed = True
                        continue
                    # Tracks whether THIS fire actually dispatched, across both
                    # branches below — the shared finalization block right after
                    # them used to stamp last_run and run the once+delete_after_run
                    # cleanup unconditionally, so a dispatch that raised still read
                    # as a successful run and a one-shot fire-and-forget schedule
                    # vanished on its own failure with zero trace anywhere. See
                    # MC dispatch-visibility fix, mc/CHANGELOG or the schedule's
                    # own last_error/last_error_at for what actually happened.
                    dispatch_ok = True
                    dispatch_err = None
                    workflow_id = sched.get('workflow_id', '')
                    if workflow_id:
                        # MC-871 Q4: a workflow is a thing a schedule invokes —
                        # no second scheduler, no workflow clock. `start_run`
                        # already carries the deleted-workflow (KeyError),
                        # disabled-workflow (ValueError) and one-live-run-per-
                        # workflow (RuntimeError) guards; a fire that hits any
                        # of them is skipped and logged, exactly the shape the
                        # busy/steward skips just above already use — never a
                        # silently dropped tick. Those three are deliberate SKIPS
                        # (existing behaviour, still advance last_run/next_run
                        # normally) and stay out of dispatch_ok; only the bare
                        # Exception below is an actual dispatch failure.
                        try:
                            run = _wf.start_run(workflow_id, trigger_type='schedule', billing=sched.get('billing', 'auto'))
                            _log(f"[scheduler] Started workflow run {run.get('id')} "
                                 f"for schedule {sched.get('id')} ({workflow_id})")
                        except KeyError:
                            _log(f"[scheduler] Skipped for schedule {sched.get('id')}: "
                                 f"workflow {workflow_id!r} no longer exists")
                        except RuntimeError:
                            _log(f"[scheduler] Skipped for schedule {sched.get('id')}: "
                                 f"a run of workflow {workflow_id!r} is already live")
                        except ValueError as e:
                            _log(f"[scheduler] Skipped for schedule {sched.get('id')}: {e}")
                        except Exception as e:
                            dispatch_ok = False
                            dispatch_err = str(e)
                            _log(f"[scheduler] Failed to start workflow run for "
                                 f"schedule {sched.get('id')}: {e}")
                    else:
                        pid = sched.get('project_id', '')
                        task = sched.get('task', '')
                        steward_respawn = False
                        if sched.get('steward') and pid:
                            # A steward's task was FROZEN into the schedule row at
                            # enable time and re-dispatched verbatim forever, so a
                            # long-running steward could never see anything learned
                            # after it was switched on. Rebuild the prompt each fire
                            # with the delta since its last cycle. Must ride in the
                            # task text: `claude -r` restores the ORIGINAL system
                            # prompt and ignores --append-system-prompt, so the user
                            # turn is the only channel that survives a resume.
                            try:
                                refreshed = _steward_cycle_task(pid)
                                if refreshed:
                                    task, steward_respawn = refreshed
                            except Exception as e:
                                _log(f"[steward] cycle-task refresh failed for {pid}: "
                                     f"{e}; falling back to the stored task")
                        if pid and task:
                            sched_id = sched.get('id', '')
                            cont = sched.get('continue_session', True)
                            delivery_sid = ''
                            try:
                                outcome = None
                                # steward_respawn: a new skill landed since the last
                                # cycle, and a live process only reads the skills dir
                                # at spawn. Skip the stdin-append path so we take the
                                # cold `-r` respawn below — same conversation, fresh
                                # process, skills actually loaded. _scheduled_continue
                                # is also what guards against overlapping cycles, so
                                # keep its busy check on this path too.
                                if steward_respawn and _steward_cycle_running(pid):
                                    _log(f"[steward] Skipped for {pid}: prior cycle "
                                         f"still running (respawn deferred)")
                                    sched['last_run'] = now_iso()
                                    sched['next_run'] = _compute_next_run(sched)
                                    changed = True
                                    _settle_slot(sched_id, next_run)   # skipped on purpose
                                    continue
                                if cont and not steward_respawn:
                                    prev_sid = _latest_session_id_for_schedule(pid, sched_id)
                                    delivery_sid = prev_sid
                                    if prev_sid:
                                        pp_ = load_project(pid)
                                        if pp_:
                                            # Continued thread: stamp a local-time
                                            # header so the long single transcript
                                            # reads as a time series.
                                            outcome = _scheduled_continue(
                                                pp_, pid, prev_sid,
                                                _scheduled_run_marker() + task)
                                if outcome == 'busy':
                                    _log(f"[scheduler] Skipped for {pid}: prior run of "
                                         f"{sched_id} still active -> session {prev_sid}")
                                elif outcome in ('appended', 'revived'):
                                    _log(f"[scheduler] Continued ({outcome}) for {pid}: "
                                         f"{task[:60]} -> session {prev_sid}")
                                else:
                                    # First run, or nothing continuable — fresh dispatch.
                                    resume_id, resume_provider = '', ''
                                    if cont:
                                        resume_id = _latest_claude_sid_for_schedule(pid, sched_id)
                                        if resume_id:
                                            resume_provider = _schedule_resume_provider(pid, sched_id, resume_id)
                                    # Resuming the same provider conversation by cold respawn:
                                    # reuse the prior run's MC row + mark the turn,
                                    # so continued fires stay one thread / one tab /
                                    # one resolvable transcript instead of orphaning
                                    # a csid-less row per cadence tick.
                                    reuse_sid = ''
                                    dispatch_task = task
                                    iso_kw = {}
                                    if resume_id:
                                        reuse_sid = (_session_owning_resume(pid, sched_id, resume_id)
                                                     or _newest_run_session_id_for_schedule(pid, sched_id))
                                        dispatch_task = _scheduled_run_marker() + task
                                        if reuse_sid:
                                            # MC-1165 r7: this cold resume bypasses
                                            # _scheduled_continue, so it must apply the
                                            # isolation boundary itself or an isolated
                                            # steward session resumes in main. Raises
                                            # RevivalRefused -> the except below records
                                            # a failed run, never a dispatch in main.
                                            iso_kw = _isolated_resume_kwargs(
                                                pid, reuse_sid, load_project(pid) or {},
                                                logged=_row_flags_isolated(pid, reuse_sid),
                                                who='scheduler-respawn')
                                    delivery_sid = reuse_sid
                                    sid = _dispatch_agent_internal(pid, dispatch_task,
                                                                  resume_id=resume_id,
                                                                  trigger_type='schedule',
                                                                  trigger_id=sched_id,
                                                                  reuse_session_id=reuse_sid,
                                                                  provider_override=resume_provider,
                                                                  character=sched.get('character') or '',
                                                                  **iso_kw,
                                                                  **_schedule_engine_kwargs(sched))
                                    tag = ' (resumed)' if resume_id else ''
                                    _log(f"[scheduler] Dispatched{tag} for {pid}: {task[:60]} -> session {sid}")
                            except Exception as e:
                                dispatch_ok = False
                                dispatch_err = str(e)
                                if delivery_sid and _delivery_failure.is_delivery_error(e):
                                    _delivery_failure.record_failure(
                                        pid, sched_id, delivery_sid, task, e)
                                _log(f"[scheduler] Failed to dispatch for {pid}: {e}")
                                # Same "needs you" surface a manual dispatch failure
                                # already lands on (project timeline / Activity tab) —
                                # a timer refusal is no less worth seeing there. This
                                # is the only place a failed timer fire becomes visible
                                # outside the server log: no agent_log row exists (the
                                # dispatch never happened) so the schedule's own Runs
                                # panel has nothing to show either.
                                _log_agent_activity(
                                    pid, f"Scheduled run FAILED: {task[:80]} — {e}")
                                # MC-961 item 4: a blocked run with no usable
                                # fallback must carry the SAME pointer an
                                # attended chat gets, on the one surface an
                                # unattended fire actually has — the activity
                                # log line above already has it (dispatch_err
                                # IS blocked_payload()['error']); this adds
                                # the notification/inbox half.
                                if isinstance(e, _engine_fallback.EngineFallbackBlocked):
                                    try:
                                        _notify_push(
                                            title='Scheduled run blocked',
                                            body=f"{task[:80]} — {e.payload.get('error', dispatch_err)}",
                                            project_id=pid, kind='agent')
                                    except Exception as ne:
                                        _log(f"[scheduler] blocked-run notification failed: {ne}")
                    # Mark before any bookkeeping: the run has started, was
                    # skipped, or failed. A death from here on must not rerun it.
                    _settle_slot(sched.get('id', ''), next_run)
                    if dispatch_ok:
                        sched['last_run'] = now_iso()
                        sched.pop('last_error', None)
                        sched.pop('last_error_at', None)
                    else:
                        sched['last_error'] = dispatch_err
                        sched['last_error_at'] = now_iso()
                    if sched.get('schedule_type') == 'once':
                        if dispatch_ok and sched.get('delete_after_run'):
                            # Fire-and-forget: drop the row so it doesn't linger
                            # as a disabled entry. The run itself is still logged
                            # in agent_log (trigger_id=sched_id), so no history
                            # is lost.
                            to_delete.append(sched.get('id'))
                        # Either a normal one-shot completion (park it,
                        # disabled, same as always) or a FAILED one-shot —
                        # which must never be deleted (delete_after_run or
                        # not) and must never retry on its own: `next_run`
                        # is already unrecomputable once `run_at` is past,
                        # so disabling is what keeps the card from reading
                        # "calculating…" forever. Ron retries it by hand via
                        # Run Now once he's read last_error.
                        sched['enabled'] = False
                        sched['next_run'] = None
                    elif not dispatch_ok and sched.get('schedule_type') == 'interval':
                        # MC-1179 OS1: an interval row computes its next fire
                        # from `last_run`, and a failed dispatch leaves
                        # `last_run` alone — so _compute_next_run finds
                        # last_run + interval already past and answers
                        # now + 5 s: a retry on every 30 s tick for as long
                        # as the cause lasts. Roll a full interval instead,
                        # as the paused and condition-skip paths do.
                        mins = sched.get('interval_minutes', 60) or 60
                        sched['next_run'] = (now + timedelta(minutes=mins)) \
                            .isoformat().replace('+00:00', 'Z')
                    else:
                        sched['next_run'] = _compute_next_run(sched)
                    changed = True
            if changed:
                _role_writes.save_runtime_schedules(schedules, loaded, to_delete)
            if not paused:
                _lead_checkin_tick(load_projects(), now)
        except Exception as e:
            _log(f"[scheduler] Error: {e}")
        finally:
            # An error that skipped the marks above was logged just now; do not
            # leave this live process holding an unmarked claim.
            _claims.settle_held()

        # ── Workflow waits (Wait node resume, MC-871) ───────────────────────
        # A parked Wait step is `status: 'waiting'` with a `resume_at` on the
        # step -- same shape as an approval gate, resolved automatically
        # instead of by a human. This tick is the ONLY thing that ever
        # advances one: mc/workflows.py deliberately never blocks a thread
        # sleeping, so a wait of any length is just a timestamp comparison
        # here, polled every 30s, and survives a restart for free since the
        # deadline lives on disk.
        try:
            from mc.limit_resume_dispatch import tick as _limit_resume_tick
            _limit_resume_tick()
        except Exception as e:
            _log(f'[scheduler] limit resume failed: {e}')

        # Running agent steps whose completion hook never arrived (MC-871
        # backstop): advance a confirmed end, surface a stall. Idempotent.
        # An owed completion whose boot replay failed (MC-1150 P4): retry it
        # first, so the reconcile below finds the step recorded, not skipped.
        try:
            from mc import agent_shim_completion_retry as _comp_retry
            _comp_retry.retry_owed_workflow_steps()
        except Exception as e:
            _log(f"[scheduler] owed completion retry error: {e}")

        try:
            _wf.reconcile_running_steps()
        except Exception as e:
            _log(f"[scheduler] workflow step reconcile error: {e}")

        try:
            _wf.resume_due_waits()
        except Exception as e:
            _log(f"[scheduler] workflow wait resume error: {e}")

        # ── GitHub auto-sync (every 5 minutes) ──
        try:
            for proj in load_projects():
                if proj.get('github_sync_enabled') and proj.get('github_repo'):
                    last = proj.get('github_last_sync', '')
                    if last:
                        try:
                            last_dt = datetime.fromisoformat(last.replace('Z', '+00:00'))
                            if last_dt.tzinfo is None:
                                last_dt = last_dt.replace(tzinfo=timezone.utc)
                            if (now - last_dt).total_seconds() < 300:  # pyright: ignore[reportOperatorIssue]  # moved-verbatim typing debt (1.13)
                                continue
                        except Exception:
                            pass
                    try:
                        _gh_sync.sync_project(proj['id'])
                    except Exception as e:
                        _log(f"[scheduler] GitHub sync error for {proj['id']}: {e}")
        except Exception as e:
            _log(f"[scheduler] GitHub sync loop error: {e}")

        # ── Code sync auto-fetch (every 5 minutes) ──
        try:
            for proj in load_projects():
                if not proj.get('code_sync_enabled'):
                    continue
                last = proj.get('code_sync_last_fetch', '')
                if last:
                    try:
                        last_dt = datetime.fromisoformat(last.replace('Z', '+00:00'))
                        if last_dt.tzinfo is None:
                            last_dt = last_dt.replace(tzinfo=timezone.utc)
                        if (now - last_dt).total_seconds() < 300:  # pyright: ignore[reportOperatorIssue]  # moved-verbatim typing debt (1.13)
                            continue
                    except Exception:
                        pass
                try:
                    _proj_sync.sync_now(proj['id'])
                except Exception as e:
                    _log(f"[scheduler] code sync error for {proj['id']}: {e}")
        except Exception as e:
            _log(f"[scheduler] code sync loop error: {e}")

        # ── Purge stale sessions from memory ──────────────────────────────
        try:
            cutoff = now - timedelta(minutes=60)
            # Computed independently of `cutoff` (rather than `cutoff.timestamp()`)
            # because pyright infers `now`'s type as `datetime | Unbound` at this
            # point in the function (same root cause as the existing
            # reportOperatorIssue ignores just below) and therefore `cutoff` as
            # `datetime | timedelta`, which has no `.timestamp()` attribute.
            cutoff_epoch = _time.time() - 3600
            total_stale = 0
            for mgr in all_managers():
                with mgr.lock:
                    stale = []
                    for sid in list(mgr.session_ids):
                        s = agent_sessions.get(sid)
                        if s is None:
                            stale.append(sid)
                            continue
                        if s['status'] not in ('running', 'idle', 'waiting_for_reset'):
                            try:
                                # Key staleness on LAST ACTIVITY, not dispatch
                                # time. `started_at` is set once at construction
                                # and never moves, so a long-lived conversation
                                # that just finished a turn was ALREADY past the
                                # cutoff and got reaped within one tick of
                                # leaving running/idle — deleting a chat the
                                # user was still mid-conversation with.
                                # `last_output_time` / `last_status_change_time`
                                # are refreshed on every turn and every status
                                # transition (see the ~30 write sites in
                                # agent_routes.py), so a session only goes
                                # stale once an hour has passed with nothing
                                # happening on it.
                                last_active = s.get('last_output_time') or s.get('last_status_change_time')
                                if last_active is not None:
                                    is_stale = last_active < cutoff_epoch
                                else:
                                    ts = datetime.fromisoformat(s['started_at'].replace('Z', '+00:00'))
                                    if ts.tzinfo is None:
                                        ts = ts.replace(tzinfo=timezone.utc)
                                    is_stale = ts < cutoff  # pyright: ignore[reportOperatorIssue]  # moved-verbatim typing debt (1.13)
                                if is_stale:
                                    stale.append(sid)
                            except Exception:
                                stale.append(sid)
                    for sid in stale:
                        agent_sessions.pop(sid, None)
                        mgr.session_ids.discard(sid)
                    total_stale += len(stale)
            if total_stale:
                _log(f"[scheduler] Purged {total_stale} stale agent session(s)")
            with terminal_lock:
                stale_t = []
                for sid, s in terminal_sessions.items():
                    if s['status'] != 'running':
                        stale_t.append(sid)
                for sid in stale_t:
                    terminal_sessions.pop(sid, None)
        except Exception as e:
            _log(f"[scheduler] Session purge error: {e}")

        # ── Process tracker: liveness sweep ───────────────────────────────
        try:
            with process_tracker_lock:
                dead_pids = [pid for pid, entry in tracked_processes.items()
                             if entry.get('proc') and entry['proc'].poll() is not None]
                for pid in dead_pids:
                    tracked_processes.pop(pid, None)
                if dead_pids:
                    _log(f"[scheduler] Cleaned {len(dead_pids)} dead process(es) from tracker")
        except Exception as e:
            _log(f"[scheduler] Process tracker sweep error: {e}")

        # Slot-claim markers (MC-909) are tiny and only need to outlive the
        # window in which a duplicate could fire; a week is generous.
        _prune_claims()

        _scheduler_stop.wait(30)


def _start_scheduler():
    t = threading.Thread(target=_scheduler_loop, daemon=True, name='scheduler')
    t.start()
    return t


def _latest_resume_for_schedule(project_id, schedule_id):
    """Return ``(provider-native resume id, provider)`` for the latest run."""
    if not project_id or not schedule_id:
        return '', ''
    log = _load_agent_log(project_id)
    for e in log:
        if e.get(_regular_chat.SCHEDULE_HISTORY) and _regular_chat.from_schedule(e, schedule_id):
            break  # The operator took over this thread. Start the next run separately.
        if e.get('trigger_type') != 'schedule' or e.get('trigger_id') != schedule_id:
            continue
        provider = (e.get('provider') or 'claude').lower()
        resume_id = (e.get('claude_session_id') if provider == 'claude'
                     else e.get('provider_session_id')) or ''
        if resume_id:
            return resume_id, provider
    return '', ''


def _latest_claude_sid_for_schedule(project_id, schedule_id):
    """Backward-compatible scalar wrapper for older callers/tests."""
    return _latest_resume_for_schedule(project_id, schedule_id)[0]


def _schedule_resume_provider(project_id, schedule_id, resume_id):
    """Resolve the owner of a provider-native schedule resume id."""
    if not resume_id:
        return ''
    for e in _load_agent_log(project_id):
        if e.get('trigger_type') != 'schedule' or e.get('trigger_id') != schedule_id:
            continue
        provider = (e.get('provider') or 'claude').lower()
        candidate = (e.get('claude_session_id') if provider == 'claude'
                     else e.get('provider_session_id')) or ''
        if candidate == resume_id:
            return provider
    return ''


def _latest_session_id_for_schedule(project_id, schedule_id):
    """Return the MC session_id of this schedule's most recent run so the next
    fire can CONTINUE it (same thread, same UI tab) instead of minting a fresh
    session_id (Defect A — every _dispatch_agent_internal call does
    `uuid.uuid4().hex[:12]`, which the frontend tab strip keys on, so a new id
    is by construction a new tab).

    Prefers a still-live in-memory session (the common case: a persistent Mode-B
    session sitting idle between fires — exactly the "endless idle tabs"
    screenshot). Falls back to the newest agent_log row for this schedule that
    carries a claude_session_id (revivable after a restart, thanks to the
    _note_claude_sid backfill). Returns '' when there is nothing to continue
    (first run, or no revivable history)."""
    if not project_id or not schedule_id:
        return ''
    # Live session wins — pick the most recently dispatched one for this trigger.
    best_sid, best_t = '', -1.0
    for s in list(agent_sessions.values()):
        if (s.get('project_id') == project_id
                and s.get('trigger_type') == 'schedule'
                and s.get('trigger_id') == schedule_id
                and not s.get('incognito')):
            t = s.get('_dispatch_time') or 0
            if t >= best_t:
                best_sid, best_t = s.get('session_id', ''), t
    if best_sid:
        return best_sid
    # Otherwise the newest revivable logged run (csid present → -r resumable).
    log = _load_agent_log(project_id)
    for e in log:
        if e.get(_regular_chat.SCHEDULE_HISTORY) and _regular_chat.from_schedule(e, schedule_id):
            break
        if (e.get('trigger_type') == 'schedule'
                and e.get('trigger_id') == schedule_id
                and (e.get('claude_session_id') or e.get('provider_session_id'))
                and e.get('session_id')):
            return e.get('session_id', '')
    return ''


def _newest_run_session_id_for_schedule(project_id, schedule_id):
    """Return the MC session_id of this schedule's newest agent_log row REGARDLESS
    of status or csid presence ('' if none).

    Differs from _latest_session_id_for_schedule (which only returns a row that is
    live or carries a csid). Used by the scheduler's fresh-resume fallback to
    REUSE the prior run's row instead of orphaning a brand-new one every fire —
    the orphan-row bug that left scheduled threads with no resolvable transcript
    (continued runs share one Claude session, so they belong on one MC row)."""
    if not project_id or not schedule_id:
        return ''
    for e in _load_agent_log(project_id):  # newest-first
        if e.get(_regular_chat.SCHEDULE_HISTORY) and _regular_chat.from_schedule(e, schedule_id):
            break
        if (e.get('trigger_type') == 'schedule'
                and e.get('trigger_id') == schedule_id
                and e.get('session_id')):
            return e.get('session_id', '')
    return ''


def _session_owning_resume(project_id, schedule_id, resume_id):
    """MC session_id of the newest schedule row whose provider-native id IS
    `resume_id` ('' if none). The isolation lookup and the row a cold resume
    adopts must come from the row that owns the conversation being resumed, not
    from the newest row of the schedule: a newest row with no native id (a run
    that died before init) is a different row, and asking about it hid the
    owner's worktree (MC-1165 r9)."""
    if not (project_id and schedule_id and resume_id):
        return ''
    for e in _load_agent_log(project_id):  # newest-first
        if e.get('trigger_type') != 'schedule' or e.get('trigger_id') != schedule_id:
            continue
        provider = (e.get('provider') or 'claude').lower()
        candidate = (e.get('claude_session_id') if provider == 'claude'
                     else e.get('provider_session_id')) or ''
        if candidate == resume_id and e.get('session_id'):
            return e.get('session_id', '')
    return ''


def _row_flags_isolated(project_id, session_id):
    """True when any agent-log row of `session_id` carries `worktree_isolated`
    (the durable isolation record, MC-1165 r5). Never raises."""
    try:
        return any(e.get('worktree_isolated') for e in _load_agent_log(project_id)
                   if e.get('session_id') == session_id)
    except Exception as e:
        _log(f"[scheduler] isolation flag lookup failed for {session_id}: {e}")
        return False


def _scheduled_run_marker():
    """A local-time header prepended to the task of a CONTINUED scheduled run so a
    single long thread reads as a time series ('when did each fire happen')."""
    try:
        ts = datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')
    except Exception:
        ts = now_iso()
    return f"[Scheduled run · {ts}]\n\n"


def _scheduled_continue(p, project_id, session_id, task):
    """Continue an existing scheduled run with `task` as the next turn, keeping
    the SAME session_id (→ same UI tab, same Claude conversation). Mirrors the
    proven agent_followup decision tree but for the scheduler:

      - live persistent Mode-B process, idle  → append task to its stdin
      - live session currently running        → 'busy' (skip this fire; don't
                                                 pile overlapping turns — the
                                                 prior run continues, the next
                                                 cadence tick will catch up)
      - session gone / dead / Mode A          → _revive_from_agent_log (spawns
                                                 fresh `-r <csid>`, REUSES the
                                                 same session_id by design)

    Returns 'appended' | 'busy' | 'revived', or None to tell the caller to fall
    back to a fresh dispatch (nothing continuable). Delivery errors propagate:
    the addressed task may have reached the child and must not be replayed."""
    pp = p.get('project_path', '')
    mgr = get_manager(project_id)
    mgr.ensure_guardian()
    refresh = None
    with mgr.lock:
        existing = agent_sessions.get(session_id)
        if existing and existing.get('project_id') == project_id:
            if existing.get(_regular_chat.KEY):
                return None
            status = existing.get('status')
            if status == 'running' or existing.get(_native_chat_freshness.REFRESHING):
                return 'busy'
            proc = existing.get('proc')
            alive = (existing.get('mode') == 'B'
                     and existing.get('process_alive')
                     and proc is not None
                     and proc.poll() is None
                     and _pid_is_alive(proc.pid))
            if alive and _credits_session.end_idle_child_if_stopped(existing):
                alive = False
            if alive and _native_chat_freshness.claim_scheduled_refresh(existing, pp):
                refresh = existing
                alive = False
            if alive:
                assert proc is not None
                from mc.blueprints import agent_routes as ar
                from mc.delivery_attempt import DeliveryAttempt
                from mc.desk_dispatch_launch import redirect_live
                if not redirect_live(ar._delivery_store, existing):
                    raise RuntimeError('The Desk callback could not be revoked. Try again.')
                _credits_session.note_turn(existing, task)
                # Claim before any write can reach the persistent child. The
                # pending upsert publishes this turn's task and fresh identity.
                attempt = DeliveryAttempt.capture(existing)
                existing['task'] = task
                ar._log_agent_dispatch_pending(existing, strict=True, write_turn_start=False,
                                               attempt=attempt)
                existing['status'] = 'running'
                existing['last_status_change_time'] = _time.time()
                existing['last_output_time'] = _time.time()
                existing['log_lines'].append(user_turn_line(SCHEDULED_LABEL, task))
                # Pending publication skips its turn_start because this
                # existing scheduler hook owns that usage checkpoint.
                if _record_usage_breakdown_turn_started is not None:
                    _record_usage_breakdown_turn_started(existing)
                stdin_msg = _native_chat_freshness.user_packet(existing, task)

                def _write_stdin(delivery_proc=proc):
                    error = None
                    lock = existing.get('stdin_lock')
                    if lock:
                        lock.acquire()
                    try:
                        delivery_proc.stdin.write(stdin_msg)
                        delivery_proc.stdin.flush()
                    except Exception as e:
                        error = e
                    finally:
                        if lock:
                            lock.release()
                    if error is not None:
                        with mgr.lock:
                            if existing.get('_delivery_attempt_id') == attempt.attempt_id:
                                existing['log_lines'].append(f'[stdin write error: {error}]')
                                existing['status'] = 'error'
                                existing['last_status_change_time'] = _time.time()
                                existing['process_alive'] = False
                        _delivery_failure.record_failure(
                            project_id, existing.get('trigger_id', ''), session_id, task,
                            attempt.bind(ar._agent_runtime.PromptDeliveryError(str(error))))

                threading.Thread(target=_write_stdin, daemon=True).start()
                _log_agent_activity(project_id, f"Scheduled run (appended): {task[:100]}")
                return 'appended'
    if refresh is not None:
        _native_chat_freshness.resume_scheduled(refresh, mgr, _revive_from_agent_log,
                                                task, p, scheduled=True)
        return 'revived'
    # Not live (purged / dead / Mode A) — revive from log; this reuses the same
    # session_id so the UI tab stays addressed (see _revive_from_agent_log).
    if not pp or not Path(pp).is_dir():
        return None
    try:
        if _revive_from_agent_log(project_id, session_id, task, p, scheduled=True):
            _log_agent_activity(project_id, f"Scheduled run (revived): {task[:100]}")
            return 'revived'
        if _revive_non_claude_from_agent_log(project_id, session_id, task, p, scheduled=True):
            _log_agent_activity(project_id, f"Scheduled run (revived): {task[:100]}")
            return 'revived'
    except _isolated_launch.RevivalRefused as e:
        # Not "nothing continuable": the conversation owns a worktree that cannot
        # be restored. Returning None would send the caller to a fresh dispatch
        # that resumes the same session in the project checkout (MC-1165 r6).
        # The cadence loop records a failed run with this reason.
        _log(f"[scheduled-continue] {project_id}: revive refused: {e}")
        raise
    except Exception as e:
        _log(f"[scheduled-continue] {project_id}: revive failed: {e}")
        # Only an explicit clean miss above permits a dispatch. Unexpected
        # revival errors do not establish that zero bytes reached the child.
        raise
    return None


@bp.route('/api/schedules')
def get_schedules():
    schedules = _load_schedules()
    # Enrich with project names
    projects = load_projects()
    projects_map = {p['id']: p.get('name', p['id']) for p in projects}
    by_id = {p['id']: p for p in projects}
    for s in schedules:
        if _role_model.is_role(s):
            s['execution_error'] = s.get('last_error') or _role_dispatch.execution_error(sys.modules[__name__])
        s['project_id'] = s.get('project_id', '')
        s['project_name'] = projects_map.get(s['project_id'], s['project_id'])
        # Who runs it, resolved for display. Read-only enrichment, never
        # persisted — a persona's face and chosen name are edited on the
        # persona, and a copy baked into 24 schedule rows would go stale the
        # first time one is renamed.
        s['character_display'] = _schedule_character_display(
            s.get('character') or '', by_id.get(s['project_id']))
        # Same treatment for the OTHER thing a schedule can point at (MC-871
        # Q4): a workflow can be deleted out from under a schedule, and
        # nothing downstream should have to re-derive that -- see the
        # `character_display.missing` precedent just above.
        s['workflow_display'] = _schedule_workflow_display(s.get('workflow_id') or '')
    return jsonify(schedules)


def _schedule_workflow_display(workflow_id):
    """{id, name, enabled, missing} for the workflow a schedule invokes, or
    None when the schedule targets a task instead. Mirrors
    `_schedule_character_display`'s missing-badge convention rather than
    inventing a second one: a dangling id must say so, not render as nothing
    or (worse) silently fire a broken run at the next tick."""
    if not workflow_id:
        return None
    wf = _wf.get_workflow(workflow_id)
    if not wf:
        return {'id': workflow_id, 'name': workflow_id, 'enabled': False, 'missing': True}
    return {'id': workflow_id, 'name': wf.get('name') or workflow_id,
            'enabled': wf.get('enabled', False), 'missing': False}


def _schedule_engine_kwargs(sched):
    """The schedule's engine pin as `_dispatch_agent_internal` kwargs.

    Without this a scheduled run could not carry a model at all and silently
    ran the project default (live pass 2026-09-19: 'claude-opus-5' where
    'claude-sonnet-5' was wanted). An explicit pin wins over the character's
    and project's default, including on a continued (resumed) run; a pin the
    provider cannot honour raises ValueError in dispatch -- a loud failure,
    never a substitution.
    """
    kw: dict = {'session_metadata': {'billing_preference': sched.get('billing', 'auto')}}
    model = (sched.get('model') or '').strip()
    effort = (sched.get('effort') or '').strip()
    if model:
        kw['model_override'] = model
    if effort:
        kw['effort_override'] = effort
    return kw


def _schedule_character_display(character, project):
    """{name, avatar, inherited} for whoever this schedule dispatches as.

    `inherited` distinguishes a persona the user pinned on the schedule from
    one it merely picks up off the project — the same distinction
    `_resolve_character` records as source 'picked' vs 'project'. Without it a
    row silently changes who it runs as when someone edits the project, and
    the list gives no sign.
    """
    inherited = False
    value = (character or '').strip()
    if not value:
        value = ((project or {}).get('default_character') or '').strip()
        inherited = True
    if not value:
        return None
    scope, _, name = value.partition(':')
    scope, name = (scope or '').strip().lower(), (name or '').strip()
    if scope not in ('project', 'global') or not name:
        return None
    try:
        from mc import characters as _chars
        rec = _chars.read_character(
            scope, name,
            project_path=((project or {}).get('project_path') if scope == 'project' else None))
    except Exception as e:
        _log(f"[scheduler] character display lookup failed for {value!r}: {e}")
        return None
    if not rec:
        # Deleted out from under the schedule. Say so rather than showing
        # nothing — nothing reads as "project default", which is a different
        # and quieter thing than "the persona this points at is gone".
        return {'name': name, 'avatar': '', 'inherited': inherited, 'missing': True}
    return {'name': rec.get('agent_name') or rec.get('display_name') or name,
            'avatar': rec.get('avatar') or '',
            'inherited': inherited}


def _validated_schedule_character(character, project_id):
    """Check a schedule's persona now, not at fire time. Returns (value, error).

    Same rule this file already applies to `schedule_type`: a row that stores
    fine, returns 201 and reads `enabled` — and then runs with no persona at
    all — is the failure mode that costs months. `_resolve_character` is
    deliberately best-effort at dispatch (a deleted persona must never block a
    run), so the only place a typo can still be caught loudly is here.

    The trap this actually guards is not a typo: pick a project persona, then
    change the schedule's project. The persona does not exist over there, and
    nothing downstream would ever say so.
    """
    value = (character or '').strip()
    if not value:
        return '', None          # empty = inherit the project's default
    scope, _, name = value.partition(':')
    scope = (scope or '').strip().lower()
    name = (name or '').strip()
    if scope not in ('project', 'global') or not name:
        return None, (jsonify({
            'error': f'character must look like "global:<name>" or '
                     f'"project:<name>", got {character!r}'}), 400)
    project_path = None
    if scope == 'project':
        proj = load_project(project_id) or {}
        project_path = proj.get('project_path')
        if not project_path:
            return None, (jsonify({
                'error': f'{project_id!r} has no folder, so it cannot hold a '
                         f'project persona'}), 400)
    try:
        from mc import characters as _chars
        rec = _chars.read_character(scope, name,
                                    project_path=(project_path if scope == 'project' else None))
    except Exception as e:
        _log(f"[scheduler] character lookup failed for {value!r}: {e}")
        return None, (jsonify({'error': f'could not read persona {value!r}: {e}'}), 400)
    if not rec:
        where = f'project {project_id!r}' if scope == 'project' else 'the global pool'
        return None, (jsonify({
            'error': f'no persona called {name!r} in {where} — pick one that '
                     f'lives there, or leave it on the project default'}), 400)
    return f'{scope}:{name}', None


def _run_at_error(run_at):
    """Error text for a `run_at` without an explicit timezone; None = fine.

    `_compute_next_run` reads a naive run_at as UTC. A caller that meant its
    own wall clock (the 2026-09-19 live-pass driver did) lands hours in the
    past west of Greenwich, next_run comes out None, and the once-row sits
    enabled and never fires -- no error anywhere. The UI always sends
    toISOString() (Z), so refusing naive values costs it nothing.
    """
    if not run_at:
        return None
    if not isinstance(run_at, str):
        return 'run_at must be an ISO 8601 string'
    try:
        dt = datetime.fromisoformat(run_at.strip().replace('Z', '+00:00'))
    except ValueError:
        return f'run_at is not ISO 8601: {run_at!r}'
    if dt.tzinfo is None:
        return (f'run_at {run_at!r} has no timezone; send UTC with Z '
                '(e.g. 2026-09-19T17:30:00Z) or an explicit offset')
    return None


def _build_schedule_from_spec(data: dict):
    """Build and validate shared schedule fields without persisting anything.

    All creators use create_schedule_from_spec, which adds role authority,
    merged binding validation and persistence. Role edits reuse this builder
    so cadence, condition and engine validation have one implementation.
    """
    pid = (data.get('project_id') or '').strip()
    task = (data.get('task') or '').strip()
    workflow_id = (data.get('workflow_id') or '').strip()
    if data.get('billing', 'auto') not in ('auto', 'subscription'):
        return None, (jsonify({'error': 'billing must be auto or subscription'}), 400)
    stype = data.get('schedule_type', 'daily')
    rerr = _run_at_error(data.get('run_at'))
    if rerr:
        return None, (jsonify({'error': rerr}), 400)
    # Exactly one authoritative target, including the new role charter.
    role_target = 'steward_role' in data
    if sum((bool(task), bool(workflow_id), role_target)) != 1:
        return None, (jsonify({
            'error': 'exactly one of task, workflow_id or steward_role is required'}), 400)
    if task and not pid:
        return None, (jsonify({'error': 'project_id and task required'}), 400)
    if workflow_id and not _wf.get_workflow(workflow_id):
        return None, (jsonify({
            'error': f'workflow {workflow_id!r} not found'}), 400)
    # Fail loudly here rather than at fire time. A row with a type nobody
    # computes a next_run for stores fine, returns 201 and reads `enabled` —
    # and never runs. That is how 'weekly' stayed broken: accepted, enabled,
    # silent. A 400 with the list is the difference between a typo and a
    # feature that quietly does nothing for months.
    if stype not in SCHEDULE_TYPES:
        return None, (jsonify({'error': f'unknown schedule_type {stype!r}; '
                               f'expected one of {sorted(SCHEDULE_TYPES)}'}), 400)
    # A workflow's steps each carry their own persona -- a schedule-level
    # character pick has no meaning here and would silently go unused, so
    # skip the (project-scoped) persona lookup rather than validate a field
    # that a workflow-targeted row has no business setting.
    character = ''
    if not workflow_id and not role_target:
        character, cerr = _validated_schedule_character(data.get('character'), pid)
        if cerr:
            return None, cerr
    # Engine pin (model/effort). Same reasoning as `character`: a workflow's
    # steps carry their own, so a workflow-targeted row may not set one.
    model, effort = '', ''
    if not workflow_id:
        eerr = _wf.engine_field_errors(data, 'schedule')
        if eerr:
            return None, (jsonify({'error': '; '.join(eerr)}), 400)
        model = (data.get('model') or '').strip()
        effort = (data.get('effort') or '').strip()
    elif (data.get('model') or data.get('effort')):
        return None, (jsonify({
            'error': 'model/effort cannot be set on a workflow-targeted '
                     'schedule; pin them on the workflow steps'}), 400)

    run_condition, rcerr = _schedule_conditions.normalize_condition(
        data.get('run_condition'), schedule_type=stype,
        workflow_target=bool(workflow_id))
    if rcerr:
        return None, (jsonify({'error': rcerr}), 400)

    sched = {
        'id': uuid.uuid4().hex[:8],
        'enabled': True,
        'project_id': pid,
        'task': task,
        'workflow_id': workflow_id,
        # Who runs it. "" inherits the project's default_character, exactly as
        # a manual dispatch does — a schedule should not be the one surface
        # where a project's persona silently stops applying.
        'character': character,
        # Engine pin; '' inherits the project default, as a chat does.
        'model': model,
        'effort': effort,
        'description': (data.get('description') or '').strip(),
        'continue_session': bool(data.get('continue_session', True)),
        'billing': data.get('billing', 'auto'),
        'schedule_type': stype,
        'time': data.get('time', '09:00'),
        'days': data.get('days', []),
        'interval_minutes': data.get('interval_minutes', 60),
        'run_at': data.get('run_at', ''),
        'cron_expr': data.get('cron_expr', ''),
        # once-only: delete the row after it fires instead of keeping it disabled.
        'delete_after_run': bool(data.get('delete_after_run', False)),
        # Optional gate checked on each due tick (mc/schedule_conditions.py);
        # None = fire on every tick, as before.
        'run_condition': run_condition,
        'last_run': None,
        'next_run': None,
        'created_at': now_iso(),
    }
    if role_target:
        sched['steward_role'] = data['steward_role']
        sched['character'] = data.get('character', '')
        sched['enabled'] = data.get('enabled', True)
    sched['next_run'] = _compute_next_run(sched)
    return sched, None


@_role_writes.serialized_write
def create_schedule_from_spec(data: dict):
    """Shared create path, including human-only role assignment validation."""
    if 'steward_role' in data:
        return _role_writes.create(data, _build_schedule_from_spec)
    sched, err = _build_schedule_from_spec(data)
    if err:
        return None, err

    return _role_writes.append_ordinary(sched)


@bp.route('/api/schedules', methods=['POST'])
def create_schedule():
    data = request.get_json() or {}
    if (data.get('workflow_id') or '').strip():
        # Scheduling a workflow is a human act (MC-1188); plain task schedules
        # stay open to agents.
        refusal = _wf_gate.refuse_if_agent_caller()
        if refusal:
            return refusal
    sched, err = create_schedule_from_spec(data)
    if err:
        return err
    return jsonify(sched), 201


@bp.route('/api/schedules/<schedule_id>', methods=['PUT'])
@_role_writes.schedule_mutation('update')
def update_schedule(schedule_id):
    data = request.get_json() or {}
    schedules = _load_schedules()
    sched = next((s for s in schedules if s['id'] == schedule_id), None)
    if not sched:
        return jsonify({'error': 'not found'}), 404
    # MC-1188: a row that IS a workflow schedule, or would BE one after this
    # edit, is human-only -- so an agent cannot convert one into a task
    # schedule either. Pausing (enabled=false and nothing else) is open to any
    # caller: stopping a misbehaving schedule is the safe direction.
    if ((sched.get('workflow_id') or (data.get('workflow_id') or '').strip())
            and not _wf_gate.is_pause_only(data, sched)):
        refusal = _wf_gate.refuse_if_agent_caller()
        if refusal:
            return refusal
    if data.get('billing', 'auto') not in ('auto', 'subscription'):
        return jsonify({'error': 'billing must be auto or subscription'}), 400
    # Same reason as create: a type nothing can schedule turns a working row
    # into an enabled one that never fires again, silently.
    if 'schedule_type' in data and data['schedule_type'] not in SCHEDULE_TYPES:
        return jsonify({'error': f'unknown schedule_type {data["schedule_type"]!r}; '
                                 f'expected one of {sorted(SCHEDULE_TYPES)}'}), 400

    # MC-871 Q4: same mutual-exclusion rule as create, checked against the
    # MERGED result -- an edit that clears `task` while leaving a stale
    # `workflow_id` in place (or vice versa) is just as invalid as sending
    # both at create time.
    target_task = (data.get('task', sched.get('task', '')) or '').strip()
    target_workflow_id = (data.get('workflow_id', sched.get('workflow_id', '')) or '').strip()
    if bool(target_task) == bool(target_workflow_id):
        return jsonify({
            'error': 'exactly one of task or workflow_id is required'}), 400
    if target_workflow_id and not _wf.get_workflow(target_workflow_id):
        return jsonify({'error': f'workflow {target_workflow_id!r} not found'}), 400

    # Re-validate against the project this row will END UP on: moving a
    # schedule to another project can orphan a project-scoped persona, and the
    # PUT is the last moment anything can say so. Not applicable to a
    # workflow-targeted row -- see create_schedule_from_spec's reasoning.
    if not target_workflow_id and ('character' in data or 'project_id' in data):
        target_pid = data.get('project_id', sched.get('project_id', ''))
        raw = data.get('character', sched.get('character', ''))
        character, cerr = _validated_schedule_character(raw, target_pid)
        if cerr:
            return cerr
        sched['character'] = character

    if 'model' in data or 'effort' in data:
        if target_workflow_id and (data.get('model') or data.get('effort')):
            return jsonify({
                'error': 'model/effort cannot be set on a workflow-targeted '
                         'schedule; pin them on the workflow steps'}), 400
        eerr = _wf.engine_field_errors(data, 'schedule')
        if eerr:
            return jsonify({'error': '; '.join(eerr)}), 400
        for key in ('model', 'effort'):
            if key in data:
                sched[key] = (data.get(key) or '').strip()

    if 'run_at' in data:
        rerr = _run_at_error(data.get('run_at'))
        if rerr:
            return jsonify({'error': rerr}), 400

    # Validated against the MERGED row, like task/workflow_id above: switching
    # an existing conditioned row to `once` or to a workflow target is as
    # invalid as sending both on create.
    merged_type = data.get('schedule_type', sched.get('schedule_type', 'once'))
    cond_raw = data['run_condition'] if 'run_condition' in data else sched.get('run_condition')
    cond, rcerr = _schedule_conditions.normalize_condition(
        cond_raw, schedule_type=merged_type, workflow_target=bool(target_workflow_id))
    if rcerr:
        return jsonify({'error': rcerr}), 400
    sched['run_condition'] = cond

    was_enabled = bool(sched.get('enabled', True))
    for key in ('project_id', 'task', 'workflow_id', 'description', 'continue_session',
                'schedule_type', 'time', 'days',
                'interval_minutes', 'enabled', 'run_at', 'cron_expr',
                'delete_after_run', 'billing'):
        if key in data:
            sched[key] = data[key]
    _note_enabled_change(sched, was_enabled, data)

    # Recompute next_run
    sched['next_run'] = _compute_next_run(sched)
    _save_schedules(schedules)
    return jsonify(sched)


@bp.route('/api/schedules/<schedule_id>', methods=['DELETE'])
@_role_writes.schedule_mutation('delete')
def delete_schedule(schedule_id):
    schedules = _load_schedules()
    before = len(schedules)
    schedules = [s for s in schedules if s['id'] != schedule_id]
    if len(schedules) == before:
        return jsonify({'error': 'not found'}), 404
    _save_schedules(schedules)
    _skip_log.forget(SCHEDULES_PATH, schedule_id)
    return jsonify({'ok': True})


@bp.route('/api/schedule/<schedule_id>/run-now', methods=['POST'])
def schedule_run_now(schedule_id):
    """Manually fire a schedule's task right now without disturbing its cadence.

    Updates last_run for visual feedback but leaves next_run/enabled untouched —
    the schedule still fires at its normal cadence; this is an extra dispatch.
    """
    schedules = _load_schedules()
    loaded = copy.deepcopy(schedules)
    sched = next((s for s in schedules if s.get('id') == schedule_id), None)
    if not sched:
        return jsonify({'error': 'schedule not found'}), 404
    if _role_model.is_role(sched):
        result = _role_dispatch.scheduler_fire(sys.modules[__name__], schedule_id)
        return jsonify(result), (200 if result['ok'] else 409)
    workflow_id = sched.get('workflow_id', '')
    if workflow_id:
        # Human-only (MC-1188). The cadence fire does not come through here.
        refusal = _wf_gate.refuse_if_agent_caller()
        if refusal:
            return refusal
        # Same branch the cadence fire takes (MC-871 Q4) — "Run Now" is an
        # extra dispatch, not a different code path, so it inherits the same
        # deleted/disabled/busy guards for free.
        try:
            run = _wf.start_run(workflow_id, trigger_type='schedule', billing=sched.get('billing', 'auto'))
        except KeyError:
            return jsonify({'error': f'workflow {workflow_id!r} not found'}), 404
        except RuntimeError as e:
            return jsonify({'ok': False, 'busy': True, 'error': str(e)}), 409
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
        sched['last_run'] = now_iso()
        sched.pop('last_error', None)
        sched.pop('last_error_at', None)
        _role_writes.save_runtime_schedules(schedules, loaded)
        return jsonify({'ok': True, 'run': run})
    pid = sched.get('project_id', '')
    task = sched.get('task', '')
    if not pid or not task:
        return jsonify({'error': 'schedule missing project or task'}), 400
    cont = sched.get('continue_session', True)
    # Continue the schedule's existing thread/tab when possible (same as the
    # cron path) instead of always minting a new session_id → new tab.
    if cont:
        prev_sid = _latest_session_id_for_schedule(pid, schedule_id)
        if prev_sid:
            pcur = load_project(pid)
            if pcur:
                try:
                    outcome = _scheduled_continue(pcur, pid, prev_sid,
                                                  _scheduled_run_marker() + task)
                except _isolated_launch.RevivalRefused as e:
                    sched['last_error'] = str(e)
                    sched['last_error_at'] = now_iso()
                    _role_writes.save_runtime_schedules(schedules, loaded)
                    return jsonify({'ok': False, 'refused': True, 'session_id': prev_sid,
                                    'error': str(e)}), 409
                except Exception as e:
                    if not _delivery_failure.is_delivery_error(e):
                        raise
                    _delivery_failure.record_failure(pid, schedule_id, prev_sid, task, e)
                    sched['last_error'] = str(e)
                    sched['last_error_at'] = now_iso()
                    _role_writes.save_runtime_schedules(schedules, loaded)
                    return jsonify({'ok': False, 'delivered': False, 'session_id': prev_sid,
                                    'error': str(e)}), 502
                if outcome == 'busy':
                    return jsonify({'ok': False, 'busy': True,
                                    'session_id': prev_sid,
                                    'error': 'previous run still active'}), 409
                if outcome in ('appended', 'revived'):
                    sched['last_run'] = now_iso()
                    sched.pop('last_error', None)
                    sched.pop('last_error_at', None)
                    _role_writes.save_runtime_schedules(schedules, loaded)
                    return jsonify({'ok': True, 'session_id': prev_sid,
                                    'continued': outcome})
    resume_id, resume_provider = '', ''
    if cont:
        resume_id = _latest_claude_sid_for_schedule(pid, schedule_id)
        if resume_id:
            resume_provider = _schedule_resume_provider(pid, schedule_id, resume_id)
    reuse_sid = ''
    dispatch_task = task
    iso_kw = {}
    if resume_id:
        reuse_sid = (_session_owning_resume(pid, schedule_id, resume_id)
                     or _newest_run_session_id_for_schedule(pid, schedule_id))
        dispatch_task = _scheduled_run_marker() + task
        if reuse_sid:
            # MC-1165 r8: this cold resume bypasses _scheduled_continue (it
            # returned None), so apply the isolation boundary here or Run Now
            # on an isolated session resumes in main. Same helper and refusal
            # shape as the _scheduled_continue refusal above; never dispatches.
            try:
                iso_kw = _isolated_resume_kwargs(
                    pid, reuse_sid, load_project(pid) or {},
                    logged=_row_flags_isolated(pid, reuse_sid),
                    who='schedule-run-now')
            except _isolated_launch.RevivalRefused as e:
                sched['last_error'] = str(e)
                sched['last_error_at'] = now_iso()
                _role_writes.save_runtime_schedules(schedules, loaded)
                return jsonify({'ok': False, 'refused': True, 'session_id': reuse_sid,
                                'error': str(e)}), 409
    try:
        sid = _dispatch_agent_internal(pid, dispatch_task, resume_id=resume_id,
                                       trigger_type='schedule',
                                       trigger_id=schedule_id,
                                       reuse_session_id=reuse_sid,
                                       provider_override=resume_provider,
                                       character=sched.get('character') or '',
                                       **iso_kw,
                                       **_schedule_engine_kwargs(sched))
    except _isolated_launch.RevivalRefused as e:
        # MC-1165 r9: the isolated conversation is still live (or its tree is
        # gone); same 409 shape as the refusals above, never a second run.
        sched['last_error'] = str(e)
        sched['last_error_at'] = now_iso()
        _role_writes.save_runtime_schedules(schedules, loaded)
        return jsonify({'ok': False, 'refused': True, 'session_id': reuse_sid,
                        'error': str(e)}), 409
    except ValueError as e:
        code = 404 if 'not found' in str(e) else 400
        return jsonify({'error': str(e)}), code
    except FileNotFoundError:
        return jsonify({'error': 'Selected provider CLI not found'}), 500
    except Exception as e:
        return jsonify({'error': f'dispatch failed: {e}'}), 500
    sched['last_run'] = now_iso()
    sched.pop('last_error', None)
    sched.pop('last_error_at', None)
    _role_writes.save_runtime_schedules(schedules, loaded)
    return jsonify({'ok': True, 'session_id': sid, 'resumed': bool(resume_id)})


@bp.route('/api/schedule/<schedule_id>/runs')
def schedule_runs(schedule_id):
    """Return paginated agent_log entries dispatched by this schedule.

    Query params:
      limit  page size (default 50)
      offset rows to skip (default 0)

    Response shape: {runs, total, offset, limit}.
    `total` is the total matching across all pages (lets the FE render
    pagination controls). `runs` is the requested slice.
    """
    try:
        limit = int(request.args.get('limit', 50))
    except Exception:
        limit = 50
    try:
        offset = int(request.args.get('offset', 0))
    except Exception:
        offset = 0
    if limit < 1: limit = 50
    if limit > 200: limit = 200
    if offset < 0: offset = 0

    schedules = _load_schedules()
    sched = next((s for s in schedules if s.get('id') == schedule_id), None)
    if not sched:
        return jsonify({'error': 'schedule not found'}), 404
    workflow_id = sched.get('workflow_id', '')
    if workflow_id:
        # A workflow run record has a different shape from an agent_log entry
        # (steps/status/trigger, not session_id) — `kind` lets the frontend
        # pick the right renderer instead of guessing from field presence.
        runs = _wf.list_runs(workflow_id, limit=1000)
        total = len(runs)
        page = runs[offset:offset + limit]
        return jsonify({
            'kind': 'workflow',
            'runs': page,
            'total': total,
            'offset': offset,
            'limit': limit,
        })
    pid = sched.get('project_id', '')
    # Ticks a run condition skipped (no agent started, so no agent_log row).
    # Only the first page carries them; they are a short bounded list.
    skips = _skip_log.list_for(SCHEDULES_PATH, schedule_id) if offset == 0 else []
    if not pid:
        return jsonify({'runs': [], 'total': 0, 'offset': 0, 'limit': limit,
                        'skips': skips})
    log = _load_agent_log(pid)
    runs = [e for e in log if _regular_chat.from_schedule(e, schedule_id)
            and (not e.get(_regular_chat.KEY) or e.get(_regular_chat.SCHEDULE_HISTORY))]
    total = len(runs)
    page = runs[offset:offset + limit]
    return jsonify({
        'runs': _enrich_run_entries(page),
        'total': total,
        'offset': offset,
        'limit': limit,
        'skips': skips,
    })
