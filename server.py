#!/usr/bin/env python3
# Python-version preflight — keep FIRST. server.py is a direct entry point
# (python server.py) and is also imported by app.py's Flask thread; either path
# rejects a too-old interpreter before the 3.10+ import chain loads.
from mc import preflight  # noqa: F401
from mc import run_ledger_chat as _run_ledger_chat  # dac7c0e5: a row per chat turn
from mc import launch_marker as _launch_marker  # per-launch unattended marker (MC-1040)
from mc.proc_kill import POPEN_NEW_SESSION

import hashlib
import json
import os
import shutil
import uuid
import subprocess
import sys
import threading
import concurrent.futures
import time as _time
from pathlib import Path
from typing import Dict, Optional
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, send_from_directory, request, send_file, abort, Response, redirect
import secrets

from mc import vault_restart_handover as _vault_restart_handover
_vault_restart_handover.capture_inherited_channel()

import mc.skills as _skills
import mc.mcp as _mcp
import mc.mcp_installer as _mcpinst
import mc.marketing_preview as _marketing_preview  # P1-1 Tier 1a (blueprint)
import mc.agent_runtime as _agent_runtime  # Multi-provider abstraction
from mc import dashboard_assets, locations


def _resolve_dirs():
    """Resolve application and data directories.

    Frozen (PyInstaller): assets from sys._MEIPASS, user data in %APPDATA%/MissionControl.
    Dev mode: both point to the repo root (backward-compatible).
    """
    source_root = Path(__file__).parent
    app_dir = Path(sys._MEIPASS) if getattr(sys, 'frozen', False) else source_root
    return app_dir, locations.app_data_root(source_root)

_APP_DIR, _DATA_ROOT = _resolve_dirs()
STATIC_DIR = str(_APP_DIR / 'static')
_POPEN_FLAGS = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if sys.platform == 'win32' else 0
_STARTUPINFO = None
if sys.platform == 'win32':
    _STARTUPINFO = subprocess.STARTUPINFO()
    _STARTUPINFO.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    _STARTUPINFO.wShowWindow = 0  # SW_HIDE


# ── Claude binary resolution + pid/kill/window helpers ── moved to
# mc/blueprints/agent_routes.py (1.12). Inbound shims for the stayer call
# sites (reaper, condense, scheduler, runtime hooks) bind at the agent
# stanza below.

app = Flask(__name__, static_folder=STATIC_DIR)
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50 MB max upload

# ── Remote-access provider discovery ── moved to
# mc/blueprints/remote_routes.py (1.7) with the rest of the remote family.
# The import side-effect (mc_remote_iface + provider self-registration) now
# fires at that module's import in the remote stanza below; the registry is
# only read at request/loop time, so timing is equivalent.

# ── Configuration ────────────────────────────────────────────────────────────

CONFIG_PATH = _DATA_ROOT / 'config.json'

def _load_config():
    """Load config.json, creating with defaults if it doesn't exist."""
    # Imported here, like migrate_desk_v1_default below: this function is
    # also run on its own, outside this module's namespace.
    from mc.condense_mode import DEFAULT as _condense_mode_default
    from mc.locations import projects_folder
    defaults = {
        'port': 5199,
        'shared_rules_path': str(_DATA_ROOT / 'data' / 'SHARED_RULES.md'),
        'projects_base': str(Path.home()),
        'auto_workspace_base': str(projects_folder()),
        # Off by default: a project's workspace folder must never be the
        # running install's own source tree (2026-09-14, a user's "Blocked
        # update" report — root cause was a project pointed there with
        # nothing to stop it, so an agent ended up editing Clayrune's own
        # code). A source-checkout dev box (this one included) legitimately
        # wants exactly that, so it's one explicit opt-in flag, not a
        # heuristic — see project_routes._refuse_project_path_in_install_dir.
        'allow_project_in_install_dir': False,
        # First-run provider choice (MC — "which AI do you work with?"). ''
        # means unset: every resolver that reads this key already falls back
        # to 'claude' with `or 'claude'` (agent_routes.py, hivemind_routes.py,
        # mc.agent_runtime.default_runtime_name), so an existing install that
        # never sees the picker keeps behaving exactly as before. Set by the
        # onboarding provider-choice step or Settings -> Default provider.
        'default_provider': '',
        'hivemind_role_fallbacks': {},
        'hivemind_complexity_tiers': {},
        # Set true once first-run SETUP (Welcome -> Agent connections ->
        # Essentials) has been completed or skipped. Gates the first-run flow;
        # the guided tour is gated separately by localStorage `walkthrough_done`.
        'setup_completed': False,
        # Legacy compatibility only. New preferences are scoped by provider;
        # unset means the CLI's native default. First-run recommends Balanced.
        'agent_model': '',
        'provider_defaults': None,
        'agent_effort': '',
        'agent_max_turns': 0,
        'agent_permission_mode': '',
        'desktop_mode': False,
        'user_name': '',
        'agent_name': '',
        # The default agent's FACE, same shape as a persona's: an emoji or
        # `fig:<name>`. A hired type carries its face in its own file, which
        # survives everything; the default agent had no such slot at all, so the
        # only way to give it one was a per-session Floor label — keyed on the
        # session id, and therefore gone the moment a new chat starts.
        'agent_avatar': '',
        # Persistent agent process (Mode B). Default ON (2026-06-04) — streaming
        # is the standard runtime: one long-lived `claude` per chat, follow-ups
        # written to stdin. A fresh install gets Mode B. Existing config.json
        # files keep their saved value (the merge below preserves it), so this
        # flip only reaches new installs / configs that predate the key.
        'use_streaming_agent': True,
        # Live activity states (2026-07-11). ON → claude is spawned with
        # --include-partial-messages, the readers derive a transient
        # thinking/writing/tool flag from the content_block deltas, and the chat
        # shows a spinner vs. dots instead of one undifferentiated bubble.
        # OFF (default) → no flag, no stream_event, no `activity` SSE event, and
        # the UI falls back to the plain typing dots. Experimental; flip off to
        # revert completely (no persisted state, no transcript impact).
        'activity_states_enabled': False,
        # P2-1/P2-2 upload limits. 0 = unlimited (default → no behavior
        # change; enforcement is opt-in). upload_quota_bytes caps a
        # project's cumulative backlog-attachment storage;
        # upload_max_file_bytes caps any single uploaded file. Both can be
        # overridden per-project via the arbitrary-key update_project path.
        'upload_quota_bytes': 0,
        'upload_max_file_bytes': 0,
        # WARN-ONLY per-project logical delivery payload usage. 0 disables
        # the advisory; it is never a dispatch/completion limit.
        'delegation_payload_warning_bytes': 1024 ** 3,
        'log_level': 'info',  # P2-3: debug|info|warn|error gate for _log()
        # Scheduler master kill-switch. True = no schedule and no steward
        # dispatches, at any hour; only agents the user starts by hand run.
        # Per-schedule `enabled` flags are untouched, so flipping this back
        # restores the prior state exactly. Read live by _scheduler_loop.
        'scheduler_paused': False,
        'condense_threshold_kb': 30,
        'condense_model': '',
        'condense_enabled': True,
        # Leg C executor. 'structured' (the default since 2026-11-17) = one
        # non-agentic JSON model call applied server-side through the
        # leaf-locked writer. 'agent' = legacy free claude -p + Write tool,
        # kept for a config that says so. The default is spelled once, in
        # mc/condense_mode.py. See docs/CONDENSE_STRUCTURED_DESIGN.md.
        'condense_mode': _condense_mode_default,
        'index_line_budget': 160,      # SPEC §3 Leg C model-tier target (lines)
        'index_line_hard_floor': 185,  # SPEC §3 Leg C mechanical floor (lines)
        # What we're willing to spend on the auto-loaded MEMORY.md every single
        # prompt of every session. ~6k tokens at the default. A CHOSEN BUDGET,
        # not a hard limit — see mc/memory.py's _INDEX_BYTE_CAP note.
        'index_byte_budget': 24 * 1024,
        # MC-892 U1: who may let a machine-stamped index line move to the
        # fold file. 'closed' = nobody (over budget, the new line is refused);
        # 'verdict' = only a line a delivery verdict passes; 'ungated' = the
        # MC-1266 behaviour. Read in mc/memory_index_guard.py; an unknown
        # value means 'closed'.
        'index_fold_gate': 'closed',
        # MC-1134 U1: what a managed memory write does when the Claude CLI is
        # cutting the index (over 200 lines or 25,000 characters). 'report'
        # tells a person and changes no file; 'repair' shortens long lines,
        # then moves the cut lines to the fold file; 'off' does nothing.
        # Read in mc/memory_index_fit.py; an unknown value means 'report'.
        'index_cli_fit': 'report',
        'scribe_enabled': True,        # SPEC §3 Leg A session-end scribe
        'thread_names_enabled': True,
        'scribe_model': '',            # '' -> 'haiku'
        'scribe_reconcile_enabled': True,  # Fix B startup reconciliation
        'scribe_reconcile_cap': 5,     # max reconciled sessions/project/boot
        'scribe_checkpoint_enabled': False,  # SPEC §3.A.MID Step 6 — default OFF
        'scribe_checkpoint_kb': 0,     # mid-session cadence (KB new transcript); 0=disabled
        # Ask the session-end scribe for the CAUSE, not just the event, and append
        # it as `_why:_ <note>`. Terminal entries only, omitted when the session
        # had no real diagnosis. docs/RESEARCH_HYPERAGENTS.md.
        'scribe_why_enabled': True,

        # Offline question channel (mc/question_channel.py). When an agent asks a
        # question and NOBODY is watching the session (a schedule, a steward cycle,
        # or just a closed tab), the interactive form renders to an empty room and
        # the run hangs. These route it somewhere the user will actually see it.
        'question_channel': 'email',      # 'email' | 'off'
        'question_channel_to': '',        # '' -> the night-mail default recipient
        'question_channel_grace_s': 45,   # wait this long for a viewer before sending
        'question_channel_poll_s': 120,   # how often to scan the inbox for replies

        # Daily agent-CLI update (MC-1025, mc/cli_update.py): ON for every
        # install (Ron, 2026-10-01 -- a stale CLI broke Keegan's runs with no
        # warning). Settings -> Providers toggles it; read live, no restart.
        'cli_auto_update_enabled': True,

        # Daily update-check ping (mc/update_ping.py; Ron 2026-11-05). ON by
        # default, but nothing is sent until the user has been SHOWN the
        # disclosure (first-run step / one-time notice -> update_ping_disclosed).
        # DO_NOT_TRACK=1 or CLAYRUNE_NO_PING=1 in the environment is a hard off.
        # update_ping_url is config.json only, deliberately not Settings-editable.
        'update_ping_enabled': True,
        'update_ping_disclosed': False,
        'update_ping_url': 'https://clayrune.io/api/ping',

        # Daily copy of every project's memory directory (mc/memory_snapshot.py).
        # ON by default; keeps the newest 14 automatic snapshots per project.
        # An empty destination means ~/.clayrune/memory-snapshots. Read live.
        'memory_snapshot_enabled': True,
        'memory_snapshot_keep': 14,
        'memory_snapshot_dest_dir': '',

        # Prevent automatic system sleep while Clayrune runs (mc/wake_lock.py).
        # The product runs agents on the user's own box; if it sleeps, the agent
        # stops. Off by default — opt-in per install.
        'keep_awake_enabled': False,
        'keep_awake_poll_s': 20,
        'long_session_advisory_enabled': False,  # soft "restart long Mode-B session" nudge
        'long_session_advisory_turns': 25,      # num_turns threshold for that nudge
        # Token-based auto-fresh (docs/CONTEXT_ECONOMY_SPEC.md §2) — a live
        # session's last-recorded per-turn context_tokens (mc.agent_runtime.
        # normalize_context_tokens) crossing this rolls it to a fresh session
        # automatically, no prompt (Ron, 2026-09-18). 0 disables. The existing
        # 5 MB _SESSION_SIZE_LIMIT byte check stays as an independent backstop
        # -- either trigger can fire a rollover.
        'context_rollover_tokens': 200000,
        # Mid-turn rollover (mc/midturn_rollover.py): the check above only runs
        # when a message ARRIVES, so a dispatched worker with one prompt and a
        # long tool loop climbs past the threshold unchecked. ON = roll it at
        # the next tool_result boundary (Claude streams only). Default OFF until
        # reviewed; rolls are logged to data/midturn_rollover_log/.
        'midturn_rollover_enabled': False,
        # Plan stall guard (mc/plan_record.py, MC-1174): at turn end, a session
        # that wrote a plan record with units still `pending`, nothing in flight
        # and no `waiting_ron` unit gets a "[Plan check]" follow-up turn (at
        # most two while the plan stays unchanged). Inert for any session that
        # never writes a plan. Read live; no restart.
        'plan_stall_guard_enabled': True,
        # Per-agent skill scoping (mc/skill_scoping.py): an agent whose type
        # declares `skills` gets those + the project's own skills at full
        # description and every other installed skill name-only (still
        # callable). Undeclared agents are untouched. Default OFF.
        'agent_skill_scoping_enabled': False,
        # Idle-session eviction — reclaim a warm Mode B fleet (claude.exe + its
        # MCP servers) after long inactivity; the next message transparently
        # respawns it with `-r <csid>` (full context preserved). Default OFF;
        # enable after validation, same posture as scribe_checkpoint. [2026-06-03]
        'idle_eviction_enabled': False,
        'idle_eviction_minutes': 60,    # idle minutes before a warm session is evicted
        # MC-958: how long a Mode B turn that ended with a background job still
        # running may hold its spawner callback (and dodge idle-eviction) while
        # the CLI waits to wake itself. Past it the spawner gets an interim
        # report. 0 = no cap. See mc/background_tasks.py.
        'background_wait_max_minutes': 120,
        # Secrets vault idle auto-lock (MC-949 follow-up, mc/secrets_store.py):
        # minutes of no key use before the unwrapped master key is cleared
        # from memory and a human must unlock again. 0 = never auto-lock
        # (the pre-existing behavior — unlock lasts the rest of the process
        # life). Only takes effect once a passphrase is actually configured;
        # a no-op otherwise.
        'vault_idle_lock_minutes': 120,
        'vault_keep_unlocked_on_restart': True,
        # Phase 4 Distiller (v2.1 §11 global keys).
        # Self-learning observer parallel to Scribe — extracts cross-session
        # patterns into _proposed/ for human review. Best-effort, never load-
        # bearing. Default ON; flip distiller_enabled_global=False to kill all
        # paths. distiller_cross_project_enabled gates only the cross-project
        # walk independently. See docs/SKILLS_CURATION_PHASE4_SPEC_V2.md.
        'distiller_enabled_global': True,
        # Skill / preference proposals (docs/LEARNING_PLAN_2026-12.md step 1).
        'distiller_write_lessons': False,
        'distiller_cross_project_enabled': True,
        'distiller_model': '',                  # '' → haiku
        'distiller_window_days': 30,
        'distiller_cost_cap_tokens_per_project_per_day': 100000,
        'distiller_proposal_dedupe_days': 7,
        # Preferences carry content + are human-gated at promotion, so they
        # generate on first observation (recurrence 1) instead of waiting for
        # the 3x topic/skill threshold that structurally never fires for
        # single-task sessions. Recurrence becomes a ranking signal, not a gate.
        'distiller_preference_min_recurrence': 1,
        'distiller_cross_project_walk_debounce_session_count': 5,
        'distiller_cross_project_walk_debounce_seconds': 600,
        # SPEC §3 Leg B deterministic read floor. Raised 3 -> 6 on 2026-08-05
        # once BM25 made the ranking trustworthy: replaying 142 real tasks,
        # topk=3 reaches 40/75 topic files and topk=6 reaches 59/75 — the dark
        # set more than halves for ~300 extra tokens/prompt, against a ~6k-token
        # auto-loaded index. Measured by tools/memory-eval/scorer_ab.py.
        'read_floor_topk': 6,
        # Link expansion: after BM25 picks its topk, follow one `[[wikilink]]`
        # hop out of each hit and APPEND up to N extra notes (out-links first,
        # then back-links). The links are hand-authored "read this too" edges a
        # past session left behind; until 2026-08-09 nothing parsed them, so
        # they were decoration. Appended, never substituted — this cannot push a
        # lexical match out of the floor. 0 disables.
        'read_floor_link_expand': 2,
        # ── Ranker constants (S4, 2026-08-16) ────────────────────────────────
        # All three DEFAULT TO TODAY'S BEHAVIOUR, so shipping them changes
        # nothing measurable; each is judged and flipped on its own evidence.
        # They must also appear in _CONFIG_EDITABLE_KEYS or a PUT returns 200
        # with `updated: []` — looks like it worked, does nothing.
        # `b` controls how hard BM25 normalises for document length. 1.0
        # normalises fully; 0.75 is the textbook default and what shipped.
        'bm25_b': 0.75,
        # How many times a topic file's own name is folded into its token
        # stream — a cheap title-field boost. Higher favours title matches.
        'bm25_title_boost': 3,
        # Ranker levers of 2026-12-23 (72a517c5). Auto-written mint_* notes are
        # length-normalised among themselves (memory.py _mem_len_class): ON,
        # False is the rollback. Function words left out of a query before
        # scoring (mc/memory_query.py): OFF until someone decides the trade
        # written up in that file.
        'bm25_mint_length_class': True,
        'memory_query_stopwords': False,
        # Cap on how many read-floor slots archive lines may take. The archive
        # outnumbers topic files ~30:1, so it can crowd out whole notes. 0 = off.
        'read_floor_archive_quota': 0,
        # Exploration read-floor — surfaces the Distiller's captured
        # EXPLORATION.md proposals back into a new session's context (the
        # learning-loop closer). Ships default-ON; flip enabled=false to
        # revert to write-only _proposed/ behavior. Kept small (topk=2) so
        # the cache-warmed context stays lean.
        'exploration_readback_enabled': True,
        'exploration_read_floor_topk': 2,
        # First-party `clayrune` MCP server (BUILTINS-7a): typed cross-session
        # messaging tools for any MCP-capable session. Added to the per-launch
        # selection only where the user has not chosen an explicit MCP list.
        'clayrune_mcp_enabled': True,
        # Cross-agent coordination layer — Phase 0 (awareness-only). Surfaces
        # OTHER live agents' current tasks + recently-landed commits into a
        # session's read-floor so concurrent siblings on one project stop
        # duplicating/contradicting each other. Best-effort, never load-bearing;
        # ships default-OFF. Design: docs/COORDINATION_LAYER_DESIGN.md (9518ec62).
        'coordination_enabled': False,
        'coordination_read_floor_topk': 3,
        # Opt-in escalation: let the coordination daemon actively INTERRUPT a
        # live agent on a hard conflict (a fresh sibling commit overlapping its
        # task). Default OFF — the ⚠ CONFLICT line in the read-floor is the
        # non-disruptive default surface; this turns on the disruptive push.
        'coordination_interrupt_enabled': False,
        # Per-agent git worktree isolation (b264200a). When on, the 2nd+
        # CONCURRENT agent on a project runs in its own worktree+branch so two
        # agents can no longer silently clobber each other's edits; work is
        # merged back when the session ends. A project with one live agent is
        # completely unaffected. Default OFF.
        'worktree_isolation_enabled': False,
        # Generalized steward-fence arming (2026-09-14,
        # UNATTENDED_AGENT_PERMISSIONS_AUDIT). The steward reversibility fence
        # (steward/fence.py) originally enforced ONLY for sessions carrying the
        # literal `[Steward cycle]` transcript marker — every other unattended
        # launch path (schedule, workflow step, agent-to-agent dispatch,
        # hivemind worker) ran with --dangerously-skip-permissions and NO
        # backstop, in any project where a human had already turned steward ON
        # for that project (the fence hook is only ever installed there).
        # Default ON: a scheduled/workflow/dispatched/hivemind session now
        # gets the same catastrophic-command backstop the steward already has.
        # Off-switch for a legitimate unattended job the fence turns out to
        # block: flip this to False from Settings. It is one of
        # _CONFIG_EDITABLE_KEYS, so PUT /api/config already refuses an
        # unattended caller for it (F5) — only a human can turn it back off.
        'fence_unattended_enabled': True,
        # Restricted, source-pinned Aider. Human opt-in only; no full-CLI fallback.
        'aider_restricted_adapter_enabled': False,
        # MC-1148 dark telemetry API; no ingest service until explicitly enabled.
        'test_run_progress_enabled': False,
        'project_open_timing_enabled': True,
        # MC-1171: one chat status line when a test run's exit status is
        # hidden from Clayrune (piped, followed by another command, || true,
        # an unreadable script). Report only; read live, every engine.
        'masked_test_verdict_enabled': True,
        # MC-1179 SF30: days a finished test run is kept before the daily
        # sweep deletes it (mc/test_run_retention.py). 0 keeps everything;
        # a run still active is never deleted by age.
        'test_run_retention_days': 14,
        # UNATTENDED_AGENT_PERMISSIONS_AUDIT §4 risk #1: Codex has no fence
        # equivalent (steward/fence.py is a Claude Code PreToolUse hook), so
        # every Codex session ever ran with
        # --dangerously-bypass-approvals-and-sandbox — real, OS-level
        # sandboxing was never wired up at all. Default ON: an unattended
        # Codex launch (schedule/workflow/dispatch/hivemind trigger_type) now
        # runs `-s workspace-write` (confined to the launch cwd, tested live
        # on Windows — a write outside cwd is denied at the OS layer, no
        # prompt, no hang) instead of the unconfined bypass flag. Manual
        # (interactive) Codex sessions are unaffected. One of
        # _CONFIG_EDITABLE_KEYS, so only a human can turn it back off.
        'codex_unattended_sandbox': True,
        # Auto-sync vendor context files (2026-09-25): before a non-Claude
        # runtime session starts, mirror CLAUDE.md into that runtime's own
        # natively-loaded context file (AGENTS.md/GEMINI.md/QWEN.md) if it's
        # stale or missing. mc/vendor_context_sync.py; read at dispatch time
        # by mc/blueprints/agent_routes.py (_dispatch_via_runtime) -- no
        # respawn or restart needed. One of _CONFIG_EDITABLE_KEYS.
        'vendor_context_sync_enabled': True,
        'agent_channels': '',
        'agent_remote_control': False,
        'agent_revive_from_log': True,
        'agent_log_backfill_enabled': True,
        'agent_log_backfill_max_per_project': 200,
        'agent_log_backfill_max_age_days': 60,
        # Cold session search (MC-918): SQLite FTS5 over Claude Code
        # transcripts + the agent log, underneath the curated memory index.
        # `session_fts_enabled` is the rollback lever for the whole feature —
        # false turns off both the startup indexer and the /memory/search
        # cold tier. `session_fts_cold_k` is how many cold hits the search
        # route appends by default (a caller can override with ?cold_k=).
        # See mc/memory_fts.py.
        'session_fts_enabled': True,
        'session_fts_cold_k': 5,
        # Per-turn memory delivery (MC-944, MEMORY_DESIGN_V2_SPEC.md §9.6,
        # build-sequence step 5). The dispatch-time read floor only ever ran
        # once, at `_build_agent_context()`; a Mode-B process that stays alive
        # for days never re-entered it. `memory_turn_refresh_enabled` is the
        # rollback lever (mirrors session_fts_enabled): false restores exactly
        # today's behaviour on the two live-followup stdin sites.
        # `memory_turn_budget_bytes` bounds the per-turn notes+positions block
        # mc/memory_turn.py prepends to a live turn — hard cap, logged when it
        # truncates. `memory_turn_cold_probe_enabled` gates the one-hit cold
        # FTS fallback on a warm-floor miss (§9.4's miss condition, per turn).
        'memory_turn_refresh_enabled': True,
        'memory_turn_budget_bytes': 3200,
        'memory_turn_cold_probe_enabled': True,
        # Position full/compact trim (Ron, 2026-09-24): a STANDING POSITIONS
        # hit is exempt from the delivered-set above (Kill 3 — it must
        # re-surface every turn it matches), so before this it rendered in
        # FULL every single time, which was most of the 2-4KB/turn preamble
        # measured on session 87d02846ecc6. `memory_turn_position_compact_
        # enabled` trims a repeat match (same file content hash) to a <=160B
        # one-line reminder after its first full render this conversation;
        # `memory_turn_position_full_every` forces a full re-render at least
        # this often regardless, so a long-lived reminder doesn't drift out
        # of the model's effective attention window forever. False on the
        # first restores today's behaviour (always full) with no respawn.
        'memory_turn_position_compact_enabled': True,
        'memory_turn_position_full_every': 15,
        # Plan-time negation interrupt (MC-944, MEMORY_DESIGN_V2_SPEC.md §5.4,
        # build-sequence step 8, Condition 15). Watches an Agent dispatch
        # prompt or a Write/Edit under docs/**/~/.claude/plans/** for text
        # that re-proposes a standing position, and LOGS it (never blocks,
        # never surfaces to the agent) to data/negation_interrupt_log/ — see
        # mc/negation_interrupt.py. `negation_interrupt_mode` is the switch
        # Condition 15 names: only 'report' is implemented; 'advisory' and
        # 'block' are later stages gated on the false-positive rate this log
        # exists to measure (§16 step 9), not yet built. `_max_hits` caps
        # fires logged per scan (Condition 16); `_window_tokens` is the
        # conjunctive-match window's width, a step-9 tuning input.
        'negation_interrupt_mode': 'report',
        'negation_interrupt_max_hits': 2,
        'negation_interrupt_window_tokens': 40,
        # Per-turn conduct-rule tail (mc/behavior_tail.py) — extends the
        # memory_turn split ("behaviour rules re-deliver every turn, facts
        # deliver once") to the standing reply-shape/no-promise/no-narration
        # rules themselves. A compact (~500B) block appended as the LAST part
        # of every system prompt build (all providers) and, for Claude Mode-B
        # live sessions that never rebuild context, re-prepended to the two
        # direct-stdin-write sites on every turn. Default ON; false restores
        # the pre-existing behaviour (those rules live only once, in the bulk
        # SHARED_RULES.md block) with no respawn needed — both injection
        # sites read this live.
        'behavior_tail_enabled': True,
        # Compact-after-first-turn trim for the tail above (same 2026-09-24
        # change as memory_turn_position_compact_enabled): the two direct-
        # stdin-write sites render the full ~700B block only on the first
        # live turn since the session was created or last respawned/rolled
        # over; every call after that gets the ~250B `_TAIL_COMPACT`
        # reminder instead. False restores full text on every turn.
        'behavior_tail_compact_enabled': True,
        # Per-turn clock (mc/turn_clock.py, Ron 2026-11-03: agents were not
        # time-aware). Every message sent into an agent session gets one
        # leading `[Now <date> <time> <tz> · <elapsed> since your last reply]`
        # line; when the gap exceeds the threshold a short `Since your last
        # reply:` block (commits / backlog status changes / finished sibling
        # sessions, capped at 10 lines, no LLM call) follows it. Default ON;
        # all three read live, no respawn.
        'turn_clock_enabled': True,
        'turn_clock_gap_briefing_enabled': True,
        'turn_clock_gap_threshold_minutes': 30,
        # Artifact coverage (mc/artifact_coverage.py) — at turn end, compare
        # the literal artifacts the user's message named (URL query params,
        # file paths, backticked tokens, ids) against the ACTUAL tool inputs
        # recorded off the stream, and append one advisory line when the agent
        # answered without ever touching something the user specified. Read
        # live per turn; false silences the line with no respawn.
        'artifact_coverage_enabled': True,
        # Model auto-upgrade gate (mc/model_upgrade.py, Piece 2 of the
        # 2026-09-23 model-auto-upgrade spec). ON by default per Ron's rule:
        # a pin auto-upgrades to the newer model in its tier family whenever
        # the newer model's price is known and <= the old one's on both
        # input and output. Applied server-side only, via
        # POST /api/model-upgrades/run; never through an agent writing a
        # character/workflow file directly. False disables the route's
        # apply path (still previews) with no respawn needed — read live.
        'model_auto_upgrade_enabled': True,
        # Mobile brief replies — when on, messages POSTed with client="mobile"
        # get a hidden directive prepended on the way to the claude stdin
        # stream so the agent answers in Telegram-style: short, conversational,
        # one idea per message, no headers/bullets/long code blocks. The user's
        # chat bubble still shows the original message verbatim. Off by default.
        'mobile_brief_replies_enabled': False,
        # Brief replies EVERYWHERE — same hidden-directive mechanism, but not
        # gated on client="mobile". When on, every Claude dispatch (desktop
        # included) gets a device-neutral brevity nudge so the agent answers
        # short and elaborates only when asked. Supersedes the phone-only gate
        # above. Off by default.
        'brief_replies_always_enabled': False,
        # Agents may use an occasional emoji (default OFF — opt-in, the user's
        # choice). One short permission line in the character/voice section of
        # the agent's context; a character's own `emojis` (on/off) overrides it.
        'agent_emojis_enabled': False,
        # Phone notifications show a fixed phrase instead of the agent's words
        # (default OFF). The in-app Inbox keeps the text.
        'push_hide_text_enabled': False,
        # Auto model router (experimental, default OFF). When on, every dispatch
        # runs a cheap Haiku classifier on the prompt and picks Haiku/Sonnet/Opus
        # based on task complexity. When off, the user-selected model is used
        # as-is. The classifier is fail-open: any error falls back to the
        # user-selected model. Side branch feat/auto-model-router — see backlog
        # for the v2 within-turn multi-CC-call variant.
        'auto_model_enabled': False,
        'auto_model_classifier_model': '',  # '' -> 'haiku'
        # Classifier hard timeout (seconds). Blocks the dispatch only until this
        # deadline; on expiry the router fails open to the user-selected model.
        # Without this, a Haiku rate-limit burst would hang dispatches for the
        # underlying claude oneshot's 180s timeout — diagnosed in the analysis
        # doc (docs/DISPATCH_AND_ROUTING_ANALYSIS.md §C.1 step 1).
        'auto_model_classifier_timeout_secs': 8,
        # Per-model context-profile reclassification (backlog 4a11b6a5,
        # mc/context_profile.py). _build_agent_context slims its floor
        # (MEMORY.md session log, recent conversations, recent activity) for
        # a model whose runtime declares it 'lean' (AgentRuntime.
        # context_profile_for). This dict lets a model be reclassified
        # without a code change: {model_id_or_glob: 'full'|'lean'}, checked
        # before the runtime's own declared default. Empty = no overrides.
        'context_profile_overrides': {},
        # Sticky agent settings + respawn-on-flip. Default ON (2026-06-04).
        # When on: (a) the "brief replies everywhere" directive is baked into the
        # spawn-time system prompt (cached, authoritative) instead of being
        # re-prepended to every user turn, and (b) flipping a CLI-flag Tier-1
        # setting (model/effort/…) mid-session resumes live Mode B sessions via -r
        # at the next turn boundary so the change takes effect. System-prompt
        # settings (brief directive, read-floor) apply to FRESH chats only — see
        # _RESPAWN_TRIGGER_KEYS and docs plan respawn-on-setting-flip.md.
        # NOTE: a True default also reaches existing installs whose config.json
        # predates this key (defaults merge under saved values); set it false in
        # config.json to opt out.
        'sticky_agent_settings': True,
        'limit_resume_enabled': True,
        # Browser pane: profile used when a launch names none. '' (the default)
        # keeps the original behaviour — every unnamed launch gets a throwaway
        # profile and therefore starts logged out. Set a name (e.g. 'main') to
        # make the 🌐 Browser button reuse one persistent, signed-in profile.
        # Per-launch opt-out: POST /api/browser/launch {"ephemeral": true}.
        'browser_default_profile': '',
        # Prefer installed Google Chrome for new panes. False uses Playwright.
        'browser_pane_prefer_chrome': True,
        'browser_unattended_operate_enabled': False,
        # Browser pane transport: True (default) speaks CDP over a pipe, so no
        # debugging port exists for another local process to attach to
        # (backlog 6b313cb6). False returns every launch to the TCP port.
        'browser_cdp_pipe': True,
        # Browser pane GPU (MC-1090): True (default) leaves WebGL/WebGPU on so
        # the pane presents a real GPU like a normal Chrome. False restores
        # --disable-gpu for a host whose GPU process misbehaves headless.
        'browser_pane_gpu': True,
        # Hosted sign-in / usage seams (backlog 1d940d0f). config.json only,
        # deliberately NOT in _CONFIG_EDITABLE_KEYS: a hosted pod pins these,
        # and the Settings panel is not where that posture gets flipped.
        # claude_signin_channel: 'auto' (default; today's piped URL-capture +
        # pasted-code relay) | 'terminal' (Claude sign-in only through a real
        # PTY terminal, one-time code typed into the CLI's own prompt; the
        # /code relay route refuses). claude_usage_source: 'local' (default;
        # uses CLI stream events) | 'runner' (reads the status-line document
        # at claude_usage_runner_doc, a path or HTTP(S) URL).
        'claude_signin_channel': 'auto',
        'claude_usage_source': 'local',
        'claude_usage_runner_doc': '',
        # Leaked pane-Chromium sweep (MC-997). A server restart os._exit()s
        # past the atexit browser cleanup, so a throwaway pane Chromium that
        # is never relaunched on the same profile stays running forever with
        # its profile dir locked — 9 trees / ~35 processes found 2026-09-28.
        # Default ON; set false to disable both the startup pass and the
        # periodic loop (see browser_routes.sweep_leaked_pane_chromiums).
        'browser_pane_leak_sweep_enabled': True,
        # Mask API keys and tokens a page shows before /api/browser/read or
        # the element picker hands its text to an agent (mc/browser_read_redact.py).
        'browser_read_redact_secrets': True,

        # ── MEMORY_DESIGN_V2_SPEC.md §16 step 1 (MC-944) ─────────────────────
        # Condition 9: these four were already read from CONFIG.get(...) with a
        # fallback (mc/memory.py) but never appeared in this dict OR in
        # _CONFIG_EDITABLE_KEYS — silently unconfigurable, PUT returned
        # 200 {"updated": []}. Fixed in the same pass as the new keys below;
        # every default here matches the fallback already live in the code, so
        # landing this is a no-op until someone deliberately flips one.
        'positions_enabled': True,               # agent_routes.py:2801
        'read_floor_position_reserve': 2,         # memory.py _position_reserve
        'position_trigger_max_df': 0.10,          # memory.py _position_trigger_max_df
        'continuity_enabled': True,               # memory.py :2571 (Scribe continuity)
        'learning_outcomes_enabled': False,       # mc/learning_outcomes_poll.py (docs/LEARNING_OUTCOMES.md)
        'learning_score_weights': {'human_message': 0.15, 'retry': 0.05, 'ended_in_error': 0.5,
                                   'reverted': 0.5, 'sent_back': 0.25},  # mc/learning_score.py

        # §4.6's thirteen new keys. Three of the thirteen (negation_interrupt_
        # mode, negation_interrupt_max_hits — step 8, a49d269; and the concept
        # behind memory_cold_probe_enabled — step 5's memory_turn_cold_probe_
        # enabled, ba1e955) already shipped out of build-sequence order under
        # names chosen before this pass; they are NOT duplicated here under the
        # spec's table names; see docs/_journal/9adaef68-memory-v2.md. The
        # other ten are new and, except where a docstring below says
        # otherwise, are registered but not yet READ by any code path —
        # later build-sequence steps wire them.
        #
        # §9.1 — the terminal post-split index cap (Condition 37: 8,192 B is a
        # TERMINAL state gated on D4 minting completing, not a day-one value).
        # Inert until the split (step 4) and the demoter (step 10) exist;
        # `index_byte_budget` above remains the live cap until then.
        'memory_index_byte_cap': 24576,
        # §9.2 B2 — SESSION_LOG.md's entry-count ring, built in step 4.
        'session_log_ring': 20,
        # §5.3 — the negation ledger's resident line count and pin cap.
        'negation_ledger_max': 20,
        'negation_pin_max': 5,
        # §9.4 — reserved read-floor slots for negation-bearing units, mirrors
        # read_floor_position_reserve's reserve-not-score-boost admission path.
        'read_floor_negation_reserve': 4,
        # §10.5 — the G1-G4 write-path gates' enforcement switch. report-only
        # for the whole of the minimum viable cut (Condition 15/48: no gate
        # refuses anything before its false-rejection rate has been measured).
        'memory_gate_mode': 'report',
        # §9.4 — cold-FTS hit count the per-turn miss-triggered probe appends.
        # Registered so `mc/memory_turn.py`'s `cold_search(..., limit=1)` can
        # read a configured value instead of a bare literal; default matches
        # today's hardcoded 1, so wiring it in is a no-op until flipped.
        'memory_cold_probe_k': 1,
        # §9.5 — the on-demand fetch budget's per-turn call cap.
        'memory_fetch_calls_per_turn': 3,
        # §6.5 — the deterministic mint-on-close trigger's kill switch.
        'memory_mint_on_close': True,
        # §7.3 — multi-term trigger phrases stay exempt from the single-term
        # df gate; auto-emitted bigrams feed D0's default triggers (step 3).
        'trigger_phrase_bigrams': True,

        # Mid-task memory push (MC-944, Ron's idea 2026-09-14 — generalises
        # the plan-time negation interrupt, negation_interrupt_mode above,
        # from standing positions to the whole memory corpus and from an
        # agent's WRITTEN OUTPUT to its TOOL STREAM). Watches Read/Edit/
        # Write/Grep tool inputs and every tool's result text for a failure
        # signal (error line, exception name, HTTP status), matches it
        # against the corpus via the same mc.memory._memory_search BM25
        # ranker the read floor uses, and LOGS would-send/near-miss
        # decisions (never delivers to the agent) to
        # data/memory_push_log/ — see mc/memory_push.py.
        # `memory_push_mode`: only 'report' is implemented; 'advisory' is a
        # later stage gated on this log's measured precision, not yet built.
        # `memory_push_min_score` is the BM25 score bar for a would-send
        # (measured against the live vault — see mc/memory_push.py's module
        # docstring for the calibration evidence). `memory_push_max_per_turn`
        # caps new fires logged per observed tool call.
        'memory_push_mode': 'report',
        'memory_push_min_score': 15.0,
        'memory_push_max_per_turn': 2,

        # MC-964 Step A (docs/MEMORY_OVERHAUL_PLAN.md #6, RC1 fix). The legacy
        # archive dedupe kept only the LAST line per (day, task[:120]) and
        # silently deleted 62% of the archive, including the 2026-09-17 Codex
        # top-up fact (superseded by an unrelated later line under the same
        # chat title). Content-containment dedupe (mc/memory.py
        # `_dedupe_archive_lines_containment`) is the default now; this flag
        # is the rollback lever back to last-wins, not a feature to reach for.
        'archive_dedupe_legacy_enabled': False,
        # MC-964 T4 (mc/allowance_unverified.py): a vendor exhaustion record
        # with NO reset time (Gemini/Qwen never carry one) goes "unverified"
        # after this many hours and lets exactly one trial run through, so a
        # stale record cannot refuse the only run that could refute it (the
        # 33h Codex blackout). 0 / null / "none" disables. Read live.
        'allowance_unverified_ttl_hours': 24,
        # MC-964 T5 (mc/memory_state_trigger.py): Step D also counts a topic
        # note whose frontmatter says `holds_while: allowance(<vendor>)` or
        # carries dated metadata, not only a bracketed date in the snippet.
        # False restores bracketed-date-only. Read live.
        'allowance_conflict_note_metadata_enabled': True,

        # MC-964 Step E report mode (mc/habit_report.py). Classifies each human
        # message at send time with the Scribe's habit-cue regex and LOGS
        # candidates (data/habit_candidates/); mints nothing. The exclusion
        # keeps complaint-shaped messages ("every time I X, Y happens") out of
        # habit notes, in the report and in the terminal Scribe's mint alike.
        'habit_report_enabled': True,
        'habit_complaint_exclusion_enabled': True,

        # Desk v1 is the only Desk (Home -> campaign -> item); the legacy screen
        # was deleted (MC-1179 pass 04). The frontend no longer reads this, so
        # an old saved `false` does nothing. The key stays so old config.json
        # files load, so a stale browser tab's save is still accepted, and
        # because mc/desk_capture.py waits for it to be a boolean on the page.
        'desk_v1': True,
        # Desk v1 R1-W (MC-1021, docs/desk_v1/R1W_WIRING_PLAN.md S0/S10). Picks
        # the v1 store's source: ON = `GET /api/desk/workspace` (the live
        # Desk store, never demo data), OFF = demo mode, which no longer has
        # data to show: the fixtures are not served to the page (S10), so the
        # shell paints an explicit "nothing to show" state. Default ON since
        # S10 (every surface is wired). Needs `desk_v1` on as well; this flag
        # alone shows nothing.
        'desk_v1_live': True,
        'desk_research_enabled': True,
        'desk_dispatch_enabled': True,
        # The Desk agent may change posts (text, title, time, new post, account,
        # media) while answering a message the person typed, each with an Undo.
        # Never approve, submit, publish or spend. Off: it only talks.
        'desk_agent_actions_enabled': True,
        # Desk v1 renders schedule/publish times in this IANA zone (e.g.
        # 'America/New_York'). '' = fall back to the host's local timezone —
        # the same behaviour every other time surface in the app has today.
        # Closes gap map #17 (no user-configurable timezone existed before).
        'user_timezone': '',
    }
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, encoding='utf-8') as f:
                saved = json.load(f)
            # Merge: saved values override defaults
            for k, v in saved.items():
                defaults[k] = v
        except Exception as e:
            # Don't silently run on defaults — a malformed config.json (e.g. a
            # half-written file after a crash) would otherwise revert every
            # operator-set flag with zero indication. `_log` isn't imported yet
            # at module-load time, so write straight to stderr.
            print(f"[config] failed to read {CONFIG_PATH}; running on defaults: {e}",
                  file=sys.stderr, flush=True)
            return defaults
    from mc.desk_v1_default import migrate_desk_v1_default
    return migrate_desk_v1_default(defaults, CONFIG_PATH)

CONFIG = _load_config()
PORT = int(os.environ.get('MC_PORT', CONFIG.get('port', 5199)))

# ── mc package shims (MODERNIZATION_PLAN.md Phase 0) ─────────────────────────
# Shared state + pure helpers moved verbatim to mc/state.py and mc/core.py.
# These explicit import-as shims keep every existing bare-name reference in
# this file working unchanged; each name's references migrate to
# `state.<name>` as its blueprint extracts (Phase 1). globals().update() is
# forbidden by the plan — explicit names only.
from mc import state as _mc_state

_mc_state.CONFIG = CONFIG  # live alias: mc.core._log reads log_level through this

from mc.core import (  # noqa: E402
    _LOG_LEVELS,
    _atomic_write_text,
    _harden_secret_perms,
    _is_loopback_request,
    _log,
    file_type,
    now_iso,
    sweep_orphan_tmpfiles,
    time_ago,
)
from mc.state import (  # noqa: E402
    PRESENCE_FRESH_SEC,
    _ENFORCER_STATE,
    _UPDATE_CHECK_BOOT_DELAY_S,
    _UPDATE_CHECK_CACHE,
    _UPDATE_CHECK_INTERVAL_S,
    _UPDATE_CHECK_LOCK,
    _backlog_sync_lock,
    _checkpoint_guard,
    _checkpoint_inflight,
    _checkpoint_sema,
    _checkpoint_sema_guard,
    _claude_auth_lock,
    _claude_auth_state,
    _condense_lock,
    _condense_status,
    _condense_triggered_at,
    _condensing_projects,
    _enforcer_lock,
    _get_mem_write_lock,
    _guardian_stop,
    _hivemind_lock,
    _hivemind_orch_lock,
    _hivemind_orchestrating,
    _hivemind_orchestrator_stop,
    _hivemind_sessions,
    _hivemind_sse_lock,
    _hivemind_sse_queues,
    _managers,
    _managers_lock,
    _mem_write_locks,
    _mem_write_locks_guard,
    _presence_lock,
    _presence_state,
    _provider_env_lock,
    _push_state_lock,
    _scheduler_stop,
    _scribe_lock,
    _scribing_projects,
    agent_sessions,
    process_tracker_lock,
    terminal_lock,
    terminal_sessions,
    tracked_processes,
)

def _cors_origin_allowed(origin: str) -> bool:
    """True iff `origin` is one of our own app shells or a loopback origin.

    The browser sets Origin and a web page cannot forge it, so allowlisting the
    native-webview schemes (Capacitor/Ionic) plus loopback hosts is safe
    and — critically — blocks ordinary websites from driving the API cross-site.
    """
    if not origin:
        return False
    try:
        from urllib.parse import urlparse
        u = urlparse(origin)
    except Exception:
        return False
    host = (u.hostname or '').lower()
    scheme = (u.scheme or '').lower()
    # Native mobile app shells: capacitor://localhost, ionic://localhost
    if scheme in ('capacitor', 'ionic') and host in ('localhost', ''):
        return True
    # Loopback + the https://localhost webview variant
    return host in ('localhost', '127.0.0.1', '::1')


@app.after_request
def add_cors_headers(response):
    # Cross-origin access is allowed ONLY for our own app shells (Tauri /
    # Capacitor / Ionic) and loopback origins. We deliberately do NOT reflect
    # arbitrary Origins: the API binds 0.0.0.0 and the host itself is
    # loopback-exempt from the auth gate, so reflecting any Origin would let any
    # website the user visits drive the API cross-site (CSRF → e.g.
    # /api/terminal/launch RCE). Dashboard access over the CF tunnel is
    # same-origin and needs no CORS header at all.
    origin = request.headers.get('Origin', '')
    if _cors_origin_allowed(origin):
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, PATCH, DELETE, OPTIONS'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    response.headers['Vary'] = 'Origin'
    if request.method == 'OPTIONS':
        response.status_code = 204
    return response


@app.after_request
def add_static_cache_headers(response):
    # Windows registry associations can label .js as text/plain. ES modules
    # then fail strict browser MIME checks and the entire dashboard stalls.
    # Own the types of successful built-in assets; never relabel error pages.
    if request.endpoint == 'static' and response.status_code in (200, 206, 304):
        suffix = Path((request.view_args or {}).get('filename', '')).suffix.lower()
        content_type = {'.js': 'text/javascript; charset=utf-8',
                        '.mjs': 'text/javascript; charset=utf-8',
                        '.css': 'text/css; charset=utf-8',
                        '.wasm': 'application/wasm'}.get(suffix)
        if content_type:
            response.headers['Content-Type'] = content_type
    # Static-file responses go out with TWO Date headers. Only one of them is
    # ours: `send_file` sets a Date on the Response, and the WSGI server adds
    # its own below the WSGI layer, where no after_request hook can reach. So
    # de-duplicating here does nothing — the fix is to not contribute the app's
    # copy at all and let the server's stand alone. (API responses never had the
    # problem: Flask sets no Date on them, so the server's is the only one.)
    if (request.path.startswith(('/static/', '/assets/'))
            and response.headers.get('Date')):
        del response.headers['Date']
    return response

DATA_DIR = _DATA_ROOT / 'data' / 'projects'
DATA_DIR.mkdir(parents=True, exist_ok=True)

UPLOADS_DIR = _DATA_ROOT / 'data' / 'uploads'
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

SHARED_RULES_PATH = Path(CONFIG.get('shared_rules_path', ''))
PROJECTS_BASE = Path(CONFIG.get('projects_base', str(Path.home())))
SETTINGS_PATH = _DATA_ROOT / 'data' / 'settings.json'
SCHEDULES_PATH = _DATA_ROOT / 'data' / 'schedules.json'
# Consent-first automation suggestions (MC-915). A SIBLING of DATA_DIR, never a
# member of it — load_projects() parses every *.json under data/projects/ as a
# project record, so a file there would become a malformed "project" and 500 the
# restart endpoints (the LOAD-BEARING DATA_DIR rule in CLAUDE.md). Same shelf as
# schedules.json, for the same reason.
AUTOMATION_SUGGESTIONS_PATH = _DATA_ROOT / 'data' / 'automation_suggestions.json'

# The Desk (docs/THE_DESK_SPEC.md) — cross-project marketing state, so it lives
# outside DATA_DIR entirely for the reason above. Two files on purpose: the
# curated state is a JSON object, while the signal feed is an append-only LOG
# and belongs in a jsonl with no cap and nothing silently dropped (the backlog
# note API's 2000-byte/50-entry silent truncation is the lesson being applied).
DESK_STORE_PATH = _DATA_ROOT / 'data' / 'desk.json'
DESK_SIGNALS_PATH = _DATA_ROOT / 'data' / 'desk_signals.jsonl'
# mc.desk_publish's receipts (simplification plan §5 step 2) -- same shelf,
# same reason. Nothing calls desk_publish.publish() yet (see that module's
# docstring); this only gives it somewhere durable to write once something
# does.
DESK_RECEIPTS_PATH = _DATA_ROOT / 'data' / 'desk_receipts.json'
# mc.desk_engines' render jobs (MC-1019) -- same shelf, same reason.
DESK_ENGINE_JOBS_PATH = _DATA_ROOT / 'data' / 'desk_engine_jobs.json'

# Workflow builder (docs/WORKFLOW_BUILDER_SPEC.md, MC-871) — same reasoning as
# the Desk above: definitions are a small JSON object, siblings of DATA_DIR
# (never members — see the LOAD-BEARING DATA_DIR rule in CLAUDE.md), while run
# state is one file per run so each run's writes are independent and GC is a
# plain file delete.
WORKFLOWS_PATH = _DATA_ROOT / 'data' / 'workflows.json'
WORKFLOW_RUNS_DIR = _DATA_ROOT / 'data' / 'workflow_runs'

MEMORY_DIR = _DATA_ROOT / 'data' / 'memory'  # fallback for projects without project_path
MEMORY_DIR.mkdir(parents=True, exist_ok=True)

CLAUDE_HOME = Path.home() / '.claude' / 'projects'
_SESSION_SIZE_LIMIT = 5 * 1024 * 1024  # 5 MB — resume becomes too slow above this

# ── Global incognito pseudo-project ── moved to mc/blueprints/agent_routes.py
# (1.12); INCOGNITO_PROJECT_ID + _ensure_incognito_project resolve through the
# inbound shims at the agent stanza below (startup + backfill/reconcile readers).


# ── Memory / Scribe / Condense engine ── extracted VERBATIM to mc/memory.py
# (mop-up, no behavior change). server.py keeps inbound shims (memory.X) for
# the names its startup backfills / runtime hooks / blueprint wire() sites and
# the tests still reference; the agent_routes/project_routes/guide_routes wire()
# stanzas now source the memory values from memory.*. The load-bearing
# leaf-lock+atomic MEMORY.md write discipline lives wholly in mc/memory.py now.


# ── DEFAULT_DOMAINS + settings.json store (_load_settings / _save_settings) ──
# extracted to mc/blueprints/settings_routes.py (1.14) with the 10
# settings/config/browse routes. SETTINGS_PATH (above) stays home, wired in.


# _load_schedules / _save_schedules (schedules.json store) -- moved to
# mc/blueprints/scheduler_routes.py (1.13).


# ── MCP catalog + per-project trim resolution ── moved to
# mc/blueprints/agent_routes.py (1.12); the mcp_routes wire() below re-homes
# its mcp_server_catalog_fn slot onto _bp_agent.


# ── ProjectAgentManager + get_manager + per-project guardian loop ── moved to
# mc/blueprints/agent_routes.py (1.12).

# ── Memory condensation state ────────────────────────────────────────────────
# _condensing_projects / _condense_lock / _condense_triggered_at /
# _condense_status moved to mc/state.py (Phase 0).


# ── Terminal session tracking + process tracker ──────────────────────────────
# terminal_sessions / terminal_lock / tracked_processes /
# process_tracker_lock moved to mc/state.py (Phase 0).


# _register_process / _unregister_process ── moved to
# mc/blueprints/agent_routes.py (1.12).


# ── MC-spawned child PID ledger + startup orphan reaper ── extracted VERBATIM
# to mc/process_ledger.py (mop-up, the mc/memory.py non-blueprint pattern).
# _PID_LEDGER_PATH (data/ const) stays home + wired in (1.7 placeholder); the
# reaper's _pid_is_alive/_kill_pid (agent_routes 1.12) wire in too. wire() +
# import live at the dispatch stanza below; __main__ calls
# process_ledger._reap_prior_instance_strays().
_PID_LEDGER_PATH = _DATA_ROOT / 'data' / 'mc_child_pids.json'


# ── Project-record store + project/backlog/github/code-sync/attachment/
# rules/memory-editor/order endpoints ── extracted to
# mc/blueprints/project_routes.py (1.11): the CRUD core (load_project /
# save_project / load_projects with the LOAD-BEARING EXCLUDED_SIDECAR_SUFFIXES
# exclusion / update_project / delete_project), _project_live_agent,
# _log_agent_activity (project-record activity_log writer), backlog CRUD +
# _append_note_to_backlog_item, github + code-sync glue (the blueprint imports
# github_sync/project_sync directly; their register() wiring stays below,
# unchanged), attachments + serve-image + the upload-quota helpers, import,
# rules, the memory editor-CRUD trio (the locked managed-region writers
# _commit_managed_entry/_condense_apply live in mc/memory.py — mop-up), and
# projects/order + grid-layout. wire() late-binds the path constants (DATA_DIR
# & co. stay here — other families still read them) and the cross-family fns
# (_get_memory_path → memory.* via the mop-up shim; _resolve_claude,
# get_manager, _unregister_process, Popen consts → dispatch, 1.12). This stanza
# sits ABOVE the other blueprints' wire() sites so they can re-home their
# projects-family slots to _bp_projects.*.
from mc.blueprints import project_routes as _bp_projects  # noqa: E402

# Agent dispatch family module (1.12) — IMPORTED here (its defs feed the
# dispatch-family slots of this and the following wire() stanzas: 1.10/1.11
# passed server.py fns that now live in the blueprint), but its own wire() +
# register_blueprint sit further down at the dispatch tombstone, AFTER the
# memory/scribe/condense stayers it late-binds are defined. Import order:
# agent_routes itself cross-imports project_routes/push_mobile/system_routes
# defs at import time (request/stream-time calls only — safe before wire()).
from mc.blueprints import agent_routes as _bp_agent  # noqa: E402

# ── MC-spawned child PID ledger (mop-up: mc/process_ledger.py) ───────────────
# Imported here (its _proc_identity/_persist_pid_ledger feed the _bp_agent.wire()
# slots below); process_ledger.wire() runs after that stanza, once _bp_agent's
# _pid_is_alive/_kill_pid exist. Leaf module (mc.state/mc.core only — no cycle).
from mc import atomic_json as _atomic_json  # noqa: E402
from mc import process_ledger  # noqa: E402

# ── Memory / Scribe / Condense engine (mop-up: mc/memory.py) ─────────────────
# The engine was extracted VERBATIM to mc/memory.py (no behavior change). Its
# wire() runs HERE — after _bp_projects + _bp_agent are imported (so it can pass
# their dispatch-family fns) and BEFORE the blueprint wire() stanzas below that
# source memory.* values (projects' get_memory_path_fn, guide's memory_search_fn,
# agent's write_session_memory_fn/scribe_call_fn/dispatch_condense_fn/...).
# Path/config roots stay home in server.py; the 6 dispatch-family fns live in
# agent_routes/project_routes. CONFIG is read live via state.CONFIG (not wired).
from mc import memory  # noqa: E402
from mc import memory_fts  # noqa: E402 — leaf module, no wire() (see its docstring)

memory.wire(
    data_dir=DATA_DIR,
    memory_dir=MEMORY_DIR,
    claude_home=CLAUDE_HOME,
    session_size_limit=_SESSION_SIZE_LIMIT,
    popen_flags=_POPEN_FLAGS,
    startupinfo=_STARTUPINFO,
    load_project_fn=_bp_projects.load_project,
    get_manager_fn=_bp_agent.get_manager,
    resolve_claude_fn=_bp_agent._resolve_claude,
    register_process_fn=_bp_agent._register_process,
    read_agent_stream_fn=_bp_agent._read_agent_stream,
    hide_windows_delayed_fn=_bp_agent._hide_windows_delayed,
    # Session-end topics-digest refresh. A lambda, not a direct reference:
    # topics_routes is imported ~800 lines below this call, and resolving the
    # module lazily keeps this independent of that ordering. mc.memory cannot
    # import the blueprint itself (no-blueprint-imports invariant).
    topics_refresh_hook=lambda pid: _bp_topics.maybe_refresh_async(pid),
)
# Inbound shims — startup backfills / runtime hooks / the blueprint wire() sites
# below and the tests read these off server.<name>; all call through to the
# engine in mc/memory.py (the mop-up sibling of the 1.11/1.12 shim blocks).
_encode_project_path = memory._encode_project_path
_session_transcript_path = memory._session_transcript_path
_session_too_large = memory._session_too_large
_long_session_advisory = memory._long_session_advisory
_resume_is_fragile = memory._resume_is_fragile
_extract_user_text = memory._extract_user_text
_recent_claude_transcripts = memory._recent_claude_transcripts
_find_transcript_file = memory._find_transcript_file
_parse_transcript_messages = memory._parse_transcript_messages
_native_memory_path = memory._native_memory_path
_get_memory_path = memory._get_memory_path
_get_archive_path = memory._get_archive_path
_get_session_log_path = memory._get_session_log_path
_session_log_read = memory._session_log_read
_mem_split_full = memory._mem_split_full
_mem_split = memory._mem_split
_mem_compose = memory._mem_compose
_mem_migrate = memory._mem_migrate
_wm_line = memory._wm_line
_wm_parse = memory._wm_parse
_wm_find = memory._wm_find
_wm_upsert = memory._wm_upsert
_wm_remove = memory._wm_remove
_wm_merge = memory._wm_merge
_memory_search = memory._memory_search
_condense_combined_bytes = memory._condense_combined_bytes
_set_condense_status = memory._set_condense_status
_get_condense_status = memory._get_condense_status
_has_running_agent = memory._has_running_agent
_should_condense = memory._should_condense
_append_to_archive = memory._append_to_archive
_commit_managed_entry = memory._commit_managed_entry
_write_session_memory = memory._write_session_memory
_sha8 = memory._sha8
_get_checkpoint_sema = memory._get_checkpoint_sema
_checkpoint_prev_offset = memory._checkpoint_prev_offset
_maybe_checkpoint = memory._maybe_checkpoint
_checkpoint_worker = memory._checkpoint_worker
_scribe_stat = memory._scribe_stat
_scribe_render_lines = memory._scribe_render_lines
_scribe_render_transcript = memory._scribe_render_transcript
_scribe_render_delta = memory._scribe_render_delta
_scribe_call = memory._scribe_call
_extract_transcript_telemetry = memory._extract_transcript_telemetry
_scribe_extract = memory._scribe_extract
_scribe_summarize_text = memory._scribe_summarize_text
_condense_integrity_check = memory._condense_integrity_check
_condense_parse_json = memory._condense_parse_json
_validate_condense_payload = memory._validate_condense_payload
_condense_plan = memory._condense_plan
_condense_apply = memory._condense_apply
_run_structured_condense = memory._run_structured_condense
_dispatch_condense = memory._dispatch_condense

from mc.runtime_lifecycle_service import RuntimeLifecycleService
# Keep the bridge disabled until dispatch supplies real launch authorization
# and a native source format for each supported provider.
_runtime_lifecycle_service = RuntimeLifecycleService(
    db_path=(DATA_DIR.parent / 'conversation_lifecycle.sqlite3').resolve(),
    enabled=False,
    owner_id=f'server:{os.getpid()}',
    authorize=lambda facts: None,
    source_format=lambda facts: '',
)

_bp_projects.wire(
    data_dir=DATA_DIR,
    data_root=_DATA_ROOT,
    uploads_dir=UPLOADS_DIR,
    projects_base=PROJECTS_BASE,
    shared_rules_path=SHARED_RULES_PATH,
    get_memory_path_fn=memory._get_memory_path,
    resolve_claude_fn=_bp_agent._resolve_claude,
    get_manager_fn=_bp_agent.get_manager,
    unregister_process_fn=_bp_agent._unregister_process,
    popen_flags=_POPEN_FLAGS,
    startupinfo=_STARTUPINFO,
    app_dir=_APP_DIR,
    runtime_lifecycle_service=_runtime_lifecycle_service,
)
app.register_blueprint(_bp_projects.bp)
from mc.blueprints import project_open_timing_routes as _bp_project_open_timing  # noqa: E402
app.register_blueprint(_bp_project_open_timing.create_blueprint(DATA_DIR.parent))
from mc.blueprints import rollover_limit_routes as _bp_rollover_limits  # noqa: E402
app.register_blueprint(_bp_rollover_limits.bp)
# Import existing Claude Code projects (dry-run scan of ~/.claude/projects). Own module.
from mc.blueprints import claude_import_routes as _bp_claude_import  # noqa: E402
app.register_blueprint(_bp_claude_import.bp)
# Inbound shims — dispatch/scheduler/scribe/condense and the github/project
# sync register() calls below keep their bare names; tests read
# server.EXCLUDED_SIDECAR_SUFFIXES and server._upload_limit & co.
load_project = _bp_projects.load_project
save_project = _bp_projects.save_project
load_projects = _bp_projects.load_projects
EXCLUDED_SIDECAR_SUFFIXES = _bp_projects.EXCLUDED_SIDECAR_SUFFIXES
_log_agent_activity = _bp_projects._log_agent_activity
_upload_limit = _bp_projects._upload_limit
_incoming_file_size = _bp_projects._incoming_file_size
_project_attachment_usage = _bp_projects._project_attachment_usage


# time_ago / now_iso / file_type moved to mc/core.py (Phase 0).


# ── Asset serving (mascot icon, etc.) ────────────────────────────────────────

@app.route('/assets/<path:filename>')
def serve_asset(filename):
    """Serve files from the assets/ dir (Claydo mascot, etc.).

    Uses _APP_DIR so it resolves both in dev (repo root) and in a frozen
    PyInstaller bundle (sys._MEIPASS), where assets/ is bundled via the
    build spec's datas. Path(__file__).parent would point into the PYZ
    archive in the frozen app and 404 → broken images in the UI."""
    assets_dir = _APP_DIR / 'assets'
    resp = send_from_directory(str(assets_dir), filename)
    # Brand assets carry no `?v=` cache-bust, so they can't be `immutable` the
    # way /static/ is — a changed mascot would be unreachable forever. An hour
    # is the compromise: it stops the same image being re-fetched within and
    # across page loads (claydo-idle.webp is referenced from three places and
    # was measured being pulled twice per boot, 126 KB of pure duplicate), while
    # any asset change still propagates on its own within the hour.
    resp.headers['Cache-Control'] = 'public, max-age=3600'
    return resp


# ── Marketing-site preview (dev convenience) ─────────────────────────────────
# Extracted to marketing_preview.py (P1-1 Tier 1a). Routes /marketing/ and
# /marketing/<path> are unchanged — see that module's docstring. `app`
# exists here (created above), so the blueprint registers at import time.
_marketing_preview.register(app)


# ── "Ask Claydo" guide assistant + walkthrough + scribe/memory reads ──
# extracted to mc/blueprints/guide_routes.py (1.9): the 2 /api/guide/* routes
# with the Claydo subprocess glue, /api/walkthrough/sample-project (+ the
# README/AGENT_RULES seed helpers), /api/project/<id>/scribe-stats (telemetry
# read — the Scribe machinery lives in mc/memory.py now, mop-up), and
# /api/project/<id>/memory/search (read-only retrieval). wire() late-binds
# load_project/save_project (projects family, 1.11), _memory_search (sourced
# from memory.* — the read floor in agent_routes' _build_agent_context shares
# it via the same engine) + _resolve_claude + the Popen consts, DATA_DIR, and
# the server-dir anchor (Path(__file__).parent
# evaluated HERE — the 1.7/1.8 wired-placeholder pattern: data/claydo,
# docs/USER_GUIDE.md and CHANGELOG.md resolve from the repo root, not
# mc/blueprints/).
from mc.blueprints import guide_routes as _bp_guide  # noqa: E402

_bp_guide.wire(
    load_project_fn=_bp_projects.load_project,
    save_project_fn=_bp_projects.save_project,
    data_dir=DATA_DIR,
    memory_search_fn=memory._memory_search,
    resolve_claude_fn=_bp_agent._resolve_claude,
    popen_flags=_POPEN_FLAGS,
    startupinfo=_STARTUPINFO,
    server_dir=Path(__file__).parent,
)
app.register_blueprint(_bp_guide.bp)


# ── Agent characters (Prompt Builder Phase 1) ── /api/characters CRUD over
# standard Claude Code subagent files (.claude/agents/, global + project
# scope). Logic in mc/characters.py; design docs/PROMPT_BUILDER_DESIGN.md.
from mc.blueprints import character_routes as _bp_characters  # noqa: E402

_bp_characters.wire(load_project_fn=_bp_projects.load_project, app_dir=_APP_DIR,
                    load_projects_fn=_bp_projects.load_projects)
app.register_blueprint(_bp_characters.bp)


# ── Media gallery ── diagrams + images the agent produced, indexed as they
# stream (a live scan is impossible: 155 MB of transcripts per project). The
# index lives in data/media/, NOT data/projects/ — see the DATA_DIR pollution
# rule in mc/media.py.
from mc import media as _media  # noqa: E402
from mc.blueprints import media_routes as _bp_media  # noqa: E402
from mc.blueprints import media_import_routes as _bp_media_import  # noqa: E402

_media.wire(_DATA_ROOT)
app.register_blueprint(_bp_media.bp)
app.register_blueprint(_bp_media_import.bp)


# ── Project endpoints ── moved to mc/blueprints/project_routes.py (1.11).


# ── Scribe telemetry (SPEC §8) ── /scribe-stats moved to mc/blueprints/guide_routes.py (1.9).


# ── Phase 4 Distiller endpoints ── extracted to
# mc/blueprints/distiller_routes.py (1.5). Projects-family accessor re-homed
# onto _bp_projects (1.11).
from mc.blueprints import distiller_routes as _bp_distiller  # noqa: E402

_bp_distiller.wire(load_project_fn=_bp_projects.load_project, data_dir=DATA_DIR)
app.register_blueprint(_bp_distiller.bp)

# ── G1 note-write gate (MEMORY_DESIGN_V2_SPEC.md §10) ── POST/PATCH
# /api/project/<id>/memory/note. Logic + counter in mc/memory_note_gate.py;
# nothing is wired through it yet. Counter lives at data/memory_gate_log/, a
# sibling of DATA_DIR (the DATA_DIR-pollution rule).
from mc.blueprints import memory_note_routes as _bp_memory_note  # noqa: E402

_bp_memory_note.wire(load_project_fn=_bp_projects.load_project)
app.register_blueprint(_bp_memory_note.bp)


# ── Beacon: cross-project situational digest ── framework-agnostic beacon/
# package + this thin blueprint. Heartbeats persist at data/beacon/<id>.json —
# beside data/projects/ but OUTSIDE DATA_DIR itself (the DATA_DIR-pollution
# rule). NOTE: _DATA_ROOT is the app/repo root (parent of data/); the actual
# data dir is DATA_DIR.parent (= _DATA_ROOT/'data'). Passing _DATA_ROOT here
# would write into the beacon/ *package* dir — wire the data dir, not the root.
# Live state is overlaid at read time from agent_sessions via _project_live_agent.
# Brief: data/uploads/agent_0fd9f3689b.md.
from mc.blueprints import beacon_routes as _bp_beacon  # noqa: E402

_bp_beacon.wire(
    data_root=DATA_DIR.parent,
    load_projects_fn=_bp_projects.load_projects,
    load_project_fn=_bp_projects.load_project,
    live_agent_fn=_bp_projects._project_live_agent,
    get_memory_path_fn=memory._get_memory_path,
)
app.register_blueprint(_bp_beacon.bp)

from mc.blueprints import feedback_routes as _bp_feedback  # noqa: E402

app.register_blueprint(_bp_feedback.bp)
from mc.blueprints import quick_replies_routes as _bp_quick_replies  # noqa: E402
app.register_blueprint(_bp_quick_replies.bp)


# /api/router/stats ── moved to mc/blueprints/agent_routes.py (1.12).


# /api/project/<id>/memory/search ── moved to mc/blueprints/guide_routes.py (1.9).


# ── Backlog endpoints ── moved to mc/blueprints/project_routes.py (1.11).


# ── Walkthrough onboarding project ── moved to mc/blueprints/guide_routes.py (1.9).


# ── GitHub sync + code-sync + attachment + import endpoints ── moved to
# mc/blueprints/project_routes.py (1.11). github_sync/project_sync register()
# wiring stays below, unchanged.


# ── Agent image upload ── moved to mc/blueprints/agent_routes.py (1.12);
# the quota helpers stay in project_routes (cross-imported there).


# ── Claude auth tracking + provider discovery/env/auth routes + clayrune
# context feeders ── moved to mc/blueprints/agent_routes.py (1.12).


# ── Agent context builder, TodoWrite→backlog sync, BOTH stream readers ──
# moved to mc/blueprints/agent_routes.py (1.12). The readers now heartbeat as
# 'stream-reader:a'/'stream-reader:b' in /api/system/loops (Phase 2).

# _log_agent_activity ── moved to mc/blueprints/project_routes.py (1.11); the
# dispatch/github call sites below resolve the inbound shim at call time.


def _log_github_sync_activity(project_id, msg):
    """Log a GitHub-sync event WITHOUT bumping `last_updated`.

    GitHub auto-sync runs every 5 min (incl. error cycles like an unreachable
    repo). Routing those through `_log_agent_activity` bumped `last_updated`
    each cycle, floating the project to the top of the mobile recency sort with
    no real conversation. Sync events still appear in the activity log; they no
    longer affect time-placement. (Ron, 2026-06-05)
    """
    _log_agent_activity(project_id, msg, bump_updated=False)


# ── GitHub sync module ───────────────────────────────────────────────────────
import mc.github_sync as _gh_sync
_gh_sync.register(_POPEN_FLAGS, _STARTUPINFO,
                   _log_github_sync_activity, load_project, save_project, now_iso)


# ── Project (code) sync module — spike: read-only fetch + status ────────────
import mc.project_sync as _proj_sync
_proj_sync.register(_POPEN_FLAGS, _STARTUPINFO,
                    _log_agent_activity, load_project, save_project, now_iso,
                    _DATA_ROOT)

# ── Per-agent worktree isolation (b264200a) ─────────────────────────────────
# Builds on project_sync's git plumbing, so it registers right after it.
import mc.agent_worktree as _agent_worktree
from mc import mcp_launch_sweep as _mcp_launch_sweep
_agent_worktree.register(_log_agent_activity, load_project, _log)


def _worktree_gc_snapshot_on_startup():
    """Reap agent worktrees orphaned by a hard kill / crash. Merges each
    orphan's work back first and PRESERVES anything still holding unmerged or
    uncommitted changes — a cleanup must never destroy an agent's output.

    Split in two so the (git-subprocess-heavy) reaping never delays 'ready to
    serve': measured 2026-09-25 at 23.19s of a 26.32s boot, almost entirely
    re-inspecting 267 already-known-preserved orphans. This half is the only
    part that runs synchronously — a plain directory listing per project — and
    it runs BEFORE this process can possibly start serving requests, so the
    snapshot it takes is guaranteed to predate any session dispatch. The
    actual gc (`_worktree_gc_background_run`) runs in a background thread
    started from here, restricted to exactly this snapshot's ids via
    `only_session_ids`, with a live re-check on every id right before it's
    touched — so a session dispatched after boot, while gc is still working
    through the snapshot, can never have its worktree merged or removed.

    Runs whether or not `worktree_isolation_enabled` is on: the switch only
    decides if NEW copies are made, and copies left from when it was on would
    otherwise be stranded (MC-1289). With no copies it is one directory check
    per project."""
    snapshot = []
    try:
        for p in load_projects():
            try:
                if not p.get('project_path'):
                    continue
                ids = _agent_worktree.list_worktrees(p)
                if ids:
                    snapshot.append((p, ids))
            except Exception as e:
                _log(f"[worktree] startup gc snapshot failed for {p.get('id','')}: {e}")
    except Exception as e:
        _log(f"[worktree] startup gc snapshot failed: {e}")
        return
    if not snapshot:
        return
    threading.Thread(target=_worktree_gc_background_run, args=(snapshot,),
                      name='worktree-gc-background', daemon=True).start()


def _worktree_gc_background_run(snapshot):
    """Background half of startup worktree gc — see
    `_worktree_gc_snapshot_on_startup` for the safety contract. `snapshot` is
    a list of (project, [session_ids]) pairs captured before serving began."""
    t0 = _time.time()
    totals = {'removed': 0, 'merged': 0, 'preserved': 0}
    for p, ids in snapshot:
        try:
            def _is_live(sid, _pid=p.get('id')):
                s = agent_sessions.get(sid)
                return bool(s) and s.get('project_id') == _pid
            out = _agent_worktree.gc_stale(
                p, live_session_ids=(), only_session_ids=ids,
                is_live=_is_live, use_cache=True)
            totals['removed'] += out.get('removed', 0)
            totals['merged'] += out.get('merged', 0)
            totals['preserved'] += len(out.get('preserved', []))
        except Exception as e:
            _log(f"[worktree] background gc failed for {p.get('id','')}: {e}")
    dt = _time.time() - t0
    _log(f"[worktree] background gc done in {dt:.2f}s: removed={totals['removed']} "
         f"merged={totals['merged']} preserved={totals['preserved']}")


import copy
from mc import agent_log_maintenance as _log_maintenance
from mc import delegation_restart_notice as _restart_notice
from mc import job_restart_notice as _job_restart_notice
from mc import off_record as _off_record  # the reconciler never scribes an off-the-record row
from mc import agent_log_file as _agent_log_file

# _load_agent_log / _save_agent_log ── moved to mc/blueprints/agent_routes.py
# (1.12); the startup/scheduler stayers below resolve the inbound shims.


def _migrate_agent_log_provider_field():
    """One-time idempotent migration: stamp provider='claude' on legacy agent_log entries.

    Entries written before the multi-provider branch existed have no 'provider' key.
    /api/usage and run-history endpoints default-read them as 'claude', but explicit
    presence makes queries unambiguous.  Safe to re-run (skips rows that already have
    the field).  Called once at startup inside _startup_memory_maintenance().
    """
    stamped = 0
    for f in DATA_DIR.glob('*_agent_log.json'):
        try:
            pid = f.name[:-len('_agent_log.json')]
            log = _log_maintenance.snapshot(pid)
            before = copy.deepcopy(log)
            dirty = False
            for entry in log:
                if 'provider' not in entry:
                    entry['provider'] = 'claude'
                    dirty = True
            if dirty:
                stamped += _log_maintenance.commit(pid, before, log)
        except Exception as e:
            _log(f'[provider-migrate] log update failed: {e}')
            continue
    if stamped:
        _log(f"[provider-migrate] stamped provider='claude' on {stamped} legacy agent_log row(s)")


def _backfill_agent_log_from_transcripts(project_id, project):
    """Synthesize agent_log entries for Claude transcripts that have no matching log row.

    Scenario this fixes: a session is dispatched via MC, runs for hours, but the server
    is restarted before the stream reader's `finally` block can call _log_agent_completion().
    The Claude transcript on disk survives but MC has no record of it — so the Agent Log
    tab is empty for that session and `_revive_from_agent_log` can't find it either.

    Walks the project's transcript directory, compares each .jsonl filename to the set of
    claude_session_ids already in <pid>_agent_log.json, and inserts a synthesized entry for
    any missing transcript newer than `agent_log_backfill_max_age_days`. Synthesized entries
    are tagged with `synthesized: True` and `status: 'interrupted'`.

    Roll back: set CONFIG['agent_log_backfill_enabled'] = False, restart MC.
    """
    if not CONFIG.get('agent_log_backfill_enabled', True):
        return 0
    pp = (project or {}).get('project_path', '')
    if not pp or not Path(pp).is_dir():
        return 0

    # MC-946. This function's whole premise is "the log doesn't know about
    # this transcript" — which is only meaningful if we could READ the log.
    # _load_agent_log returns [] for a corrupt file exactly as it does for a
    # missing one, so a truncated log made every transcript look unknown,
    # and the _save_agent_log below then replaced real history — personas,
    # costs, statuses and all — with synthesized rows. One bad shutdown was
    # enough. Never mass-overwrite a file we failed to read.
    if not _agent_log_is_readable(project_id):
        _log(f"[backfill] {project_id}: agent log exists but does not parse — "
             f"REFUSING to backfill (would overwrite unread history)", level='error')
        return 0

    max_n = int(CONFIG.get('agent_log_backfill_max_per_project', 200))
    max_age_days = int(CONFIG.get('agent_log_backfill_max_age_days', 60))
    cutoff_ts = _time.time() - max_age_days * 86400

    # exclude_transforms: Scribe/condense/Distiller one-shots run with
    # cwd=project_path, so each writes a transcript here. Measured 2026-10-01:
    # 466 of drop_shipping_company's 500 log rows were exactly those, imported
    # as synthesized "chats" and pushing every real conversation past the
    # `agent_log_max_entries` cap (oldest survivor 2026-09-25). They were also
    # the newest files, so they filled `max_n` before any real chat was seen.
    transcripts = _recent_claude_transcripts(pp, limit=max_n, exclude_transforms=True)
    if not transcripts:
        return 0

    log = _log_maintenance.snapshot(project_id)
    before = copy.deepcopy(log)
    # Both keys (MC-1179 S1): an earlier transcript of a rolled-over conversation
    # is listed only in `claude_session_ids`; it is not a missing chat.
    known_csids = _agent_log_file.known_transcript_ids(log)

    added = 0
    for t in transcripts:
        csid = t.get('session_id')  # this is the .jsonl filename / claude_session_id
        if not csid or csid in known_csids:
            continue
        if t.get('mtime', 0) < cutoff_ts:
            continue
        try:
            ts_iso = datetime.fromtimestamp(t['mtime'], tz=timezone.utc).isoformat().replace('+00:00', 'Z')
        except Exception:
            ts_iso = now_iso()
        first_user = t.get('first_user', '') or ''
        last_user = t.get('last_user', '') or ''
        # Give the row a face (MC-946 §B). `character` is normally written at
        # dispatch and lives ONLY on the log row, so a synthesized row has
        # none and _conversation_character_display falls back to the default
        # agent — which is why every chat Ron ever had with a hired agent came
        # back wearing the same face. The transcript still carries the persona
        # marker MC injected, so read it back. None stays None: an unstamped
        # row is honest, a wrongly-stamped one is not.
        row_character = None
        try:
            row_character = memory.persona_ref_for_session(pp, csid)
        except Exception as e:
            _log(f"[backfill] persona lookup failed for {csid}: {e}")
        log.insert(0, {
            'ts': ts_iso,
            'task': first_user[:300],
            'status': 'interrupted',
            'summary': last_user[:1000],
            'session_id': '',  # MC never owned this session — leave empty so revival creates a new sid
            'claude_session_id': csid,
            'started_at': ts_iso,
            'usage': {},
            'cost_usd': 0,
            'num_turns': t.get('turns', 0),
            'plan_file': '',
            'hivemind_id': '',
            'hivemind_ws_id': '',
            'hivemind_role': '',
            'synthesized': True,
        })
        if row_character:
            # Only when it resolved — an absent key means "we don't know",
            # which is what every pre-existing synthesized row already says.
            log[0]['character'] = row_character
        added += 1

    if added:
        log.sort(key=lambda e: e.get('ts', ''), reverse=True)
        added = _log_maintenance.commit(project_id, before, log)
        _log(f"[backfill] {project_id}: added {added} synthesized log entr{'y' if added == 1 else 'ies'} from transcripts")
    return added


def _backfill_all_agent_logs():
    """Run agent_log backfill across every project. Called once at server startup.

    Wrapped in a thread by the caller so it doesn't block app.run().
    """
    if not CONFIG.get('agent_log_backfill_enabled', True):
        return
    try:
        projects = load_projects()
    except Exception as e:
        _log(f"[backfill] load_projects failed: {e}")
        return
    total = 0
    for p in projects:
        pid = p.get('id')
        if not pid:
            continue
        # Skip the global incognito project — it intentionally has no agent log.
        if p.get('_is_incognito_project') or pid == INCOGNITO_PROJECT_ID:
            continue
        try:
            total += _backfill_agent_log_from_transcripts(pid, p)
        except Exception as e:
            _log(f"[backfill] {pid}: {e}")
    if total:
        _log(f"[backfill] done: {total} synthesized entr{'y' if total == 1 else 'ies'} across {len(projects)} project(s)")


_SCRIBE_TERMINAL_STATUSES = ('completed', 'error', 'stopped', 'interrupted')


def _reconcile_unscribed_sessions():
    """Fix B — close the hard-MC-kill gap (SPEC §3 Leg A §3.A).

    `_log_agent_completion` never runs when the MC process is killed mid-
    session, so those sessions get no memory entry. This pass, run once at
    startup AFTER backfill (so orphan transcripts already have agent_log
    rows), captures them.

    First encounter per project (no entry carries the 'scribed' key — i.e. the
    log predates Fix B) → BASELINE-STAMP every entry scribed=True WITHOUT
    running the scribe. We deliberately do NOT retro-scribe history; the goal
    is to stop LOSING future hard-killed sessions, not to mine the past.

    Thereafter → for terminal entries lacking `scribed` (post-baseline orphans
    = the hard-kill victims), run the shared memory write, capped per project
    per boot to bound Haiku cost. Over-cap remainder retried next boot.
    """
    if not CONFIG.get('scribe_enabled', True):
        return
    if not CONFIG.get('scribe_reconcile_enabled', True):
        return
    cap = int(CONFIG.get('scribe_reconcile_cap', 5) or 5)
    try:
        projects = load_projects()
    except Exception as e:
        _log(f"[scribe-reconcile] load_projects failed: {e}")
        return
    baselined = scribed_n = 0
    for p in projects:
        pid = p.get('id')
        if not pid:
            continue
        if p.get('_is_incognito_project') or pid == INCOGNITO_PROJECT_ID:
            continue
        try:
            log = _log_maintenance.snapshot(pid)
            before = copy.deepcopy(log)
            if not log:
                continue
            first_encounter = not any('scribed' in e for e in log)
            if first_encounter:
                for e in log:
                    e['scribed'] = True
                _log_maintenance.commit(pid, before, log)
                baselined += 1
                continue
            # Don't race a live session for this project.
            if _has_running_agent(pid):
                continue
            # SPEC §3.A.MID Fix-B coordination: snapshot leftover Step-6 wm
            # markers once. A marker present for a session ⇒ it was killed
            # mid-flight while checkpointing → finalize from its running
            # summary (no Haiku) instead of a full re-scribe.
            try:
                # §16 step 4: markers live in SESSION_LOG.md now; still
                # merges in a legacy MEMORY.md's inline markers so an
                # unmigrated project's reconciliation keeps working
                # (§10.4 both-formats-coexist).
                _log_wm = _session_log_read(p)[1]
                _mp = _get_memory_path(p)
                _legacy_wm = (_mem_split_full(_mp.read_text(encoding='utf-8'))[2]
                             if _mp.exists() else [])
                _wm = _wm_merge(_log_wm, _legacy_wm)
            except Exception as e:
                _log(f'[scribe-reconcile] {pid} watermark read failed: {e}', flush=True)
                _wm = []
            wrote = False
            done = 0
            for e in log:
                if done >= cap:
                    break
                if e.get('scribed'):
                    continue
                if _off_record.is_off_record(e):
                    continue  # off the record: never scribed (mc/off_record.py)
                if e.get('status') not in _SCRIBE_TERMINAL_STATUSES:
                    continue
                _esid = e.get('session_id', '')
                _wmrec = _wm_find(_wm, _esid) if _esid else None
                if _wmrec and str(_wmrec.get('running_summary') or '').strip():
                    # Killed mid-flight WITH Step-6 progress: finalize from the
                    # running summary, drop the wm marker, NO model call.
                    _rs = str(_wmrec['running_summary']).replace('\n', ' ').strip()[:300]
                    _tk = (e.get('task', '') or '').strip()
                    _ts = (e.get('ts', '') or now_iso())[:10]
                    _fin = f"- [{_ts}] **{_tk[:80]}** _(reconciled)_ — {_rs}"
                    try:
                        if _commit_managed_entry(p, mem_entry=_fin,
                                                 wm_remove_sid=_esid):
                            _dispatch_condense(p)
                        e['scribed'] = True
                        wrote = True
                        scribed_n += 1
                        done += 1
                        _scribe_stat(pid, 'checkpoint_finalized')
                        continue
                    except Exception as ex:
                        _log(f"[scribe-reconcile] {pid} wm-finalize: {ex}")
                        # fall through to full re-scribe
                if not e.get('claude_session_id'):
                    continue
                sess = {
                    'project_id': pid,
                    'claude_session_id': e.get('claude_session_id', ''),
                    'task': e.get('task', ''),
                    # MC-964 Step E: without this `_stamp_origin` read every
                    # reconciled chat as unattended. Missing stays '' (unattended).
                    'trigger_type': e.get('trigger_type', ''),
                    'incognito': False,
                    'housekeeping': False,
                }
                try:
                    if _write_session_memory(p, sess, e.get('status', 'interrupted'),
                                              e.get('summary', ''),
                                              (e.get('ts', '') or now_iso())[:10]):
                        e['scribed'] = True
                        wrote = True
                        scribed_n += 1
                        done += 1
                except Exception as ex:
                    _log(f"[scribe-reconcile] {pid} entry: {ex}")
            if wrote:
                _log_maintenance.commit(pid, before, log)
        except Exception as e:
            _log(f"[scribe-reconcile] {pid}: {e}")
    if baselined or scribed_n:
        _log(f"[scribe-reconcile] baselined {baselined} project(s); "
              f"reconciled {scribed_n} previously-unscribed session(s)")


def _backfill_token_telemetry():
    """Populate model_tokens on existing agent_log entries that pre-date
    the telemetry feature. Reads each entry's JSONL transcript and writes
    input_tokens / output_tokens / model / model_tokens. Safe to re-run:
    entries that already have model_tokens are skipped. Never raises.
    """
    try:
        projects = load_projects()
    except Exception as e:
        _log(f'[telemetry-backfill] load_projects failed: {e}', flush=True)
        return 0
    updated = 0
    for p in projects:
        pid = p.get('id', '')
        pp = p.get('project_path', '')
        if not pid or not pp:
            continue
        if p.get('_is_incognito_project') or pid == INCOGNITO_PROJECT_ID:
            continue
        try:
            log = _log_maintenance.snapshot(pid)
            before = copy.deepcopy(log)
            changed = False
            for entry in log:
                if entry.get('model_tokens'):
                    continue
                csid = entry.get('claude_session_id', '')
                if not csid:
                    continue
                tf = _find_transcript_file(pp, csid)
                if not tf:
                    continue
                tel = _extract_transcript_telemetry(tf)
                if not tel:
                    continue
                entry['model'] = tel.get('model', '')
                entry['input_tokens'] = tel.get('input_tokens', 0)
                entry['output_tokens'] = tel.get('output_tokens', 0)
                entry['cache_read_tokens'] = tel.get('cache_read_tokens', 0)
                entry['model_tokens'] = tel.get('model_tokens', {})
                changed = True
            if changed:
                updated += _log_maintenance.commit(pid, before, log)
        except Exception as e:
            _log(f"[telemetry-backfill] {pid}: {e}")
    if updated:
        _log(f"[telemetry-backfill] populated {updated} entr{'y' if updated == 1 else 'ies'}")
    return updated


def _backfill_session_fts_index():
    """Refresh every project's cold session-search index (MC-918) at startup.

    Incremental by construction (mc.memory_fts.build_index fingerprints each
    transcript file by mtime+size and skips anything unchanged), so a warm
    boot costs one stat() per known file, not a re-parse of the whole
    history. Roll back: set CONFIG['session_fts_enabled'] = False.
    """
    if not CONFIG.get('session_fts_enabled', True):
        return
    try:
        projects = load_projects()
    except Exception as e:
        _log(f"[memory_fts] load_projects failed: {e}")
        return
    total_files = total_rows = 0
    for p in projects:
        pid = p.get('id')
        if not pid or p.get('_is_incognito_project') or pid == INCOGNITO_PROJECT_ID:
            continue
        try:
            stats = memory_fts.build_index(p, data_dir=DATA_DIR)
        except Exception as e:
            _log(f"[memory_fts] {pid}: {e}")
            continue
        total_files += stats.get('files_indexed', 0)
        total_rows += stats.get('rows_written', 0)
    if total_files or total_rows:
        _log(f"[memory_fts] indexed {total_files} new/changed transcript "
             f"file(s), {total_rows} row(s), across {len(projects)} project(s)")


def _startup_memory_maintenance():
    """Background startup chain: backfill agent_log from transcripts, THEN
    reconcile unscribed sessions (order matters — reconcile needs the
    synthesized orphan rows backfill creates). Off the app.run() path."""
    try:
        # First: a lost off-the-record registry is rebuilt from the rows and
        # forget records before anything below reads a transcript, and every
        # forget that was not undone is applied again. A restore can run with
        # the server down (tools/clayrune-backup.py restore, a hand-copied
        # file) and bring back what a forget removed; this start is the first
        # code to see it. Idempotent, and logged with its counts.
        _off_record_repair.after_restore('startup')
    except Exception as e:
        _log(f"[off-record] startup repair failed: {e}")
    try:
        _migrate_agent_log_provider_field()
    except Exception as e:
        _log(f"[provider-migrate] failed: {e}")
    try:
        _backfill_all_agent_logs()
    except Exception as e:
        _log(f"[backfill] failed: {e}")
    try:
        _reconcile_unscribed_sessions()
    except Exception as e:
        _log(f"[scribe-reconcile] bootstrap failed: {e}")
    try:
        _backfill_token_telemetry()
    except Exception as e:
        _log(f"[telemetry-backfill] failed: {e}")
    try:
        _backfill_session_fts_index()
    except Exception as e:
        _log(f"[memory_fts] startup index failed: {e}")
    try:
        # AFTER reconcile: reconcile's own writes remove the markers of the
        # orphans it scribes, so sweeping last keeps the pruned count honest.
        memory._gc_stale_watermarks(load_projects())
    except Exception as e:
        _log(f"[wm-gc] bootstrap failed: {e}")
    try:
        # Orphaned atomic-write temps (data/ tree) + stale sysprompt spawn
        # files in the OS temp dir — both leak only on a hard MC kill.
        sweep_orphan_tmpfiles([_DATA_ROOT / 'data'])
    except Exception as e:
        _log(f"[tmp-sweep] bootstrap failed: {e}")
    try:
        # Dispatch attribution needs psutil; an update that pulled new code but
        # not new packages leaves it missing and silently trusting Origin.
        from mc.caller_attribution import warn_if_degraded
        warn_if_degraded()
    except Exception as e:
        _log(f"[dispatch] attribution startup check failed: {e}")
    try:
        # The update that first ships pip-on-update runs the OLD in-memory
        # system_update, so installs already behind never get their packages.
        # A digest stamp makes boot the catch-up point. Background thread:
        # pip must never delay startup.
        from mc import update_requirements
        update_requirements.start_background_sync(_APP_DIR, trigger='boot')
    except Exception as e:
        _log(f"[requirements] boot sync failed to start: {e}")


# ── Revive-from-agent-log + transcript buffer renderers ── moved to
# mc/blueprints/agent_routes.py (1.12).


def _reconcile_pending_agent_log_entries():
    """At startup, flip any leftover 'in_progress' agent_log rows to 'interrupted'.

    Pending rows come from _log_agent_dispatch_pending. If the server restarts
    while a session is in flight, the pending row never gets upserted by
    _log_agent_completion. At startup nothing is live yet, so any in_progress
    row is by definition orphaned.
    """
    try:
        projects = load_projects()
    except Exception as e:
        _log(f"[reconcile-pending] load_projects failed: {e}")
        return
    flipped_total = 0
    try:                                  # MC-1150 P4: adopted sessions ARE live
        from mc import agent_shim_adopt as _adopt
        adopted = _adopt.adopted_session_ids()
    except Exception as e:
        _log(f'[reconcile-pending] adoption lookup failed: {e}', flush=True)
        adopted = frozenset()
    for p in projects:
        pid = p.get('id')
        if not pid:
            continue
        if p.get('_is_incognito_project') or pid == INCOGNITO_PROJECT_ID:
            continue
        try:
            log = _log_maintenance.snapshot(pid)
            before = copy.deepcopy(log)
            flipped = []
            for e in log:
                if e.get('status') == 'in_progress' and e.get('session_id') not in adopted:
                    e['status'] = 'interrupted'
                    flipped.append(e)
            if flipped:
                flipped_total += _log_maintenance.commit(pid, before, log)
                # After the flip is saved, so the next boot cannot note it again.
                _restart_notice.note(pid, flipped)
        except Exception as e:
            _log(f"[reconcile-pending] {pid}: {e}")
    if flipped_total:
        _log(f"[reconcile-pending] flipped {flipped_total} orphaned in_progress entr{'y' if flipped_total == 1 else 'ies'} to 'interrupted'")


# ── Phase 4 Distiller registration ───────────────────────────────────────────
# distiller.py is the cross-session learning observer (v2.1 spec). Registered
# here, sourcing the scribe/checkpoint primitives from mc/memory.py (the engine
# now lives there). memory.wire() ran above, so memory.* is fully usable.
# Best-effort; failure to register doesn't break the rest of server startup.
import mc.distiller as _distiller
try:
    _SKILLS_ROOT = Path(__file__).parent / 'data' / 'skills'
    _distiller.register(
        data_root=DATA_DIR,
        skills_root=_SKILLS_ROOT,
        atomic_write_text=_atomic_write_text,
        scribe_call=memory._scribe_call,
        scribe_render_transcript=memory._scribe_render_transcript,
        log=_log,
        load_project=load_project,
        save_project=save_project,
        now_iso=now_iso,
        config_get=lambda k, d=None: CONFIG.get(k, d),
        get_per_project_semaphore=memory._get_checkpoint_sema,
        text_transform=memory._provider_transform,
        resolve_model=memory._model_for_provider,
        load_agent_log=_bp_agent._load_agent_log,
    )
except Exception as _distiller_reg_err:
    _log(f"[distiller] registration failed: {_distiller_reg_err!r} — "
         f"Distiller will be inert this run")


# ── Agent dispatch family ── extracted to mc/blueprints/agent_routes.py (1.12):
# claude resolution + pid/kill/window helpers, incognito pseudo-project, MCP
# trim catalog, claude flags + auto-model router, sysprompt files,
# ProjectAgentManager + guardians, process-ledger writers, upload-image,
# provider auth/env routes + legacy /api/claude shims, context builders, BOTH
# stream readers, agent_log store + completion writers, revive, dispatch
# internals, the 11 agent/* routes (followup moved WHOLE), plan-file pair,
# transcript/reconstruct, run-history + usage. wire() late-binds the
# memory/scribe/condense seams (THE LOAD-BEARING LINE — that machinery now
# lives in mc/memory.py, the mop-up sibling; the seam values below are sourced
# from memory.*: _scribe_call, _dispatch_condense, _should_condense,
# _get_condense_status, _maybe_checkpoint, _write_session_memory, _memory_search,
# _get_memory_path/_get_archive_path, _find_transcript_file/_parse_transcript_
# messages/_recent_claude_transcripts, _session_too_large, _long_session_advisory,
# _resume_is_fragile, _encode_project_path, _extract_transcript_telemetry), plus
# the path/Popen consts that stay in server.py. The reaper-family writers
# (_proc_identity/_persist_pid_ledger) now live in mc/process_ledger.py (mop-up);
# the two slots below source them from there (process_ledger.*, imported above).
_bp_agent.wire(
    data_dir=DATA_DIR,
    uploads_dir=UPLOADS_DIR,
    app_dir=_APP_DIR,
    port=PORT,
    shared_rules_path=SHARED_RULES_PATH,
    provider_env_path=_DATA_ROOT / 'data' / 'provider_env.json',
    claude_home=CLAUDE_HOME,
    popen_flags=_POPEN_FLAGS,
    startupinfo=_STARTUPINFO,
    load_project_fn=_bp_projects.load_project,
    save_project_fn=_bp_projects.save_project,
    load_projects_fn=_bp_projects.load_projects,
    get_memory_path_fn=memory._get_memory_path,
    get_archive_path_fn=memory._get_archive_path,
    memory_search_fn=memory._memory_search,
    maybe_checkpoint_fn=memory._maybe_checkpoint,
    write_session_memory_fn=memory._write_session_memory,
    dispatch_condense_fn=memory._dispatch_condense,
    should_condense_fn=memory._should_condense,
    get_condense_status_fn=memory._get_condense_status,
    scribe_call_fn=memory._scribe_call,
    find_transcript_file_fn=memory._find_transcript_file,
    parse_transcript_messages_fn=memory._parse_transcript_messages,
    recent_claude_transcripts_fn=memory._recent_claude_transcripts,
    session_too_large_fn=memory._session_too_large,
    long_session_advisory_fn=memory._long_session_advisory,
    resume_is_fragile_fn=memory._resume_is_fragile,
    encode_project_path_fn=memory._encode_project_path,
    extract_transcript_telemetry_fn=memory._extract_transcript_telemetry,
    proc_identity_fn=process_ledger._proc_identity,
    persist_pid_ledger_fn=process_ledger._persist_pid_ledger,
    runtime_lifecycle_service=_runtime_lifecycle_service,
)
app.register_blueprint(_bp_agent.bp)
from mc.blueprints import agent_timeline_routes as _bp_agent_timeline  # noqa: E402
app.register_blueprint(_bp_agent_timeline.bp)
from mc.blueprints import conversation_pages_routes as _bp_conversation_pages  # noqa: E402
app.register_blueprint(_bp_conversation_pages.bp)
from mc.blueprints import split_send_routes as _bp_split_send  # noqa: E402
app.register_blueprint(_bp_split_send.bp)
from mc.blueprints import regular_chat_routes as _bp_regular_chat  # noqa: E402
app.register_blueprint(_bp_regular_chat.bp)
from mc.blueprints import chat_engine_routes as _bp_chat_engine  # noqa: E402
app.register_blueprint(_bp_chat_engine.bp)
from mc.blueprints import voice_routes as _bp_voice  # noqa: E402
app.register_blueprint(_bp_voice.create_blueprint(DATA_DIR.parent))
from mc import project_ledger as _project_ledger, project_ledger_git as _project_ledger_git
from mc.blueprints import project_ledger_routes as _bp_project_ledger
from mc.blueprints import lead_checkin_routes as _bp_lead_checkin
_project_ledger.configure(DATA_DIR)
app.register_blueprint(_bp_project_ledger.bp)
app.register_blueprint(_bp_lead_checkin.bp)
# Inbound shims — stayer call sites keep their bare names: the reaper
# (_pid_is_alive/_kill_pid), _dispatch_condense (+hooks) spawn path
# (get_manager/_register_process/_read_agent_stream/_hide_windows_delayed/
# _resolve_claude/_build_claude_flags), the scheduler family (1.13:
# _dispatch_agent_internal/_revive_from_agent_log/all_managers/_pid_is_alive/
# get_manager/_load_agent_log/_enrich_run_entries), startup
# (_ensure_incognito_project/_start_session_guardian/INCOGNITO_PROJECT_ID +
# the agent-log backfill/reconcile readers), the atexit cleanup
# (_unregister_process), and the AgentRuntime hooks
# (_sync_todowrite_to_backlog/_read_agent_stream/_kill_pid). The second block
# exists for tests that read/patch server.<name>
# (test_auto_model_router/test_mcp_trim/test_telemetry/test_idle_eviction/
# test_sysprompt_file/test_stream_reader_malformed/test_smoke — the
# _project_attachment_usage precedent).
_resolve_claude = _bp_agent._resolve_claude
_pid_is_alive = _bp_agent._pid_is_alive
_kill_pid = _bp_agent._kill_pid
_hide_windows_delayed = _bp_agent._hide_windows_delayed
get_manager = _bp_agent.get_manager
all_managers = _bp_agent.all_managers
_register_process = _bp_agent._register_process
_unregister_process = _bp_agent._unregister_process
_read_agent_stream = _bp_agent._read_agent_stream
_read_agent_stream_b = _bp_agent._read_agent_stream_b
_build_claude_flags = _bp_agent._build_claude_flags
_sync_todowrite_to_backlog = _bp_agent._sync_todowrite_to_backlog
_dispatch_agent_internal = _bp_agent._dispatch_agent_internal
_revive_from_agent_log = _bp_agent._revive_from_agent_log
_load_agent_log = _bp_agent._load_agent_log
_agent_log_is_readable = _bp_agent._agent_log_is_readable
_save_agent_log = _bp_agent._save_agent_log
_enrich_run_entries = _bp_agent._enrich_run_entries
INCOGNITO_PROJECT_ID = _bp_agent.INCOGNITO_PROJECT_ID
_ensure_incognito_project = _bp_agent._ensure_incognito_project
_start_session_guardian = _bp_agent._start_session_guardian
# test-compat shims (calls flow through; patches belong on the blueprint):
_session_usage_payload = _bp_agent._session_usage_payload
_sysprompt_file_args = _bp_agent._sysprompt_file_args
_sysprompt_cleanup = _bp_agent._sysprompt_cleanup
_mcp_server_catalog = _bp_agent._mcp_server_catalog
_resolve_project_mcp_config = _bp_agent._resolve_project_mcp_config
_ENGRAM_MCP_SPEC = _bp_agent._ENGRAM_MCP_SPEC
_skills_catalog_block = _bp_agent._skills_catalog_block
_should_evict_idle_session = _bp_agent._should_evict_idle_session
_route_dispatch_model = _bp_agent._route_dispatch_model
_resolve_dispatch_model = _bp_agent._resolve_dispatch_model
_router_stat = _bp_agent._router_stat
_AUTO_MODEL_VALID = _bp_agent._AUTO_MODEL_VALID

# ── Topics Digest (topics_routes.py) ── one cheap-model pass clusters a
# project's chats into deduplicated TOPICS with gists. Wired here so _bp_agent's
# transcript/agent-log readers (bound just above) are available.
from mc.blueprints import topics_routes as _bp_topics  # noqa: E402
_bp_topics.wire(
    scribe_call_fn=memory._scribe_call,
    load_project_fn=_bp_projects.load_project,
    recent_transcripts_fn=memory._recent_claude_transcripts,
    load_agent_log_fn=_bp_agent._load_agent_log,
    data_dir=DATA_DIR,
    model='haiku',
)
app.register_blueprint(_bp_topics.bp)

# ── PID-ledger reaper wiring (mop-up: mc/process_ledger.py) ──────────────────
# wire() runs HERE — after _bp_agent's _pid_is_alive/_kill_pid are bound above
# (the reaper calls them). No inbound shims: every caller uses process_ledger.*
# directly (the wire slots + the __main__ reaper call); the test patches
# mc.process_ledger.* (the test-port rule).
process_ledger.wire(
    pid_ledger_path=_PID_LEDGER_PATH,
    pid_is_alive_fn=_bp_agent._pid_is_alive,
    kill_pid_fn=_bp_agent._kill_pid,
)


# ── Agent endpoints (dispatch/send/stream/followup/stop/interrupt/session/
# plan-file/status/guardian-reset) ── moved to mc/blueprints/agent_routes.py
# (1.12). agent_followup moved WHOLE (492 lines, per plan).
# ── Terminal session management ── moved to mc/blueprints/terminal_routes.py (1.8).


# ── Process Tracker endpoints ── moved to mc/blueprints/system_routes.py (1.6).

# ── Hivemind ── moved to mc/blueprints/hivemind_routes.py (1.10).


# ── Agent log + transcript/reconstruct routes ── moved to
# mc/blueprints/agent_routes.py (1.12).

# ## -- Scheduled-run history (run-now + runs) -- moved to
# mc/blueprints/scheduler_routes.py (1.13).


# ── Hivemind: persistent multi-agent collaboration ── extracted to
# mc/blueprints/hivemind_routes.py (1.10): all 28 /api/hivemind* routes (27
# from the main region above + /api/hivemind/<id>/runs from this run-history
# section — moved with its family), the _hm_* data layer, worker context
# builder + spawn, orchestrator CLI dispatch, message bus/SSE, knowledge
# base, and the background orchestrator loop (now heartbeating as
# 'hivemind-orchestrator' in /api/system/loops — Phase 2). wire() late-binds
# load_project (projects family, 1.11), the dispatch-family helpers
# (get_manager, _register_process, _read_agent_stream, _resolve_claude,
# _sysprompt_file_args/_cleanup, _hide_windows_delayed — re-homed onto
# _bp_agent at 1.12), the agent-log/run-history readers (_load_agent_log,
# _enrich_run_entries — also _bp_agent now), the _clayrune_* context feeders
# (shared with _build_agent_context — _bp_agent),
# PORT, the Popen platform consts, and the _DATA_ROOT-derived hivemind dir
# (its module-level .mkdir moved into wire()). The stanza sits HERE, not at
# the main region tombstone (a pre-1.12 placement the agent extraction kept —
# the 1.2 import-order lesson).
from mc.blueprints import hivemind_routes as _bp_hivemind  # noqa: E402

_bp_hivemind.wire(
    hivemind_dir=_DATA_ROOT / 'data' / 'hiveminds',
    port=PORT,
    load_project_fn=_bp_projects.load_project,
    get_manager_fn=_bp_agent.get_manager,
    register_process_fn=_bp_agent._register_process,
    read_agent_stream_fn=_bp_agent._read_agent_stream,
    resolve_claude_fn=_bp_agent._resolve_claude,
    sysprompt_file_args_fn=_bp_agent._sysprompt_file_args,
    sysprompt_cleanup_fn=_bp_agent._sysprompt_cleanup,
    hide_windows_delayed_fn=_bp_agent._hide_windows_delayed,
    log_agent_activity_fn=_bp_projects._log_agent_activity,
    load_agent_log_fn=_bp_agent._load_agent_log,
    enrich_run_entries_fn=_bp_agent._enrich_run_entries,
    clayrune_universal_capabilities_fn=_bp_agent._clayrune_universal_capabilities,
    clayrune_api_reference_fn=_bp_agent._clayrune_api_reference,
    clayrune_api_pointer_card_fn=_bp_agent._clayrune_api_pointer_card,
    assert_runtime_project_generation_fn=_bp_agent._assert_runtime_project_generation,
    popen_flags=_POPEN_FLAGS,
    startupinfo=_STARTUPINFO,
)
app.register_blueprint(_bp_hivemind.bp)

# HR-4b reviewer verdict adapter (BUILTINS-4): HTTP only. The lifecycle gate and
# status come from HR-4a's mc/hivemind_reviewer.py, resolved lazily per request
# and failing closed (every verdict held) while that module is absent.
from mc.blueprints import hivemind_review_routes as _bp_hivemind_review  # noqa: E402

_hr_verdict_guard, _hr_reviewer_status = _bp_hivemind_review.lifecycle_for(_bp_hivemind)
_bp_hivemind_review.wire(
    hivemind_dir=_DATA_ROOT / 'data' / 'hiveminds',
    load_project_fn=_bp_projects.load_project,
    assert_project_generation_fn=_bp_agent._assert_runtime_project_generation,
    verdict_guard_fn=_hr_verdict_guard,
    reviewer_status_fn=_hr_reviewer_status,
)
app.register_blueprint(_bp_hivemind_review.bp)

# OS33: the human-only release of a held reviewed integration.
from mc.blueprints import hivemind_integration_routes as _bp_hivemind_integration  # noqa: E402

app.register_blueprint(_bp_hivemind_integration.bp)

# OS26 d: the human-only "synthesize now" route the dashboard button calls.
from mc.blueprints import hivemind_synthesize_routes as _bp_hivemind_synthesize  # noqa: E402

app.register_blueprint(_bp_hivemind_synthesize.bp)

# Agent-proposed backlog items: the human-only Accept / Dismiss routes.
from mc.blueprints import backlog_proposal_routes as _bp_backlog_proposals  # noqa: E402

app.register_blueprint(_bp_backlog_proposals.bp)

# MC-1174: a session's plan record, read by the turn-end stall guard.
from mc.blueprints import plan_routes as _bp_plan  # noqa: E402

app.register_blueprint(_bp_plan.bp)

# Inbound shims: the two startup call sites under __main__ keep their bare
# names. atexit.register(_hivemind_orchestrator_stop.set) stays verbatim
# further down (LIFO exit-hook ordering — the 1.8 lesson; the Event lives
# in mc/state.py since Phase 0).
_start_hivemind_orchestrator = _bp_hivemind._start_hivemind_orchestrator
_hm_reconcile_stale_on_startup = _bp_hivemind._hm_reconcile_stale_on_startup


# ── Cross-agent coordination layer (Phase 0 — awareness-only) ────────────────
# docs/COORDINATION_LAYER_DESIGN.md, backlog 9518ec62. Reuses the Hivemind
# bus/SSE patterns but scoped per-project (not per-hivemind): surfaces other
# live agents' tasks + landed commits into a session's read-floor so concurrent
# siblings stop duplicating each other. Wired AFTER _bp_agent (get_manager) and
# _proj_sync (git_run, imported above at the code-sync register()). Default-OFF.
from mc.blueprints import coordination_routes as _bp_coord  # noqa: E402

_bp_coord.wire(
    coord_dir=_DATA_ROOT / 'data' / 'coordination',
    load_project_fn=_bp_projects.load_project,
    get_manager_fn=_bp_agent.get_manager,
    git_run_fn=_proj_sync.git_run,
)
app.register_blueprint(_bp_coord.bp)


# ── The Floor (MC-897 phase 1) ────────────────────────────────────────────────
# docs/AGENT_FLOOR_DESIGN.md. One cross-project read of the live `agent_sessions`
# map: rooms = projects, one figure per live SESSION. Registered after _bp_agent
# so it can borrow that map by reference — by reference on purpose, since the
# dict is mutated in place and a copy would freeze the board at import time.
from mc.blueprints import floor_routes as _bp_floor  # noqa: E402
from mc import characters as _characters_mod  # noqa: E402

# Figures live beside the other brand assets, in the repo — they ship WITH the
# app rather than being per-install data, which is why this is _APP_DIR and not
# the data root.
_characters_mod.AVATARS_DIR = _APP_DIR / 'assets' / 'avatars'

_bp_floor.wire(
    agent_sessions_ref=_bp_agent.agent_sessions,
    load_projects_fn=_bp_projects.load_projects,
    list_characters_fn=_characters_mod.list_characters,
    # NOT under data/projects/ — see the DATA_DIR-pollution rule in CLAUDE.md.
    labels_path=_DATA_ROOT / 'data' / 'agent_labels.json',
)
app.register_blueprint(_bp_floor.bp)
from mc.blueprints import job_view_routes as _bp_job_view  # noqa: E402
app.register_blueprint(_bp_job_view.bp)


# ── Run history (recent-runs/search-chats/conversations/plans/usage) ──
# moved to mc/blueprints/agent_routes.py (1.12).


# ── Rules + memory editor-CRUD endpoints ── moved to mc/blueprints/project_routes.py (1.11).


# ── Skills endpoints ── extracted to mc/blueprints/skills_routes.py (1.3).
# (Module named skills_routes, not skills — the top-level skills.py owns the
# logic and the name.) Projects-family accessors re-homed onto _bp_projects (1.11).
from mc.blueprints import skills_routes as _bp_skills  # noqa: E402

_bp_skills.wire(load_project_fn=_bp_projects.load_project,
                load_projects_fn=_bp_projects.load_projects,
                app_dir=_APP_DIR)
app.register_blueprint(_bp_skills.bp)
# Inbound shims (startup installers + the shared request helper used by the
# MCP/distiller sections until they extract):
_install_builtin_skills = _bp_skills._install_builtin_skills
_install_builtin_mcps = _bp_skills._install_builtin_mcps
_resolve_project_path_or_400 = _bp_skills._resolve_project_path_or_400

# ── MCP endpoints (server mgmt + per-project loadout + URL installer) ──
# extracted to mc/blueprints/mcp_routes.py (1.4). Projects-family accessors
# re-homed onto _bp_projects (1.11).
from mc.blueprints import mcp_routes as _bp_mcp  # noqa: E402

_bp_mcp.wire(load_project_fn=_bp_projects.load_project,
             data_dir=DATA_DIR,
             mcp_server_catalog_fn=_bp_agent._mcp_server_catalog)
app.register_blueprint(_bp_mcp.bp)
from mc.blueprints import account_connector_routes as _bp_account_connectors  # noqa: E402
app.register_blueprint(_bp_account_connectors.bp)

# ── Secrets vault (mc/secrets_store.py) ──
# Encrypted credential storage so agents can drive real logins / postings
# without a password ever entering a transcript. No wire() — the store owns its
# own paths under ~/.clayrune/ (deliberately outside the repo) and takes no
# server-family deps. Note there is no plaintext-returning route by design.
from mc.blueprints import secrets_routes as _bp_secrets  # noqa: E402
from mc.blueprints import vault_lock_responses as _bp_vault_lock_responses  # noqa: E402
app.register_blueprint(_bp_vault_lock_responses.bp)
from mc import secrets_store as _secrets_store_boot  # noqa: E402

app.register_blueprint(_bp_secrets.bp)
from mc.blueprints import browser_account_routes as _bp_browser_accounts
app.register_blueprint(_bp_browser_accounts.bp)
# MC-1047: streaming server-parented exec for a --raw child on a locked vault.
from mc.blueprints import secrets_exec_stream_routes as _bp_secrets_stream  # noqa: E402

app.register_blueprint(_bp_secrets_stream.bp)
# MC-1179 P10: the server tells a CLI which kind of caller it is (attended or not).
from mc.blueprints import secrets_caller_routes as _bp_secrets_caller  # noqa: E402
app.register_blueprint(_bp_secrets_caller.bp)

# ── Add-ons (docs/ADDON_INSTALLS_SPEC.md, MC-1022). Agents file requests; every
# route that installs, adopts or removes is behind _require_human_passcode.
# No wire(): mc/addons resolves ~/.clayrune/addons itself.
from mc.blueprints import addon_routes as _bp_addons  # noqa: E402
app.register_blueprint(_bp_addons.bp)
# MC-979: the per-boot /api/secrets/exec token is minted in `boot()` below,
# not here — this module-level stanza runs on ANY `import server` (including
# a bare `import server` from a non-pytest script, or pytest collecting this
# module), which used to call `ensure_exec_token()` right here and mint+persist
# a FRESH token to disk every time, silently overwriting the real running
# server's token file. A same-box `with-secret.py` fallback call made after
# that read the new (wrong) token off disk and got a 403 from the actual
# server, which still held the old one in memory — until the server was
# restarted (MC-981 follow-up finding, confirmed 2026-09-26).

# ── Backup / restore (Phase 1, docs/BACKUP_EXPORT_SPEC.md). No wire() — like
# secrets_routes, mc/backup.py resolves every path itself (MC_DATA_DIR / repo
# root / ~/.clayrune/backups) so tools/clayrune-backup.py can restore a broken
# install with no server running.
from mc.blueprints import backup_routes as _bp_backup  # noqa: E402

app.register_blueprint(_bp_backup.bp)

# ── Global config + folder-browse + domain settings endpoints (10 routes:
# /api/config GET+PUT, /api/browse/folders + create_folder, the 4
# /api/settings/domains, and below the project-order tombstone
# /api/list-directory + /api/create-folder) ── extracted to
# mc/blueprints/settings_routes.py (1.14, the final app-level API blueprint).
# wire() late-binds CONFIG_PATH + PROJECTS_BASE (both STAY home — _load_config +
# project_routes.wire() read them) + SETTINGS_PATH (placeholder). CONFIG is
# read+mutated live via state.CONFIG (same dict).
from mc.blueprints import settings_routes as _bp_settings  # noqa: E402

_bp_settings.wire(
    config_path=CONFIG_PATH,
    projects_base=PROJECTS_BASE,
    settings_path=SETTINGS_PATH,
)
app.register_blueprint(_bp_settings.bp)
from mc.blueprints import provider_preferences_routes as _bp_preferences
_bp_preferences.wire(data_dir=DATA_DIR)
app.register_blueprint(_bp_preferences.bp)
# Inbound shim: test_p2_3_log_shim reads server._CONFIG_EDITABLE_KEYS off the
# module (the _project_attachment_usage precedent; handlers run on the blueprint).
_CONFIG_EDITABLE_KEYS = _bp_settings._CONFIG_EDITABLE_KEYS

# ── Model pin auto-upgrade gate (Piece 2, docs/... model-auto-upgrade spec,
# 2026-09-23). All policy in mc/model_upgrade.py; this blueprint just wires
# CONFIG_PATH (same wired-not-cached pattern as settings_routes above — the
# module reads project state and state.CONFIG live on every call).
from mc.blueprints import model_upgrade_routes as _bp_model_upgrade  # noqa: E402

_bp_model_upgrade.wire(config_path=CONFIG_PATH)
app.register_blueprint(_bp_model_upgrade.bp)


# ── Project order + grid layout ── moved to mc/blueprints/project_routes.py (1.11).


# /api/list-directory + /api/create-folder ── moved to
# mc/blueprints/settings_routes.py (1.14) with the rest of the settings family.


# ── Scheduled Tasks ── moved to mc/blueprints/scheduler_routes.py (1.13):
# the cron parser + _compute_next_run + the background _scheduler_loop
# (which also drives GitHub auto-sync, code-sync auto-fetch, stale-session
# purge, and the process-tracker liveness sweep -- all moved verbatim) +
# _start_scheduler (daemon thread 'scheduler', start-once) + the 6 schedule
# routes. Phase 2: the loop now heartbeats as 'scheduler' in
# /api/system/loops. _scheduler_stop stays in mc/state.py (Phase 0); its
# atexit.register stays in server.py (LIFO exit-hook ordering).
from mc.blueprints import scheduler_routes as _bp_sched  # noqa: E402
_bp_sched.wire(
    schedules_path=SCHEDULES_PATH,
    load_project_fn=_bp_projects.load_project,
    save_project_fn=_bp_projects.save_project,
    load_projects_fn=_bp_projects.load_projects,
    log_agent_activity_fn=_bp_projects._log_agent_activity,
    dispatch_agent_internal_fn=_bp_agent._dispatch_agent_internal,
    load_agent_log_fn=_bp_agent._load_agent_log,
    enrich_run_entries_fn=_bp_agent._enrich_run_entries,
    get_manager_fn=_bp_agent.get_manager,
    all_managers_fn=_bp_agent.all_managers,
    pid_is_alive_fn=_bp_agent._pid_is_alive,
    revive_from_agent_log_fn=_bp_agent._revive_from_agent_log,
    revive_non_claude_from_agent_log_fn=_bp_agent._revive_non_claude_from_agent_log,
    record_usage_breakdown_turn_started_fn=_bp_agent._record_usage_breakdown_turn_started,
    isolated_resume_kwargs_fn=_bp_agent._isolated_resume_kwargs,
)
app.register_blueprint(_bp_sched.bp)


# Scheduler continuation helpers (_latest_*_for_schedule,
# _scheduled_run_marker, _scheduled_continue) + the /api/schedules CRUD
# routes -- moved to mc/blueprints/scheduler_routes.py (1.13).


# ── Consent-first automation suggestions (MC-915) ────────────────────────────
# The agent proposes a ready-to-run scheduled job; the human accepts (which
# creates it through the scheduler's own create path) or dismisses (latched).
# Registered AFTER the scheduler blueprint because accept calls straight into
# scheduler_routes.create_schedule_from_spec -- one job engine, not two.
from mc.blueprints import automation_routes as _bp_automation  # noqa: E402
_bp_automation.wire(
    load_agent_log_fn=_bp_agent._load_agent_log,
    load_projects_fn=_bp_projects.load_projects,
    load_project_fn=_bp_projects.load_project,
    store_path=AUTOMATION_SUGGESTIONS_PATH,
)
app.register_blueprint(_bp_automation.bp)

# Forget this conversation / Undo forget / Keep on the record (2026-12-01).
# The work is in mc/conversation_forget.py and mc/off_record.py.
from mc.blueprints import conversation_forget_routes as _bp_conversation_forget  # noqa: E402
_bp_conversation_forget.wire(
    load_project_fn=_bp_projects.load_project,
    load_agent_log_fn=_bp_agent._load_agent_log,
    update_agent_log_fn=_bp_agent._update_agent_log,
    data_dir=DATA_DIR,
)
app.register_blueprint(_bp_conversation_forget.bp)
# The registry is rebuilt at startup and after a restore (mc/off_record_repair.py).
from mc import off_record_repair as _off_record_repair  # noqa: E402
_off_record_repair.wire(
    load_projects_fn=_bp_projects.load_projects,
    load_agent_log_fn=_bp_agent._load_agent_log,
    update_agent_log_fn=_bp_agent._update_agent_log,
)


# ── The Desk (docs/THE_DESK_SPEC.md) ─────────────────────────────────────────
# A workspace peer to the Floor, not a tab inside each project — the content
# itself demands it: stories from different projects go out under the same voice
# on the same calendar. Routes are /api/desk/..., the per-project Social tab
# stays as a filtered view of the queue. Nothing in this blueprint publishes;
# the approval gate is a platform term, not our caution.
from mc.blueprints import desk_routes as _bp_desk  # noqa: E402
_bp_desk.wire(
    load_projects_fn=_bp_projects.load_projects,
    load_project_fn=_bp_projects.load_project,
    # One dispatch engine, not two: /api/desk/draft goes through the same
    # internal call /api/project/<id>/agent/dispatch does, so the Desk cannot
    # acquire a private way to start an agent. Same reasoning as
    # automation_routes.accept calling scheduler_routes' own create path.
    dispatch_fn=_bp_agent._dispatch_agent_internal,
    store_path=DESK_STORE_PATH,
    signals_path=DESK_SIGNALS_PATH,
    # Needed for the incognito exclusion in the voice seeder — see
    # desk_voice_seed.incognito_dirs. The seeder refuses to guess it.
    projects_dir=DATA_DIR,
    # Asset paths a piece may carry (`data/uploads`, the /api/serve-image root).
    uploads_root=UPLOADS_DIR,
)
app.register_blueprint(_bp_desk.bp)

# MC-1187 follow-up F2: an unreadable Desk store answers 503 on every Desk route.
from mc.blueprints import desk_store_unreadable_routes as _bp_desk_store_unreadable  # noqa: E402
app.register_blueprint(_bp_desk_store_unreadable.bp)

from mc.blueprints import desk_export_routes as _bp_desk_export  # noqa: E402
app.register_blueprint(_bp_desk_export.bp)

# MC-1152 channel impact. DARK: every route answers 404 until the config key
# `desk_impact_links_enabled` is set (mc/blueprints/desk_impact_routes.py).
from mc.blueprints import desk_impact_routes as _bp_desk_impact  # noqa: E402
app.register_blueprint(_bp_desk_impact.bp)
# Its Goal-screen comparison is a separate switch, `desk_impact_compare_enabled`
# (mc/blueprints/desk_impact_compare_routes.py), also dark by default.
from mc.blueprints import desk_impact_compare_routes as _bp_desk_impact_compare  # noqa: E402
app.register_blueprint(_bp_desk_impact_compare.bp)

# MC-1151 agent listings: routes only, no screen calls them yet.
from mc.blueprints import desk_agent_routes as _bp_desk_agent_listings  # noqa: E402
_bp_desk_agent_listings.wire(base_dir=_DATA_ROOT, projects_dir=DATA_DIR)
app.register_blueprint(_bp_desk_agent_listings.bp)

from mc import desk_project_media as _desk_project_media  # noqa: E402
_desk_project_media.wire(load_projects_fn=_bp_projects.load_projects,
                        media_dir=Path(_DATA_ROOT) / 'data' / 'media', uploads_root=UPLOADS_DIR)
app.register_blueprint(_desk_project_media.bp)

from mc import desk_file_explorer as _desk_file_explorer  # noqa: E402
_desk_file_explorer.wire(load_projects_fn=_bp_projects.load_projects)
from mc.blueprints import desk_file_explorer_routes as _bp_desk_explorer  # noqa: E402
from mc.blueprints import desk_library_folders_routes as _bp_desk_folders  # noqa: E402
app.register_blueprint(_bp_desk_explorer.bp)
app.register_blueprint(_bp_desk_folders.bp)

from mc.blueprints import desk_render_recovery_routes as _bp_desk_render_recovery  # noqa: E402
app.register_blueprint(_bp_desk_render_recovery.bp)

# Desk "Something else" services (Connections' Add service): a plain blueprint
# over mc.desk_services, which shares the Desk store wired just above.
from mc.blueprints import desk_services_routes as _bp_desk_services  # noqa: E402
app.register_blueprint(_bp_desk_services.bp)
# Connect by URL: inspect an address, one Save (vault entry then Desk record). Own module.
from mc.blueprints import desk_connect_routes as _bp_desk_connect  # noqa: E402
app.register_blueprint(_bp_desk_connect.bp)
# Connect by URL, unknown services: page + MCP-registry lookup through the isolated transform. Own module.
from mc.blueprints import desk_connect_discover_routes as _bp_desk_connect_discover  # noqa: E402
app.register_blueprint(_bp_desk_connect_discover.bp)
# Connect by URL, user-chosen MCP/API: editable parameter drafts from registry/README/OpenAPI. Own module.
from mc.blueprints import desk_connect_detect_routes as _bp_desk_connect_detect  # noqa: E402
app.register_blueprint(_bp_desk_connect_detect.bp)

from mc.blueprints import desk_connect_purpose_routes as _bp_desk_connect_purpose  # noqa: E402
app.register_blueprint(_bp_desk_connect_purpose.bp)

# Connect by URL, the connection-type projection (MC-1062 ticket 01): Sign in / API / MCP for one service. Own module.
from mc.blueprints import desk_connect_type_routes as _bp_desk_connect_type  # noqa: E402
app.register_blueprint(_bp_desk_connect_type.bp)

# Connect by URL, browser connection setup with no developer app (MC-1062 ticket 03): account + named profile + login name. Own module.
from mc.blueprints import desk_connect_browser_setup_routes as _bp_desk_connect_browser_setup  # noqa: E402
app.register_blueprint(_bp_desk_connect_browser_setup.bp)
from mc.blueprints import desk_connect_browser_profile_routes as _bp_desk_connect_browser_profile  # noqa: E402
app.register_blueprint(_bp_desk_connect_browser_profile.bp)
from mc.blueprints import desk_connect_browser_check_routes as _bp_desk_connect_browser_check  # noqa: E402
app.register_blueprint(_bp_desk_connect_browser_check.bp)
from mc.blueprints import desk_assisted_post_routes as _bp_desk_assisted_post  # noqa: E402
app.register_blueprint(_bp_desk_assisted_post.bp)
from mc.blueprints import desk_not_posted_routes as _bp_desk_not_posted  # noqa: E402
app.register_blueprint(_bp_desk_not_posted.bp)
from mc.blueprints import desk_connect_permission_routes as _bp_desk_connect_permission  # noqa: E402
app.register_blueprint(_bp_desk_connect_permission.bp)
from mc.blueprints import desk_signin_method_routes as _bp_desk_signin_method  # noqa: E402
app.register_blueprint(_bp_desk_signin_method.bp)
from mc.blueprints import desk_connect_signin_reuse_routes as _bp_desk_connect_signin_reuse  # noqa: E402
app.register_blueprint(_bp_desk_connect_signin_reuse.bp)

# User-chosen MCP server (slice U2a): Review card + the one passcode Save for a self-contained npm package. Own module.
from mc.blueprints import desk_connect_custom_routes as _bp_desk_connect_custom  # noqa: E402
app.register_blueprint(_bp_desk_connect_custom.bp)
from mc.blueprints import desk_saved_site_account_routes as _bp_saved_site
app.register_blueprint(_bp_saved_site.bp)
from mc.blueprints import desk_saved_mcp_draft_routes as _bp_saved_mcp
app.register_blueprint(_bp_saved_mcp.bp)
from mc.blueprints import desk_connection_removal_routes as _bp_desk_connection_removal  # noqa: E402
app.register_blueprint(_bp_desk_connection_removal.bp)
from mc.blueprints import desk_engine_connection_routes as _bp_desk_engine_connection  # noqa: E402
app.register_blueprint(_bp_desk_engine_connection.bp)
from mc.blueprints import desk_connect_package_help_routes as _bp_desk_connect_package_help  # noqa: E402
app.register_blueprint(_bp_desk_connect_package_help.bp)

# User-chosen REMOTE MCP server (slice U2d): Review card, human-started check, adopt. Its Save is the one above. Own module.
from mc.blueprints import desk_connect_remote_routes as _bp_desk_connect_remote  # noqa: E402
app.register_blueprint(_bp_desk_connect_remote.bp)

# Sign in with a saved login (slice P2b): type a vault login into the pane's declared sign-in page. Own module.
from mc.blueprints import desk_connect_signin_routes as _bp_desk_connect_signin  # noqa: E402
app.register_blueprint(_bp_desk_connect_signin.bp)

# Sign in BEFORE the Save, held in server memory until it (Connect flow, Details step). Own module.
from mc.blueprints import desk_held_signin_routes as _bp_desk_held_signin  # noqa: E402
app.register_blueprint(_bp_desk_held_signin.bp)

# Passkeys (docs/PASSKEYS_SPEC.md slice 1): host-only enrollment, list, revoke. Own
# module; authorizes nothing yet. wire() hands it the configured port, from which it
# derives the one Host/Origin it will accept.
from mc.blueprints import passkey_routes as _bp_passkeys  # noqa: E402
_bp_passkeys.wire(port=PORT)
app.register_blueprint(_bp_passkeys.bp)

# Desk Studio's delete + Undo for Recent rows, over the same Desk store and uploads.
from mc.blueprints import desk_studio_items_routes as _bp_desk_studio_items  # noqa: E402
app.register_blueprint(_bp_desk_studio_items.bp)
from mc.blueprints import desk_piece_lifecycle_routes as _bp_piece_lifecycle  # noqa: E402
app.register_blueprint(_bp_piece_lifecycle.bp)

# Standalone Studio articles (no campaign behind them), same Desk store. Own module.
from mc.blueprints import desk_studio_articles_routes as _bp_desk_studio_articles  # noqa: E402
app.register_blueprint(_bp_desk_studio_articles.bp)
from mc.blueprints import desk_article_chat_routes as _bp_desk_article_chat  # noqa: E402
app.register_blueprint(_bp_desk_article_chat.bp)
from mc.blueprints import desk_agent_chat_routes as _bp_desk_agent_chat  # noqa: E402
app.register_blueprint(_bp_desk_agent_chat.bp)

from mc.blueprints import desk_capture_routes as _bp_desk_capture  # noqa: E402
app.register_blueprint(_bp_desk_capture.bp)
from mc.blueprints import merge_review_routes as _bp_merge_review  # noqa: E402
app.register_blueprint(_bp_merge_review.bp)
from mc.blueprints import clayrune_mcp_routes as _bp_clayrune_mcp  # noqa: E402
app.register_blueprint(_bp_clayrune_mcp.bp)
from mc.blueprints import preserved_worktrees_routes as _bp_preserved_worktrees  # noqa: E402
app.register_blueprint(_bp_preserved_worktrees.bp)

# mc.desk_publish (simplification plan §5 step 2) is a plain module, not a
# blueprint: callers are the human-gated reply route and mc.desk_tick (R1-W
# S7, behind the passcode approve route), so this only gives it a durable
# path for its idempotency receipts.
import mc.desk_publish as _desk_publish  # noqa: E402
_desk_publish.RECEIPTS_PATH = DESK_RECEIPTS_PATH

# mc.desk_engines (MC-1019): the render-job store (spend accounting, so it sits
# beside the receipts, outside DATA_DIR) and the uploads root its outputs and
# input assets must live under.
import mc.desk_engines as _desk_engines  # noqa: E402
_desk_engines.JOBS_PATH = DESK_ENGINE_JOBS_PATH
_desk_engines.UPLOADS_ROOT = UPLOADS_DIR
from mc.blueprints import desk_model_discovery_routes as _bp_desk_model_discovery
app.register_blueprint(_bp_desk_model_discovery.bp)
from mc.blueprints import desk_model_suggest_routes as _bp_desk_model_suggest
app.register_blueprint(_bp_desk_model_suggest.bp)


# ── Workflow builder (docs/WORKFLOW_BUILDER_SPEC.md, MC-871) ─────────────────
# Phase 1: runner + stores only. Definition CRUD and approval decisions are
# gated against agent callers INSIDE the blueprint (workflow_routes._refuse_
# if_agent_caller) -- the authority guard is enforced at the route, not by
# this wiring. dispatch_agent_internal_fn is the SAME callable the scheduler
# and the Desk use: one dispatch engine, not a private path for workflows.
from mc.blueprints import workflow_routes as _bp_workflows  # noqa: E402
_bp_workflows.wire(
    workflows_path=WORKFLOWS_PATH,
    workflow_runs_dir=WORKFLOW_RUNS_DIR,
    dispatch_agent_internal_fn=_bp_agent._dispatch_agent_internal,
    load_agent_log_fn=_bp_agent._load_agent_log,
    session_summary_fn=_bp_agent._last_reply_text,
)
app.register_blueprint(_bp_workflows.bp)

from mc.blueprints import dev_harness_routes as _bp_dev_harness  # noqa: E402
_bp_dev_harness.wire(data_root=DATA_DIR.parent, load_project_fn=_bp_projects.load_project)
app.register_blueprint(_bp_dev_harness.bp)


# ── Static ───────────────────────────────────────────────────────────────────

@app.route('/sw.js')
def service_worker():
    # Served at root so the SW scope covers the whole origin (`/?session=...`
    # deep links delivered via push need to be routable from this worker).
    root = Path(STATIC_DIR)
    script = (root / 'sw.js').read_text(encoding='utf-8')
    for url, versioned in dashboard_assets.icon_urls(root).items():
        script = script.replace(f"'{url}'", f"'{versioned}'")
    resp = Response(script, mimetype='application/javascript')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/'
    resp.add_etag()
    return resp.make_conditional(request)


@app.route('/manifest.json')
def web_app_manifest():
    """PWA manifest, served from root with the correct
    `application/manifest+json` Content-Type and no-cache so manifest edits
    take effect on next page load instead of being stuck behind Flask's
    default 12-hour static-file cache. Chrome's installability check is
    sensitive to manifest changes; without no-cache the install offer can
    silently stall on the old cached copy.
    """
    root = Path(STATIC_DIR)
    urls = dashboard_assets.icon_urls(root)
    manifest = json.loads((root / 'manifest.json').read_bytes())
    for icon in manifest.get('icons', []):
        icon['src'] = urls.get(icon['src'].split('?', 1)[0], icon['src'])
    resp = jsonify(manifest)
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Content-Type'] = 'application/manifest+json'
    resp.add_etag()
    return resp.make_conditional(request)


@app.route('/')
def index():
    root = Path(STATIC_DIR)
    html = (root / 'index.html').read_text(encoding='utf-8')
    resp = Response(dashboard_assets.render_index(html, dashboard_assets.asset_urls(root)), mimetype='text/html')
    # Android WebView needs a fresh shell on each load to see the current URLs.
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    return resp


@app.route('/api/version')
def api_version():
    """The reload prompt watches the whole deploy; each asset has its own hash."""
    root = Path(STATIC_DIR)
    return jsonify({'version': dashboard_assets.deploy_version(root, dashboard_assets.asset_urls(root))})


import atexit

def _cleanup_persistent_agents():
    """Clean up any Mode B persistent processes on server shutdown."""
    for sid, session in list(agent_sessions.items()):
        if session.get('mode') == 'B' and session.get('process_alive'):
            try:
                session['proc'].stdin.close()
            except Exception:
                pass
            # Agent children now lead their own session (POPEN_NEW_SESSION) and no
            # longer take the terminal's Ctrl-C with the server, so reap the
            # whole tree here, not just the CLI pid (guarded: never the server).
            try:
                from mc.proc_kill import kill_tree as _kill_tree
                _kill_tree(session['proc'].pid)
            except Exception:
                pass
            try:
                session['proc'].kill()
            except Exception:
                pass
            _unregister_process(session['proc'].pid)

def _cleanup_terminals():
    for sid, session in list(terminal_sessions.items()):
        if session['status'] == 'running':
            _kill_terminal_session(session)

def _cleanup_browsers():
    """Kill any headless Chromium panes on shutdown so they don't orphan.
    Self-contained (late import) so a crash before the blueprint wired can't
    break the exit hook."""
    try:
        from mc.blueprints import browser_routes as _b
        from mc.state import browser_sessions as _bs
    except Exception:
        return
    for sid, session in list(_bs.items()):
        try:
            _b._kill_browser_session(session)
        except Exception:
            pass

def _stop_delegation_delivery_at_shutdown():
    result = _bp_agent.stop_delegation_delivery()
    if result.get('timed_out'):
        _log('[delegation-delivery] shutdown join timed out; in-flight '
             'handoff remains owned and fenced', flush=True)
    return result


atexit.register(_cleanup_persistent_agents)
# Register after persistent-agent cleanup so atexit's LIFO order stops the
# delivery loop first. This prevents a late parent callback from entering agent
# state while process cleanup has begun. stop_delegation_delivery performs a
# bounded join; a timed-out in-flight handoff remains owned and fenced.
atexit.register(_stop_delegation_delivery_at_shutdown)
atexit.register(_runtime_lifecycle_service.stop)
atexit.register(_cleanup_terminals)
atexit.register(_cleanup_browsers)
atexit.register(_scheduler_stop.set)
atexit.register(_hivemind_orchestrator_stop.set)
atexit.register(_bp_coord._stop.set)  # stop the coordination daemon on exit

# ── Session Guardian check family ── moved to mc/blueprints/agent_routes.py
# (1.12). atexit.register(_guardian_stop.set) stays below (1.8 LIFO lesson).


atexit.register(_guardian_stop.set)


def _check_port_conflict():
    """Refuse to start if another MC is already on our port.

    This used to be a non-fatal warning. It's now fatal because two MCs
    sharing a port (which Windows allows in some socket configurations)
    leads to traffic splitting between two `agent_sessions` dicts —
    requests look like they "migrate" between instances and killing one
    instance kills agents the other doesn't know about.

    Bypass: set MC_ALLOW_PORT_CONFLICT=1 if you genuinely need two MCs
    competing for the port (rare; almost always a misconfiguration).

    Restart-aware bypass: if MC_RESTART_FROM_PID is set, this is the new
    instance from a `/api/system/restart` re-exec. On Windows, os.execv
    actually spawns a new process and exits the old one, so the old
    process briefly still holds the port. Wait up to 15s for it to release
    before declaring a true conflict.
    """
    import socket
    def _try_bind():
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((_bind_host_v4(), PORT))
            s.close()
            return True
        except OSError:
            try: s.close()
            except Exception: pass
            return False

    def _who_answers():
        # Windows: the bind() probe above PASSES when the live listener is the
        # dual-stack AF_INET6 socket the server used to open with SO_REUSEADDR
        # (on Windows SO_REUSEADDR means "another socket may bind this port too").
        # Seen 2026-08-29: the ClayruneAutostart task held 5199 and start.bat
        # started a second server on the same port anyway; the pair then split
        # traffic, the newer one's startup reaper killed the older one's agents,
        # and an agent "cleaned up the duplicate" by taskkilling a server.
        # A connect() probe cannot be fooled: if anything accepts, the port is taken.
        # Returns the loopback address that answered, or None.
        for fam, addr in ((socket.AF_INET, '127.0.0.1'), (socket.AF_INET6, '::1')):
            s = socket.socket(fam, socket.SOCK_STREAM)
            s.settimeout(0.5)
            try:
                s.connect((addr, PORT))
                return addr
            except OSError:
                pass
            finally:
                try: s.close()
                except Exception: pass
        return None

    def _is_clayrune(addr):
        """Is the thing holding our port another Clayrune, or a stranger?

        A connect() hit alone can't tell them apart, and the two need opposite
        advice: stop the other MC, versus move Clayrune off a port something
        else owns. /api/system/heartbeat is the cheapest positive ID we have —
        it needs no auth on loopback and answers started_at + pid.
        """
        import urllib.request
        host = f'[{addr}]' if ':' in addr else addr
        try:
            with urllib.request.urlopen(
                    f'http://{host}:{PORT}/api/system/heartbeat', timeout=1.0) as r:
                data = json.loads(r.read().decode('utf-8'))
            return 'started_at' in data and 'pid' in data
        except Exception:
            return False  # No answer / not JSON / not our shape => not Clayrune.

    def _port_free():
        return _try_bind() and _who_answers() is None

    # Consume the restart marker up front, on EVERY path. It used to be popped
    # only when the wait loop saw the port free up, so a restart whose port was
    # already free left it in os.environ -- and every agent, test run and
    # subprocess this server spawned inherited it. Measured 2026-09-17: an
    # agent's pytest then sent test_port_conflict into this 15s wait loop and
    # the full suite hung at ~62%.
    restart_parent = os.environ.pop('MC_RESTART_FROM_PID', '')

    if _port_free():
        return  # Clean — port is free.

    # Restart re-exec window: the parent we just replaced may still be releasing
    # the socket. Poll briefly before treating this as a real conflict.
    if restart_parent:
        deadline = _time.time() + 15.0
        while _time.time() < deadline:
            _time.sleep(0.3)
            if _port_free():
                _log(f"[port-conflict] dying parent (PID {restart_parent}) released port {PORT}; continuing.", flush=True)
                return
        _log(f"[port-conflict] waited 15s for parent PID {restart_parent} to release port {PORT}; falling through to conflict check.", flush=True)

    other_pids: list[str] = []
    pid_details: dict[str, str] = {}
    # TODO(linux/macos): when MC runs on POSIX, add equivalent diagnostic
    # branches so the conflict message names what's holding the port:
    #   Linux  → `ss -lntp 'sport = :<PORT>'`  (parses users:(("name",pid=N,...)))
    #   macOS  → `lsof -i :<PORT> -P -n -sTCP:LISTEN`  (image name in column 1, PID in column 2)
    # The restart flow itself already works on POSIX (close_fds + start_new_session),
    # so this is purely UX — without it the abort message just says "port in use"
    # with no PID list. Not urgent; only matters when the wait-15s bypass fails.
    if sys.platform == 'win32':
        try:
            result = subprocess.run(
                ['netstat', '-ano'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
            pids = set()
            for line in result.stdout.splitlines():
                fields = line.split()
                if (len(fields) == 5 and fields[0] == 'TCP'
                        and fields[1].rpartition(':')[2] == str(PORT)
                        and fields[3] == 'LISTENING' and fields[4].isdigit()):
                    pids.add(fields[4])
            my_pid = str(os.getpid())
            other_pids = sorted(pids - {my_pid})
            # Identify each holder by image name + parent PID. Helps tell
            # whether we're fighting an orphan child process (e.g. claude.exe
            # that inherited our socket FD) vs an unrelated MC instance.
            for pid in other_pids:
                try:
                    out = subprocess.run(
                        ['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'],
                        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
                    line = out.stdout.strip().splitlines()[0] if out.stdout.strip() else ''
                    if line and ',' in line:
                        # CSV: "image","pid","sessionname","session#","memusage"
                        image = line.split(',')[0].strip().strip('"')
                        pid_details[pid] = image
                except Exception as exc:
                    _log(f'[port-conflict] tasklist lookup for PID {pid} failed: {exc}')
        except Exception as exc:
            _log(f'[port-conflict] netstat lookup failed: {exc}')

    msg_lines = [
        "",
        "=" * 72,
        f"  Clayrune cannot start: port {PORT} is already in use.",
        "=" * 72,
    ]
    if other_pids:
        if pid_details:
            described = [f"{p} ({pid_details.get(p, '?')})" for p in other_pids]
            msg_lines.append(f"  Held by PID(s): {', '.join(described)}")
        else:
            msg_lines.append(f"  Held by PID(s): {', '.join(other_pids)}")
    # Name the holder. "Another Clayrune" and "a stranger on our port" need
    # opposite fixes, and the old message assumed the first — sending anyone
    # whose port was taken by an unrelated service off to hunt a second MC
    # that does not exist.
    answering = _who_answers()
    if answering is not None and _is_clayrune(answering):
        msg_lines += [
            "",
            "  Another Clayrune is already running on this port — it answered",
            "  /api/system/heartbeat. Running two at once causes traffic to",
            "  split between them, duplicates agent sessions, and produces",
            "  'unrecoverable error' conditions when one instance shuts down.",
            "",
            "  To fix:",
            "    1. Use the already-running instance (it is serving now), or",
            "    2. Stop it first, then start this one, or",
            "    3. Set MC_ALLOW_PORT_CONFLICT=1 if you really need both",
            "       (rare; only meaningful for protocol-level testing).",
        ]
    elif answering is not None:
        msg_lines += [
            "",
            "  The holder is NOT Clayrune — something answered on this port but",
            "  not /api/system/heartbeat. Some other service owns it.",
            "",
            "  To fix:",
            "    1. Move Clayrune to a free port: set MC_PORT, or change",
            f"       \"port\" in config.json (currently {PORT}), or",
            "    2. Stop whatever else is using the port.",
        ]
    else:
        # Bind refused but nothing accepts: a socket in TIME_WAIT, a bind
        # without listen(), or a firewall eating loopback connects.
        msg_lines += [
            "",
            "  Something holds the port but does not answer connections —",
            "  a socket still closing (TIME_WAIT) or a process that bound",
            "  without listening. Retrying in a few seconds usually clears it.",
            "",
            "  To fix:",
            "    1. Wait a few seconds and start again, or",
            "    2. Set MC_ALLOW_PORT_CONFLICT=1 to start anyway",
            "       (rare; only meaningful for protocol-level testing).",
        ]
    msg_lines += ["=" * 72, ""]
    _log('\n'.join(msg_lines), flush=True)

    # Forensic log
    try:
        from datetime import datetime
        log_path = Path(_DATA_ROOT) / 'port_conflict.log'
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f"{datetime.utcnow().isoformat()}Z  PID {os.getpid()} aborting, "
                    f"port {PORT} held by PID(s) {','.join(other_pids) or 'unknown'}  "
                    f"cmdline: {' '.join(sys.argv)}\n")
    except Exception:
        pass

    if os.environ.get('MC_ALLOW_PORT_CONFLICT') == '1':
        _log("[port-conflict] MC_ALLOW_PORT_CONFLICT=1 set — proceeding ANYWAY. "
              "You will likely see traffic split between instances.", flush=True)
        return

    sys.exit(2)


# ─────────────────────────────────────────────────────────────────────────────
# Local mock control plane (DEV ONLY)
# ─────────────────────────────────────────────────────────────────────────────
# When MC_REMOTE_LOCAL_MOCK=1 is set, MC routes /api/_mock/connect as if it
# were the real PLATFORM_DOMAIN/connect endpoint: pretends Firebase signin
# succeeded, synthesizes plausible enrollment_token / device_id / hostname,
# and bounces back to /api/mc-callback. Lets the entire Enable -> browser ->
# callback -> enrolled flow be exercised before the real GCP control plane
# exists.
#
# To use:
#   1. Set env: MC_REMOTE_LOCAL_MOCK=1
#   2. Set env: MC_REMOTE_PLATFORM_DOMAIN=127.0.0.1:5199 (so connect URL points local)
#      (Note: connect_url() builds https://; for the local mock we deliberately
#       generate a plain http URL via the dedicated mock helper below.)
#
# This block only registers when the flag is set. Production builds with the
# flag unset have no mock endpoints.

if os.environ.get('MC_REMOTE_LOCAL_MOCK') == '1':
    # In-memory state for the mock CP
    _mock_nonces: dict = {}        # nonce_id -> { nonce, expires_at, device_id }
    _mock_devices: dict = {}       # device_id -> { device_pub_b64, hostname, username }
    _mock_lock = threading.Lock()

    def _mock_now_iso(offset_s: float = 0.0) -> str:
        from datetime import datetime, timezone, timedelta
        return (datetime.now(timezone.utc) + timedelta(seconds=offset_s)) \
            .isoformat(timespec='seconds').replace('+00:00', 'Z')

    @app.route('/v1/nonce')
    def _mock_v1_nonce():
        """Mock CP nonce endpoint (matches `03-` §3.6)."""
        device_id = request.args.get('device_id', '').strip()
        if not device_id:
            return jsonify({'code': 'bad_envelope', 'message': 'device_id required',
                            'request_id': 'mock'}), 400
        nonce_id = secrets.token_urlsafe(16)
        nonce = secrets.token_urlsafe(32)
        with _mock_lock:
            _mock_nonces[nonce_id] = {
                'nonce': nonce,
                'expires_at': _time.time() + 30,
                'device_id': device_id,
                'used': False,
            }
        return jsonify({
            'nonce': nonce,
            'nonce_id': nonce_id,
            'expires_at': _mock_now_iso(30),
        })

    @app.route('/v1/attest', methods=['POST'])
    def _mock_v1_attest():
        """Mock CP attest endpoint. Verifies BOTH signatures before issuing
        a (fake) tunnel token. Implements a subset of the 14+1 verification
        steps from `02-` §7.4 — enough to exercise the client end-to-end."""
        import base64 as _b64
        import hashlib as _hashlib
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            from cryptography.exceptions import InvalidSignature
            import rfc8785
        except Exception as e:
            return jsonify({'code': 'internal_error', 'message': f'mock missing dep: {e}',
                            'request_id': 'mock'}), 500

        body = request.get_json(silent=True) or {}
        env = body.get('envelope') or {}
        canon_hash_hex = body.get('envelope_canonical_sha256', '')
        sig_b64 = body.get('signature_b64', '')
        client_sig_b64 = body.get('client_signature_b64', '')

        if not env or not canon_hash_hex or not sig_b64 or not client_sig_b64:
            return _mock_attest_err('bad_envelope', 400, "Missing envelope fields")

        # Step 2: recompute canonical-JSON sha256
        try:
            recomputed = _hashlib.sha256(rfc8785.dumps(env)).hexdigest()
        except Exception as e:
            return _mock_attest_err('bad_canonicalization', 400, f"JCS dump failed: {e}")
        if recomputed != canon_hash_hex:
            return _mock_attest_err('bad_canonicalization', 400,
                                    f"Hash mismatch: client={canon_hash_hex} server={recomputed}")

        envelope_hash_bytes = bytes.fromhex(canon_hash_hex)

        # Step 4: device signature verifies
        try:
            device_pub_raw = _b64.b64decode(env.get('device_pub_b64', ''))
            Ed25519PublicKey.from_public_bytes(device_pub_raw).verify(
                _b64.b64decode(sig_b64), envelope_hash_bytes,
            )
        except (InvalidSignature, ValueError) as e:
            return _mock_attest_err('bad_signature', 401, f"Device sig invalid: {e}")

        # Step 4.5: client signature verifies under the registered key
        try:
            from mc_remote import attestation as _att
            expected_key_id = _att.dev_client_secret_key_id()
            expected_pub_b64 = _att.dev_client_pubkey_b64()
        except Exception as e:
            return _mock_attest_err('internal_error', 500, f"Mock can't import dev client pub: {e}")

        if env.get('client_secret_key_id') != expected_key_id:
            return _mock_attest_err('unknown_client_key', 401,
                                    f"key_id {env.get('client_secret_key_id')!r} not in active set")
        try:
            client_pub_raw = _b64.b64decode(expected_pub_b64)
            Ed25519PublicKey.from_public_bytes(client_pub_raw).verify(
                _b64.b64decode(client_sig_b64), envelope_hash_bytes,
            )
        except (InvalidSignature, ValueError) as e:
            return _mock_attest_err('bad_client_signature', 401, f"Client sig invalid: {e}")

        # Issue a "tunnel token". For the mock, it's just a random string —
        # we don't run cloudflared. Supervisor treats successful issuance
        # as proof the tunnel would be up.
        return jsonify({
            'envelope_type': 'attestation_response',
            'result': 'ok',
            'tunnel_token': f"MOCK_TUNNEL_TOKEN_{secrets.token_urlsafe(24)}",
            'tunnel_token_id': f"tt_{secrets.token_urlsafe(12)}",
            'tunnel_token_expires_at': _mock_now_iso(15 * 60),
            'next_attestation_after': _mock_now_iso(10 * 60),
            'caps': {
                'bandwidth_bytes_remaining_period': 5 * 1024 ** 3,
                'bandwidth_used_period_bytes': 0,
                'rate_limit_rps': 60,
                'max_response_bytes': 10 * 1024 ** 2,
                'max_concurrent_connections': 20,
            },
            'directives': [],
        })

    def _mock_attest_err(code: str, status: int, message: str):
        return jsonify({'code': code, 'message': message, 'request_id': 'mock'}), status

    @app.route('/api/_mock/connect')
    def _mock_clayrune_connect():
        """Dev-only: pretends to be PLATFORM_DOMAIN/connect.

        Skips Firebase signin / username pick / Cloudflare provisioning;
        immediately redirects to /api/mc-callback with synthesized values.
        Username defaults to 'devuser' but can be overridden via ?username_hint=.
        """
        from urllib.parse import urlencode
        nonce = request.args.get('nonce', '')
        username = request.args.get('username_hint', '').strip() or 'devuser'
        device_pub = request.args.get('device_pub', '')

        # Synthesize what the real CP would return
        callback_params = {
            'nonce': nonce,
            'enrollment_token': f'MOCK_TOKEN_{secrets.token_urlsafe(16)}',
            'username': username,
            'device_id': f'dev_mock_{secrets.token_urlsafe(8)}',
            # Use whatever PLATFORM_DOMAIN the proprietary mc_remote module
            # was configured with — keeps validator happy (it checks
            # hostname == <username>.<PLATFORM_DOMAIN>).
            'hostname': f'{username}.{_mock_platform_domain()}',
        }
        return redirect('/api/mc-callback?' + urlencode(callback_params))

    def _mock_platform_domain() -> str:
        try:
            from mc_remote import config as _mc_cfg
            return _mc_cfg.PLATFORM_DOMAIN
        except Exception:
            return 'clayrune.io'

    _log('[remote-access] LOCAL MOCK control plane enabled at /api/_mock/connect '
          '(dev only; do not enable in production)', flush=True)


# ── Remote Access (Mission Control Cloud) ── extracted to
# mc/blueprints/remote_routes.py (1.7): the 12 /api/remote/* routes, the /_mc
# device-label pages, /api/tunnel-handshake + /api/mc-callback, the
# session-labels store, the CF Access JWT machinery (_is_cf_tunneled_request +
# friends), the unnamed-session label enforcer + its daemon loop, and the
# mc_remote_iface provider-discovery glue (import side-effect now fires here;
# the registry is only read at request/loop time). wire() late-binds the
# _DATA_ROOT-derived session-labels path. This stanza sits ABOVE the
# push_mobile / local_auth / system stanzas so their wire() calls can re-home
# onto _bp_remote.* (names must exist at import time — the 1.2 lesson). The
# MC_REMOTE_LOCAL_MOCK dev-only mock control plane above STAYS here — it
# mocks the cloud CP, not this family. The _redirect_unlabeled_cf_session
# before_request handler stays registered on `app` below (same source
# position → hook order unchanged) with its body in the module.
from mc.blueprints import remote_routes as _bp_remote  # noqa: E402

_bp_remote.wire(
    session_labels_path=_DATA_ROOT / 'data' / 'session_labels.json',
    enrollment_liveness_path=_DATA_ROOT / 'data' / 'remote_enrollment_liveness.json',
)
app.register_blueprint(_bp_remote.bp)
# Inbound shims: startup (under __main__) starts the enforcer daemon and the
# one-shot CP warmup thread — call sites unchanged.
_session_label_enforcer_loop = _bp_remote._session_label_enforcer_loop
_warmup_control_plane = _bp_remote._warmup_control_plane
_enrollment_liveness_loop = _bp_remote._enrollment_liveness_loop


# ── Web push + presence + mobile pairing ── extracted to
# mc/blueprints/push_mobile.py (1.2). wire() late-binds _DATA_ROOT paths +
# load_project (re-homed onto _bp_projects at 1.11) + the remote-family fns
# (re-homed onto _bp_remote at 1.7). The _handle_push_signal inbound shim
# re-homed at 1.12: the stream readers moved to agent_routes, which
# cross-imports it directly; no server.py caller remains.
from mc.blueprints import push_mobile as _bp_push_mobile  # noqa: E402

_bp_push_mobile.wire(
    data_root=_DATA_ROOT,
    load_project_fn=_bp_projects.load_project,
    cf_session_nonce_fn=_bp_remote._cf_session_nonce_from_request,
    get_remote_provider_fn=_bp_remote._get_remote_provider,
)
app.register_blueprint(_bp_push_mobile.bp)

# ── Pop-out chat windows ── /api/popout/* slot registry (cap on concurrent
# popped-out conversations). Stateless wiring: nothing to inject.
from mc.blueprints import popout_routes as _bp_popout  # noqa: E402

app.register_blueprint(_bp_popout.bp)


# ── Autonomous Steward ── framework-agnostic steward/ package + thin blueprint.
# Wired AFTER push_mobile (needs _notify_push) and projects (needs the backlog
# note writer). State (fence-settings) persists under data/steward/ — OUTSIDE
# DATA_DIR (the pollution rule), so pass DATA_DIR.parent. Scope:
# docs/AUTONOMOUS_STEWARD_SCOPE.md. Reversibility fence: steward/fence.py.
from mc.blueprints import steward_routes as _bp_steward  # noqa: E402

_bp_steward.wire(
    data_root=DATA_DIR.parent,
    load_project_fn=_bp_projects.load_project,
    save_project_fn=_bp_projects.save_project,
    load_projects_fn=_bp_projects.load_projects,
    append_note_fn=_bp_projects._append_note_to_backlog_item,
    notify_push_fn=_bp_push_mobile.steward_push,
    log_fn=lambda m: _log(m, flush=True),
)
app.register_blueprint(_bp_steward.bp)
# Steward role editor support (BUILTINS-3 SR-5): read-only overview + preview.
from mc.blueprints import steward_role_routes as _bp_steward_role  # noqa: E402
app.register_blueprint(_bp_steward_role.bp)


# ── Local (LAN) passcode gate ── extracted to mc/blueprints/local_auth.py (1.1) ──
# Routes, helpers, and the gate body moved verbatim. wire() late-binds the
# _DATA_ROOT path + _is_cf_tunneled_request (re-homed onto _bp_remote at
# 1.7). The before_request handler stays registered on `app`
# here — same registration position as before, so hook order vs.
# _redirect_unlabeled_cf_session is unchanged — with its body in the module.
from mc.blueprints import local_auth as _bp_local_auth  # noqa: E402

_bp_local_auth.wire(
    local_auth_path=_DATA_ROOT / 'data' / 'local_auth.json',
    is_cf_tunneled_request=_bp_remote._is_cf_tunneled_request,
)
app.register_blueprint(_bp_local_auth.bp)


# Host / Origin allowlist (mc/host_guard.py). Registered BEFORE the passcode
# gate on purpose: the gate exempts loopback, so the allowlist has to run first
# to see requests the gate would wave through. Hook order = registration order.
from mc import host_guard as _host_guard  # noqa: E402

_host_guard.wire(get_remote_provider_fn=_bp_remote._get_remote_provider)


@app.before_request
def _host_origin_guard():
    return _host_guard.check_request()


@app.before_request
def _local_auth_gate():
    return _bp_local_auth.local_auth_gate()


@app.before_request
def _redirect_unlabeled_cf_session():
    return _bp_remote.redirect_unlabeled_cf_session()


@app.before_request
def _serve_dashboard_asset():
    if request.endpoint == 'static' and request.view_args:
        return dashboard_assets.serve_content_asset(
            Path(STATIC_DIR), request.view_args['filename'], request.args.get('v', ''),
        )
    return None


from mc.blueprints.project_write_gates import install_project_write_gates  # noqa: E402
install_project_write_gates(app, _bp_projects.bp.name)


# ── System + restart + update endpoints ── extracted to
# mc/blueprints/system_routes.py (1.6), including the update-check daemon
# loop (started below at startup, unchanged position) and the status cache.
# _LAST_SYSTEM_STATUS/_LAST_RESTART_TIME live in mc/state.py; the two
# stream-reader touch points write state._LAST_SYSTEM_STATUS directly.
from mc.blueprints import system_routes as _bp_system  # noqa: E402

_bp_system.wire(load_project_fn=_bp_projects.load_project,
                load_projects_fn=_bp_projects.load_projects,
                data_dir=DATA_DIR, data_root=_DATA_ROOT, app_dir=_APP_DIR,
                popen_flags=_POPEN_FLAGS, startupinfo=_STARTUPINFO,
                backfill_token_telemetry_fn=_backfill_token_telemetry,
                is_cf_tunneled_request_fn=_bp_remote._is_cf_tunneled_request,
                kill_pid_fn=_bp_agent._kill_pid,
                kill_proc_background_fn=_bp_agent._kill_proc_background,
                pid_is_alive_fn=_bp_agent._pid_is_alive,
                resolve_claude_fn=_bp_agent._resolve_claude,
                stop_session_fn=_bp_agent._stop_session,
                get_manager_fn=_bp_agent.get_manager,
                get_manager_for_session_fn=_bp_agent.get_manager_for_session,
)
app.register_blueprint(_bp_system.bp)

from mc.blueprints import cli_update_routes as _bp_cli_update  # noqa: E402
app.register_blueprint(_bp_cli_update.bp)
from mc.blueprints import api_credits_routes as _bp_api_credits  # noqa: E402
_bp_api_credits.wire(_DATA_ROOT / 'data')
app.register_blueprint(_bp_api_credits.bp)
from mc.blueprints import codex_key_routes as _bp_codex_key  # noqa: E402
_bp_codex_key.wire(_DATA_ROOT / 'data')
app.register_blueprint(_bp_codex_key.bp)
# Inbound shim: startup starts the update-check daemon (re-homes at 1.13).
# The _capture_system_init shim re-homed at 1.12: the stream readers moved to
# agent_routes, which cross-imports it directly; no server.py caller remains.
_update_check_loop = _bp_system._update_check_loop
# MC-991 Phase 2: server-side orphan CLI process sweep daemon (mc/process_sweep.py).
_process_sweep_loop = _bp_system._process_sweep_loop
# MC-1025: built-in daily agent-CLI update daemon (mc/cli_update.py).
_cli_update_loop = _bp_system._cli_update_loop
# MC-998 phase 4: Usage Breakdown allowance sampler + 90-day retention prune
# (docs/USAGE_BREAKDOWN_SPEC.md "Sampling and durable facts").
_usage_breakdown_sample_loop = _bp_system._usage_breakdown_sample_loop
_usage_breakdown_prune_loop = _bp_system._usage_breakdown_prune_loop
# dac7c0e5: background calls and unexplained vendor use (mc/run_ledger_report.py).
from mc import run_ledger_report as _run_ledger_report  # noqa: E402
from mc.blueprints import run_ledger_routes as _bp_run_ledger  # noqa: E402
app.register_blueprint(_bp_run_ledger.create_blueprint(_DATA_ROOT))

# ── Per-vendor allowance state (VENDOR_AGNOSTIC_PROGRAM.md §4) ──────────────
# Same sibling-file placement as SYSTEM_STATUS_PATH above: a file next to
# data/, never inside data/projects/ (DATA_DIR — load_projects() would treat
# it as a malformed project).
from mc import allowance_state as _allowance_state  # noqa: E402

_allowance_state.wire(_DATA_ROOT / 'data' / 'allowance_state.json')

from mc import limit_resume as _limit_resume  # noqa: E402
from mc import limit_resume_dispatch as _limit_resume_dispatch  # noqa: E402
_limit_resume.wire(_DATA_ROOT / 'data' / 'limit_resume.json')
app.register_blueprint(_limit_resume_dispatch.bp)

# ── Daily update-check ping (mc/update_ping.py) ─────────────────────────────
# State beside data/, never in data/projects/. version_fn reads the build
# identity without a git subprocess on the ping path being the only source:
# frozen builds ship build_info.json, source checkouts use `git describe`.
from mc import update_ping as _update_ping  # noqa: E402
from mc.blueprints import update_ping_routes as _bp_update_ping  # noqa: E402


def _update_ping_version() -> str:
    info = _bp_system._load_bundled_build_info(_APP_DIR)
    if info:
        return str(info.get('release_tag') or info.get('commit') or '')
    return _bp_system._git_version(_APP_DIR, 'HEAD').get('display', '')


_update_ping.wire(_DATA_ROOT / 'data' / 'update_ping_state.json',
                  config_fn=lambda: CONFIG, version_fn=_update_ping_version)
_bp_update_ping.wire(config_path=CONFIG_PATH)
app.register_blueprint(_bp_update_ping.bp)

# Daily copy of every project's memory directory (mc/memory_snapshot.py). The
# thread itself is started in the boot sequence below.
from mc import memory_snapshot as _memory_snapshot  # noqa: E402
_memory_snapshot.wire(config_fn=lambda: CONFIG, projects_fn=_bp_projects.load_projects,
                      memory_path_fn=memory._get_memory_path,
                      forbidden_roots=(_APP_DIR, DATA_DIR))

# ── Built-in agent-CLI update state (MC-1025) ───────────────────────────────
# Same placement rule as allowance_state: beside data/, never in data/projects/.
from mc import cli_update as _cli_update  # noqa: E402

_cli_update.wire(_DATA_ROOT / 'data' / 'cli_update_state.json')

# ── Terminal session endpoints ── extracted to
# mc/blueprints/terminal_routes.py (1.8): the 5 /api/terminal/* routes +
# /api/project/<id>/terminal/status, the reader/kill helpers, and the
# TTY-shim env wiring. wire() late-binds load_project (re-homed onto
# _bp_projects at 1.11), get_manager + _register_process/_unregister_process
# (dispatch family — re-homed onto _bp_agent at 1.12), the Popen platform
# consts, and the _APP_DIR-derived shim dir (the 1.7 wired-placeholder
# pattern).
from mc.blueprints import terminal_routes as _bp_terminal  # noqa: E402

_bp_terminal.wire(
    load_project_fn=_bp_projects.load_project,
    get_manager_fn=_bp_agent.get_manager,
    register_process_fn=_bp_agent._register_process,
    unregister_process_fn=_bp_agent._unregister_process,
    popen_flags=_POPEN_FLAGS,
    startupinfo=_STARTUPINFO,
    tty_shim_dir=str(_APP_DIR / 'mc_tty_shim'),
    is_cf_tunneled_request=_bp_remote._is_cf_tunneled_request,
)
app.register_blueprint(_bp_terminal.bp)
# Inbound shim: the atexit _cleanup_terminals hook kills terminal sessions —
# the call site stays; the global resolves at call time, after this binding
# exists. (delete_project moved to project_routes at 1.11 and imports
# _kill_terminal_session cross-blueprint instead.)
_kill_terminal_session = _bp_terminal._kill_terminal_session

# ── Browser pane (Part B) ── mc/blueprints/browser_routes.py: a headless
# Chromium driven over CDP, screencast-streamed into a Clayrune tab. Same
# late-wire shape as terminal (process-ledger + Popen consts). Optional/lazy:
# websocket-client + Chromium are resolved at call time, not import.
from mc.blueprints import browser_routes as _bp_browser  # noqa: E402

_bp_browser.wire(
    register_process_fn=_bp_agent._register_process,
    unregister_process_fn=_bp_agent._unregister_process,
    popen_flags=_POPEN_FLAGS,
    startupinfo=_STARTUPINFO,
    server_port=PORT,
    uploads_dir=UPLOADS_DIR,
    # MC-997 leaked-pane sweep: hard-kill fallback for a throwaway profile's
    # Chromium that didn't respond to Browser.close, by the exact PID's tree
    # (never by image name — the process-hygiene rule binds this sweep too).
    kill_pid_fn=_bp_agent._kill_pid,
    pid_alive_fn=_bp_agent._pid_is_alive,
)
app.register_blueprint(_bp_browser.bp)
from mc import browser_input_timing as _bp_browser_input_timing  # noqa: E402
app.register_blueprint(_bp_browser_input_timing.bp)
# Element picker for the pane (human-only; own module, reads via the same envelope).
from mc.blueprints import browser_pick_routes as _bp_browser_pick  # noqa: E402
app.register_blueprint(_bp_browser_pick.bp)
from mc.blueprints import browser_clipboard_routes as _bp_browser_clipboard  # noqa: E402
app.register_blueprint(_bp_browser_clipboard.bp)
from mc.blueprints import browser_screenshot_routes as _bp_browser_screenshot  # noqa: E402
app.register_blueprint(_bp_browser_screenshot.bp)
from mc.blueprints import browser_elements_routes as _bp_browser_elements  # noqa: E402
app.register_blueprint(_bp_browser_elements.bp)
from mc.blueprints import browser_act_routes as _bp_browser_act  # noqa: E402
app.register_blueprint(_bp_browser_act.bp)
# Agent reads of a saved profile: the human-only policy route + the laundered read-digest.
from mc.blueprints import browser_agent_read_routes as _bp_browser_agent_read  # noqa: E402
app.register_blueprint(_bp_browser_agent_read.bp)
from mc.blueprints import browser_agent_read_request_routes as _bp_browser_agent_read_req  # noqa: E402
app.register_blueprint(_bp_browser_agent_read_req.bp)
from mc.blueprints import browser_session_grant_routes as _bp_browser_session_grant  # noqa: E402
app.register_blueprint(_bp_browser_session_grant.bp)
from mc.blueprints import test_run_routes as _bp_test_runs  # noqa: E402
_bp_test_runs.wire(
    data_root=DATA_DIR.parent,
    load_project_fn=_bp_projects.load_project,
    load_agent_log_fn=_bp_agent._load_agent_log,
    session_cwd_fn=_bp_agent._session_cwd_for_reading,
    proc_identity_fn=_bp_agent._proc_identity,
)
app.register_blueprint(_bp_test_runs.bp)
# SF29: finish orphaned test runs as `lost` once at startup, off the boot path.
# The Floor read repeats it (throttled); nothing happens while the flag is off.
if CONFIG.get('test_run_progress_enabled') is True:
    from mc import test_run_lost_sweep as _test_run_lost_sweep  # noqa: E402
    _test_run_lost_sweep.start_startup_sweep(
        _bp_test_runs._storage, _bp_projects.load_projects, _bp_agent.agent_sessions)
# SF30: delete finished test runs past test_run_retention_days, once at startup
# off the boot path and then daily. Independent of the flag: whatever is on disk
# ages out whether or not the feature is currently on.
from mc import test_run_retention as _test_run_retention  # noqa: E402
from mc import documents_tab as _documents_tab  # noqa: E402
_test_run_retention.start(_bp_test_runs._storage)
from mc.blueprints.agent_mail_routes import create_blueprint as _mail_ingress_blueprint  # noqa: E402
app.register_blueprint(_mail_ingress_blueprint(DATA_DIR))
# Only the server process may sweep orphaned Chromium profile dirs: it is the
# only one whose browser_sessions actually says what is live. Deliberately NOT
# inside wire() — test harnesses call that too. See browser_routes.SWEEP_ENABLED.
_bp_browser.SWEEP_ENABLED = True
_kill_browser_session = _bp_browser._kill_browser_session
_pane_leak_sweep_loop = _bp_browser.pane_leak_sweep_loop

# ── AgentRuntime hook registration ──────────────────────────────────────────
# Wire ClaudeRuntime delegates back into server.py so external callers (future
# workstreams, tests) can use get_runtime('claude').dispatch() etc. and have
# them run the real claude path. Adapters bridge the SessionHandle API ↔
# server.py internal API (session_id + agent_sessions). Design §9.1 scope.


def _claude_health_check_hook():
    """Bridge: ClaudeRuntime.health_check() → server.py auth state."""
    from mc import cli_health_version
    from mc.agent_runtime import HealthStatus, AuthState
    import time as _t
    # A cli_not_found latched before the CLI was installed must not be
    # reported next to the version this same call finds (MC-959).
    _bp_agent._reconcile_claude_cli_not_found()
    with _claude_auth_lock:
        state = dict(_claude_auth_state)
    resolved = _resolve_claude()
    installed = bool(resolved != 'claude' or shutil.which('claude'))
    binary_path = Path(resolved) if installed else None
    version = None
    if installed:
        try:
            executable = shutil.which(resolved)
            version = cli_health_version.read_version([resolved, '--version'],
                                                      Path(executable) if executable else binary_path,
                                                      timeout=10, creationflags=_POPEN_FLAGS,
                                                      startupinfo=_STARTUPINFO)
        except Exception as e:
            _log(f"[providers] claude --version probe failed: {e}", flush=True)
    # Derive the pill status from the real keys. The old code read state['state']
    # — a key that never exists in _claude_auth_state (ok/reason/last_error_text/
    # detected_at/last_probe_at), so the pill was permanently "status unknown".
    # Honest mapping: a failure shows the reason; "ok" only after a verified
    # signal (a passing probe or a clean turn stamps last_probe_at) so a fresh,
    # never-checked boot reads "unknown" instead of falsely claiming signed-in.
    ok = state.get('ok')
    reason = state.get('reason')
    if ok is False:
        status = reason or 'invalid_api_key'
    elif ok is True and state.get('last_probe_at'):
        status = 'ok'
    else:
        status = 'unknown'
    return HealthStatus(
        installed=installed,
        binary_path=binary_path,
        version=version,
        auth_state=AuthState(
            status=status,
            method=None,
            last_checked=str(state.get('last_probe_at') or _t.time()),
            error_text=state.get('last_error_text') or reason,
        ),
        install_hint='npm install -g @anthropic-ai/claude-code',
    )


def _claude_dispatch_hook(**kwargs):
    """Bridge: ClaudeRuntime.dispatch(**kwargs) → _dispatch_agent_internal().

    Accepts the kwargs signature used by _dispatch_via_runtime() so that
    get_runtime('claude').dispatch() works for both external callers and
    internal sessions that want to target claude explicitly. Returns a
    SessionHandle wrapping the existing agent_sessions entry.
    """
    project_id = kwargs.get('project_id', '')
    task = kwargs.get('task', '')
    resume_id = kwargs.get('resume_id') or ''
    incognito = bool(kwargs.get('incognito', False))
    trigger_type = kwargs.get('trigger_type') or 'manual'
    trigger_id = kwargs.get('trigger_id') or ''
    mc_session_id = kwargs.get('mc_session_id') or ''

    # A caller that supplies a pre-registered session dict already decided the
    # working tree (Hivemind stamps `_agent_cwd`/`_worktree_isolated` on it).
    # Forward that decision; do not let dispatch isolate a second tree.
    supplied = kwargs.get('session_dict')
    supplied_cwd = (supplied or {}).get('_agent_cwd') or None

    # Preserve the full provider-neutral dispatch contract. Hivemind and
    # other runtime callers must not lose model, effort, context, lifecycle
    # callbacks or housekeeping metadata merely because Claude uses a server
    # hook behind its AgentRuntime adapter.
    session_id = _dispatch_agent_internal(
        project_id, task,
        resume_id=resume_id,
        incognito=incognito,
        trigger_type=trigger_type,
        trigger_id=trigger_id,
        reuse_session_id=mc_session_id,
        model_override=kwargs.get('model') or '',
        effort_override=kwargs.get('effort'),
        source=kwargs.get('source') or '',
        project_generation=kwargs.get('project_generation'),
        system_prompt_suffix=kwargs.get('system_prompt') or '',
        housekeeping=bool(kwargs.get('housekeeping', False)),
        runtime_callbacks=kwargs.get('callbacks') or {},
        session_metadata=kwargs.get('session_metadata') or {},
        session_dict_override=kwargs.get('session_dict'),
        max_turns_override=kwargs.get('max_turns'),
        agent_cwd_override=supplied_cwd,
        isolated_override=bool((supplied or {}).get('_worktree_isolated')),
        prepared_context=kwargs.get('prepared_context'),
        # The seam's mode='A' is a request for a one-task process that exits
        # (R45); the Hivemind orchestrator's exit hook depends on it.
        force_mode_a=(kwargs.get('mode') == 'A'),
    )
    session = agent_sessions.get(session_id, {})
    p = load_project(project_id) or {}

    return _agent_runtime.SessionHandle(
        mc_session_id=session_id,
        provider='claude',
        mode=session.get('mode', 'A'),
        project_path=p.get('project_path', kwargs.get('project_path', '')),
        project_id=project_id,
        session_dict=session,
        started_at=session.get('started_at', ''),
        capabilities=_agent_runtime.get_runtime('claude').capabilities(),
    )


def _claude_followup_hook(handle, message, attachments=None):
    """Bridge: ClaudeRuntime.write_followup(handle, message) → followup logic.

    Looks up the existing session and writes the message via the standard
    stdin path (Mode B) or queues a new process (Mode A).
    """
    session_id = handle.mc_session_id
    project_id = handle.project_id
    existing = agent_sessions.get(session_id)
    if not existing:
        raise RuntimeError(f"_claude_followup_hook: session {session_id!r} not found")

    p = load_project(project_id) or {}
    pp = handle.project_path or p.get('project_path', '')

    if existing.get('mode') == 'B' and existing.get('process_alive'):
        proc = existing.get('proc')
        if proc and proc.poll() is None:
            stdin_msg = json.dumps({
                "type": "user",
                "message": {"role": "user", "content": message}
            }) + '\n'
            lock = existing.get('stdin_lock')
            if lock:
                with lock:
                    proc.stdin.write(stdin_msg)
                    proc.stdin.flush()
            else:
                proc.stdin.write(stdin_msg)
                proc.stdin.flush()
            return
    # Fall through: spawn new claude process (Mode A or dead Mode B)
    claude_sid = existing.get('claude_session_id')
    resume_flags = ['-r', claude_sid] if claude_sid else ['--continue']
    cmd = [_resolve_claude(), *resume_flags, '-p', message, *_build_claude_flags(p)]
    try:
        cmd = _launch_marker.launch_cmd(cmd, existing.get('trigger_type'), pp, session=existing, project=p)
        proc = _run_ledger_chat.starting(handle.mc_session_id, 'claude', lambda: subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, cwd=pp,
            text=True, encoding='utf-8', errors='replace',
            env=_launch_marker.launch_env(existing.get('trigger_type')),
            creationflags=_POPEN_FLAGS, startupinfo=_STARTUPINFO, **POPEN_NEW_SESSION,
        ))
        existing['proc'] = proc
        existing['status'] = 'running'
        existing['last_status_change_time'] = _time.time()
        threading.Thread(target=_read_agent_stream, args=(proc, existing), daemon=True).start()
    except Exception as e:
        existing['log_lines'].append(f'[hook followup failed: {e}]')
        existing['status'] = 'error'
        existing['last_status_change_time'] = _time.time()


def _claude_interrupt_hook(handle):
    """Bridge: ClaudeRuntime.interrupt(handle) → kill the claude process."""
    session = agent_sessions.get(handle.mc_session_id)
    if not session:
        return
    proc = session.get('proc')
    session['status'] = 'stopped'
    session['last_status_change_time'] = _time.time()
    session['process_alive'] = False
    if proc:
        try:
            if proc.poll() is None:
                _kill_pid(proc.pid, tree=True)
                proc.kill()
            _unregister_process(proc.pid)
        except Exception as exc:
            _log(f'[runtime:claude] stop hook process cleanup failed: {exc}')
    session['log_lines'].append('[interrupted via runtime hook]')


def _claude_stop_hook(handle):
    """Bridge: ClaudeRuntime.stop(handle) → graceful stop (same as interrupt for claude)."""
    _claude_interrupt_hook(handle)


def _register_claude_runtime_hooks():
    """Wire ClaudeRuntime delegates to server.py implementations. Called at startup."""
    _agent_runtime.register_claude_hooks(
        resolve_binary=_resolve_claude,
        health_check=_claude_health_check_hook,
        dispatch=_claude_dispatch_hook,
        followup=_claude_followup_hook,
        stop=_claude_stop_hook,
        interrupt=_claude_interrupt_hook,
        oneshot=lambda **kw: _agent_runtime.OneshotResult(text=_scribe_call(
            kw.get('model', 'haiku'),
            kw.get('prompt', ''),
            kw.get('stdin_text', '') or '',
        )) if kw.get('prompt') else None,
    )
    # MC Tool Protocol side effects that need server-side logic — wires
    # emulated mc:todo to the same backlog sync Claude's native TodoWrite uses.
    _agent_runtime.register_mc_tool_hooks(sync_todos=_sync_todowrite_to_backlog)


def _loopback_only():
    """MC_BIND_LOOPBACK=1: listen on loopback only. Opt-in, for disposable test
    instances (tools/provider-live) that must not be reachable from the LAN.
    Unset/0 keeps the default all-interfaces bind that LAN, mobile-pairing and
    tunnel clients depend on."""
    return os.environ.get('MC_BIND_LOOPBACK', '').strip().lower() in ('1', 'true', 'yes', 'on')


def _bind_host_v4():
    return '127.0.0.1' if _loopback_only() else '0.0.0.0'


def _shared_bind():
    """MC_ALLOW_PORT_CONFLICT=1 also restores the shared (SO_REUSEADDR) bind on
    Windows. Without it the listener is exclusive, so a second instance cannot
    bind and exits through the "already in use" banner. Both instances need the
    flag to coexist -- an exclusive first one refuses the second regardless."""
    return os.environ.get('MC_ALLOW_PORT_CONFLICT') == '1'


def _exit_port_in_use(err):
    """The listening bind was refused: the port belongs to someone else. The
    check-then-bind guards in front of this (autostart probe, start.bat,
    `_check_port_conflict`) cannot see an instance that bound after they ran, so
    this is the guard that cannot be raced. Name the holder with the same banner
    the startup check prints, then exit 2."""
    _log(f"[serve] {err}", flush=True)
    _check_port_conflict()
    sys.exit(2)


def _reserve_listeners(port, loopback_only=None):
    """Bind the exclusive listening socket(s) NOW, before boot() (MC-1060).

    `loopback_only`: None follows MC_BIND_LOOPBACK; app.py (the desktop launcher,
    which has always served on 127.0.0.1 only) passes True.

    The bind is the one single-instance check that cannot be raced, so it runs
    first. Run after boot, the loser of a boot race had already reconciled the
    agent log, adopted or marked stale the winner's runs, delivered callbacks
    and rewritten guardrail hooks before its own bind failed. A PortInUse exits
    here, before any boot phase has started. Modes (dual-stack, loopback-only,
    shared) and the bounded restart retry live in mc/listen_socket.py.

    Consumes MC_RESTART_FROM_PID (the marker `_check_port_conflict` used to pop
    -- boot() skips that check now): a restart waits for the parent to release
    the port instead of failing on the first answer, and the marker must not
    leak into agents and test runs this server spawns.
    """
    from mc import listen_socket
    restart_parent = os.environ.pop('MC_RESTART_FROM_PID', '')
    if restart_parent:
        _log(f"[serve] restart from PID {restart_parent}: waiting up to "
             f"{listen_socket.RETRY_WINDOW_S:.0f}s for it to release port {port}.", flush=True)
    try:
        return listen_socket.reserve(port, loopback_only=_loopback_only() if loopback_only is None else loopback_only,
                                     shared=_shared_bind(),
                                     wait_for_holder=bool(restart_parent), log=_log)
    except listen_socket.PortInUse as e:
        _log(f"[serve] port {port} is held by another process ({e.strerror}); exiting "
             f"before any startup phase has run.", flush=True)
        _exit_port_in_use(e)


def _serve_reserved(reserved):
    """Serve the app from sockets `_reserve_listeners` already bound."""
    reserved.serve(app, log=_log)


def _boot_phase(label, fn):
    """Run one startup phase, logging how long it took.

    Everything between process start and `_serve_reserved` is dead air for the
    user — the browser is sitting on the "Restarting…" overlay. Without per-phase
    timings a slow boot is indistinguishable from a slow page, so a "the app took
    two minutes to come back" report has nowhere to land. Exceptions are logged
    and swallowed: no single phase may take the server down with it.
    """
    t0 = _time.time()
    try:
        fn()
    except Exception as e:
        _log(f"[boot] {label} FAILED after {_time.time() - t0:.2f}s: {e}")
        return
    dt = _time.time() - t0
    # Only the slow ones — a clean boot shouldn't spam 15 near-zero lines.
    if dt >= 0.25:
        _log(f"[boot] {label}: {dt:.2f}s")


# Set by boot(); read by the ready-to-serve log line and _boot_phase.
_BOOT_T0 = 0.0


def boot(check_port=True):
    """Run every startup subsystem, then return. Does NOT serve.

    Extracted from the `__main__` block (2026-09-02) because there are TWO
    entry points and only one of them was running any of this. `app.py` (the
    desktop/pywebview launcher, and the thing build-macos.spec freezes) did
    `from server import app, _start_scheduler` — a name that has never existed
    at server.py's top level, since the scheduler moved into
    mc/blueprints/scheduler_routes.py. That ImportError killed app.py's Flask
    thread outright, so the frozen desktop app served nothing; and even had the
    import worked, app.py would still have started ONLY the scheduler — no
    guardian, no worktree gc, no stray reaping, no builtin skills/MCPs, no
    auth probe.

    Anything added here is automatically shared by both entry points. Keep it
    that way: do not add startup work directly to `__main__`.

    check_port: the connect-probe guard (MC-908). `__main__` passes False
    because it has already bound the port (`_reserve_listeners`) and the probe
    would see its own listening socket as a rival. app.py passes False for the
    same reason: it also reserves the port first (MC-1179 S2).
    """
    global _BOOT_T0
    _BOOT_T0 = _time.time()
    # start.sh runs `python server.py` directly and never went through
    # app.py's PATH augmentation, so a CLI under ~/.nvm (or ~/.npm-global,
    # ~/.local/bin) stayed cli_not_found. Shared with app.py via mc.unix_path.
    from mc.unix_path import augment_unix_path
    augment_unix_path()
    _register_claude_runtime_hooks()
    if check_port:
        _boot_phase('port-conflict wait', _check_port_conflict)
    # MC-1213: bound whichever file(s) under data/logs stdout/stderr already
    # are: clayrune.log (restart child, start.bat) or the two
    # clayrune-autostart-server*.log files (tools/clayrune-autostart.ps1). After
    # the port check/bind, so a second instance that is about to exit never
    # takes a file over; a no-op when they are not files in that directory.
    from mc import server_log_rotation as _server_log_rotation
    _server_log_rotation.install_std_logs(DATA_DIR.parent / 'logs')
    from mc import project_colors
    _boot_phase('project color backfill', lambda: project_colors.backfill(load_projects))
    _boot_phase('project ledger restart', lambda: _project_ledger_git.observe_restart(load_projects()))
    # MC-979/MC-981: mint the per-boot /api/secrets/exec token NOW, not lazily
    # on first request — a locked-vault CLI's with-secret.py fallback reads
    # this file to build its very first request to that route, so the file
    # must already exist before that request can be sent, not get created by
    # handling it. Belongs in boot(), not module scope (see the comment where
    # secrets_routes.bp is registered above) — a bare `import server` must
    # never mint a token, only an actual server starting up may.
    #
    # MUST run AFTER the port-conflict check above: `_check_port_conflict`
    # calls `sys.exit(2)` when another live MC already holds the port, and a
    # losing second instance must never get this far — minting here first
    # would overwrite the WINNING instance's on-disk token with one only the
    # loser (about to exit) holds in memory, the exact cross-process token
    # mismatch MC-981 exists to prevent, just triggered by a losing instance
    # instead of a bare import. `check_port=False` (app.py) is fine running
    # this immediately: that caller already did its own single-instance
    # handling before ever calling boot().
    #
    # Keyed by this server's PORT: ~/.clayrune is shared by every MC on the
    # box, so a second boot on another port must not overwrite this one's file.
    _secrets_store_boot.ensure_exec_token(PORT)
    _vault_restart_handover.consume_inherited_key()
    # Both operations can persist state. Run them only after the instance
    # owns the port and before scheduler/adoption reads the restored state.
    _boot_phase('sole provider default',
                lambda: _agent_runtime.maybe_set_sole_provider_default(CONFIG, CONFIG_PATH))
    _boot_phase('restore deferred waits', lambda: _limit_resume_dispatch.restore_waits(_bp_agent))
    # Reap child process trees orphaned by a prior MC instance that exited
    # (restart/crash) without killing them. Reads the PID ledger the prior
    # instance persisted; identity-guarded so it can't friendly-fire. Must run
    # before any subsystem spawns its own children. [leak fix 2026-06-03]
    #
    # MC-1150 P4 (flag-gated; both phases return at once with it off): shim-run
    # agents that survived the restart are CLAIMED before the reaper, so it
    # leaves their pids alone, and STARTED after it, so registering them does not
    # overwrite the prior instance's PID ledger before the reaper has read it.
    from mc import agent_shim_adopt as _agent_shim_adopt
    _boot_phase('claim surviving agents', _agent_shim_adopt.claim_all)
    _boot_phase('reap prior strays', lambda: process_ledger._reap_prior_instance_strays(
        protected=_agent_shim_adopt.protected_pids()))
    _boot_phase('adopt surviving agents', _agent_shim_adopt.start_all)
    from mc import claude_account_connectors
    claude_account_connectors.catalogue()
    # After the reaper (it ends key-billed Codex runs a dead server left) and
    # before the scheduler: book what those runs spent.
    _boot_phase('settle Codex API key runs', _bp_codex_key.start_up)
    # Unit 15A: a Desk store that predates Autopilot gets a dated copy and one
    # record that its campaigns carried over with Autopilot off. Changes nothing
    # else; once per store. Before the scheduler and the Desk tick start.
    from mc import desk_autopilot_carry_over as _desk_carry_over
    _boot_phase('desk autopilot carry-over', _desk_carry_over.run)
    from mc import stale_code as _stale_code
    _boot_phase('record boot commit', lambda: _stale_code.capture(
        _APP_DIR, git=_bp_system._git, load_project=_bp_projects.load_project))
    from mc import health_watch as _health_watch
    from mc import steward_role_model as _role_model
    _boot_phase('health checks', lambda: _health_watch.start(
        state_path=DATA_DIR.parent / 'health_alarms.json', push=_bp_push_mobile,
        scheduler=_bp_sched, load_agent_log=_bp_agent._load_agent_log,
        config=CONFIG, is_role=_role_model.is_role,
        load_project=_bp_projects.load_project, load_projects=_bp_projects.load_projects,
        git=_proj_sync.git_run, data_dir=DATA_DIR.parent))
    _bp_sched._start_scheduler()
    _desk_project_media.start()
    _agent_runtime.start_session_row_store()  # MC-1263: list rows survive a restart
    _documents_tab.start(refresh=_bp_agent.warm_documents,  # Documents lists stay warm
                         load_project=_bp_projects.load_project,
                         load_projects=_bp_projects.load_projects)
    _start_hivemind_orchestrator()
    _bp_coord.start_coordination_loop()  # cross-agent coordination daemon (9518ec62)
    _boot_phase('worktree gc snapshot', _worktree_gc_snapshot_on_startup)  # gc'd in background
    # Per-launch MCP settings files a killed server left behind (they can hold a
    # server's token). Lists processes first, so it never delays serving.
    threading.Thread(target=_mcp_launch_sweep.sweep, daemon=True, name='mcp-launch-sweep').start()
    _start_session_guardian()
    # Install built-in skills bundled with MC into ~/.claude/skills/.
    # Checksum-aware: user edits to managed skills are preserved.
    _boot_phase('install builtin skills', _install_builtin_skills)
    # Install/backfill built-in MCP servers (filesystem per-project,
    # sequential-thinking global). Same checksum-preservation pattern.
    _boot_phase('install builtin MCPs', _install_builtin_mcps)
    # Install the built-in agent characters (Claydo) into ~/.claude/agents/.
    # Same checksum-preservation pattern; never overwrites a user's own
    # character of the same name.
    _boot_phase('install builtin characters', _bp_characters._install_builtin_characters)
    # Sweep stale Git-import staging dirs (>24h old) so they don't accumulate.
    try:
        n = _skills.cleanup_stale_staging(max_age_hours=24)
        if n:
            _log(f"[skills] cleaned {n} stale staging dir(s)")
    except Exception as e:
        _log(f"[skills] staging cleanup failed: {e}")
    # Ensure the global incognito pseudo-project exists so it shows up in
    # /api/projects without the FE needing a first-touch bootstrap.
    _boot_phase('incognito bootstrap', _ensure_incognito_project)
    # First-boot onboarding project (marker-gated): skipping the tour used to
    # mean a fresh install had zero projects. Swallows internally; never blocks
    # startup.
    _boot_phase('onboarding seed', _bp_guide.seed_onboarding_on_startup)
    # MC-990: reserved Ideas workspace for projectless Brainstorm sessions
    # started from Claydo (docs/BRAINSTORM_HANDOFF_SPEC.md §1). App
    # infrastructure, never agent- or Brainstorm-provisioned. Swallows
    # internally; never blocks startup.
    _boot_phase('ideas workspace seed', _bp_guide.seed_ideas_workspace_on_startup)
    # First-run Claude auth gate: actively probe auth once at startup (background,
    # best-effort) so _claude_auth_state reflects reality BEFORE the user dispatches.
    # The state defaults optimistically to ok:True and is only flipped by a failing
    # run — so a fresh, never-authenticated install would show NO sign-in banner
    # until the first dispatch fails at runtime (the exact mid-use error we saw on
    # the clean-VM test). Probing here surfaces the "sign in" CTA up front instead.
    try:
        threading.Thread(target=_bp_agent._run_claude_auth_probe,
                         name='startup-claude-auth-probe', daemon=True).start()
    except Exception as e:
        _log(f"[auth] startup probe launch failed: {e}")
    # Reconcile pending agent_log rows: any 'in_progress' entry leftover from a
    # session that was killed by the previous shutdown is by definition orphaned
    # (no live sessions exist yet at startup). Flip those to 'interrupted' so
    # they don't show as forever-running in the Agent Log / Runs panels.
    # Cheap, synchronous; runs before backfill so the two helpers don't race.
    _boot_phase('reconcile pending agent_log', _reconcile_pending_agent_log_entries)
    # Durable child-completion outbox/inbox reconciliation. Starts after the
    # agent-log sweep and never launches a child; stale work is only retried as
    # delivery/parent processing with bounded leases.
    _boot_phase('delegation delivery', _bp_agent.start_delegation_delivery)
    # MC-1150 P4: a completion the previous server owed when it died (a pending
    # record in a shim checkpoint) is run again here: after the reconcile and the
    # delivery store it needs, before the workflow adoption that would otherwise
    # read its half-finished agent_log row as an interrupted run.
    from mc import agent_shim_completion as _agent_shim_completion
    _boot_phase('replay pending completions', _agent_shim_completion.replay_pending)
    # Tell each parent that the restart cut off an agent it dispatched. After the
    # replay: a child whose result survived on disk reports that instead.
    _boot_phase('restart interrupt notices', _restart_notice.deliver)
    # The same for a chat whose own background job the restart cut off.
    _boot_phase('job restart notices', _job_restart_notice.deliver)
    # Skills that decode and run hidden code (MC-1294): own thread, never blocks.
    from mc import skill_watch as _skill_watch
    _boot_phase('skill watch', lambda: _skill_watch.start(load_projects))
    # Workflow run restart adoption (MC-871 spec §Q5, fail-closed): a run whose
    # current step was 'running' when the server went down is checked against
    # the agent_log just reconciled above; confirmed-complete children advance
    # normally, everything else is marked 'interrupted' rather than silently
    # re-dispatched (an agent step may have had side effects). Must run AFTER
    # the reconcile phase so an orphaned 'in_progress' row has already been
    # flipped to 'interrupted' and can't be misread as still running.
    _boot_phase('workflow run adoption', _bp_workflows.adopt_on_startup)
    # Backfill agent_log from Claude transcripts: makes mid-flight sessions that
    # never finalized (server killed before stream reader's finally) visible in
    # the Agent Log tab. Runs once, in the background, so app.run() isn't blocked.
    # Roll back: set agent_log_backfill_enabled = false in data/config.json.
    threading.Thread(target=_startup_memory_maintenance, daemon=True).start()
    # Add-ons: clear install staging, re-hash installed binaries (off the boot
    # path: hashing a ~200 MB ffmpeg is not free), fail orphaned installs.
    from mc.addons import service as _addons_service
    threading.Thread(target=lambda: _boot_phase('add-on startup sweep', _addons_service.startup),
                     daemon=True, name='addons-startup').start()
    # One-shot: transition orphaned 'active' hiveminds to 'stale'. Cheap, runs
    # synchronously before app.run().
    _boot_phase('hivemind stale reconcile', _hm_reconcile_stale_on_startup)
    # Auto-cleanup unnamed CF Access sessions (per-session revoke, strict mode).
    # Roll back: set auto_revoke_unnamed_sessions=false in data/config.json.
    threading.Thread(target=_session_label_enforcer_loop, daemon=True).start()
    # Remote access: start the tunnel of an already enrolled device. Only an
    # actual server does this; loading mc_remote starts nothing. Returns at
    # once (own thread). Off switch: MC_REMOTE_ENABLED=0.
    _boot_phase('remote connector', lambda: _bp_remote.start_remote_connector(PORT))
    # Enrollment-liveness watchdog: notices when the device-enrollment
    # identity disappears from the OS keystore (2026-09-08 KB5124008 vault
    # wipe). Deliberately outside the tunnel supervisor — see
    # remote_routes._enrollment_liveness_loop's docstring for why that
    # matters. Runs even with no provider installed / never enrolled.
    threading.Thread(target=_enrollment_liveness_loop, daemon=True).start()
    # Cloud Run cold-start mitigation: hit /v1/health on startup so the user's
    # first interaction (Enable / Resume / Disconnect) hits a warm CP instance.
    # Cheap; idempotent; safe even if remote-access provider is absent.
    threading.Thread(target=_warmup_control_plane, daemon=True).start()
    # Background update-check: fetches origin every 6h, caches behind-count.
    # Lets the dashboard show a passive "update available" badge without
    # firing a 12s git operation on every page load. Frontend polls
    # /api/system/update/cached.
    threading.Thread(target=_update_check_loop, daemon=True, name='update-check').start()
    # MC-991 Phase 2: orphan agent-CLI process sweep (mc/process_sweep.py).
    # Off switch is config 'process_sweep_enabled' (default True), checked
    # inside the loop body itself, not here — so flipping it takes effect on
    # the next tick without a restart.
    threading.Thread(target=_process_sweep_loop, daemon=True, name='process-sweep').start()
    # MC-1025: daily agent-CLI update, every install. Off switch is config
    # 'cli_auto_update_enabled' (default True), read inside the pass itself, so
    # flipping it takes effect on the next hourly tick without a restart.
    threading.Thread(target=_cli_update_loop, daemon=True, name='cli-update').start()
    # Daily update-check ping (mc/update_ping.py). Every gate (env off, the
    # Settings toggle, disclosure shown, 24h) is read inside maybe_ping itself.
    _update_ping.start()
    # MC-997: leaked pane-Chromium sweep (mc/blueprints/browser_routes.py).
    # Off switch is config 'browser_pane_leak_sweep_enabled' (default True),
    # checked inside the sweep itself, not here — same "flip takes effect on
    # the next tick" shape as process-sweep above.
    threading.Thread(target=_pane_leak_sweep_loop, daemon=True, name='pane-leak-sweep').start()
    # Scheduled auto-backup daemon (MC-983, BACKUP_EXPORT_SPEC.md §7 Phase 4):
    # hourly tick, runs a full backup if overdue per config 'backup_schedule'.
    # Off by default (unset config == 'off', loop no-ops every tick).
    threading.Thread(target=_bp_backup._backup_schedule_loop, daemon=True, name='backup-schedule').start()
    # Daily memory-directory copy (mc/memory_snapshot.py): hourly tick, one
    # snapshot per project per day, newest memory_snapshot_keep kept. Off
    # switch is config 'memory_snapshot_enabled' (default True), read inside
    # every pass, so flipping it takes effect on the next tick.
    _memory_snapshot.start()
    # MC-998 phase 4: Usage Breakdown allowance sampler (samples immediately
    # at startup, then on the spec's 60s-active/5min-idle cadence) + its
    # separate daily 90-day-retention prune. No off switch -- both loops are
    # cheap (shared 60s vendor caches, local sqlite) and the whole feature is
    # additive/read-only from the rest of the app's point of view.
    _run_ledger_report.start(_DATA_ROOT)     # before the first sample: this process owns the ledger
    threading.Thread(target=_usage_breakdown_sample_loop, daemon=True, name='usage-breakdown-sample').start()
    threading.Thread(target=_usage_breakdown_prune_loop, daemon=True, name='usage-breakdown-prune').start()
    # Secrets vault idle-lock sweeper (MC-949 follow-up): clears the unwrapped
    # master key from memory after vault_idle_lock_minutes even if nothing
    # reads it in the meantime — the lazy check in load_master_key() only
    # fires on a read. Server-process-only, same posture as
    # browser_routes.SWEEP_ENABLED; a test importing mc.secrets_store never
    # gets this thread as a side effect. Roll back: delete this line.
    from mc import secrets_store as _secrets_store
    _secrets_store.start_idle_lock_sweeper()
    # The Desk publish tick (MC-1021 R1-W S7): sends versions a human approved,
    # once their time comes, after the ordered checks in mc/desk_tick.py. Server
    # process only; a test importing mc.desk_tick starts nothing. Refuses to
    # start unless the store and receipts paths are wired. `desk_tick_enabled`
    # is read before every pass (a kill switch, not a dry run: there is none).
    # Roll back: delete this block.
    try:
        from mc import desk_tick as _desk_tick
        _desk_tick.start(enabled=lambda: bool(CONFIG.get('desk_tick_enabled', True)))
    except Exception as e:
        _log(f"[desk_tick] not started: {e}")
    # Keep-awake reconciler: prevents automatic system sleep while Clayrune runs,
    # independently of agent activity. Off by default
    # (keep_awake_enabled); the reconciler reads the flag live so the toggle
    # needs no restart. Roll back: delete this block + mc/wake_lock.py.
    try:
        from mc import wake_lock as _wake_lock
        _wake_lock.start(
            is_enabled=lambda: bool(CONFIG.get('keep_awake_enabled', False)),
            interval_s=int(CONFIG.get('keep_awake_poll_s', 20)),
        )
    except Exception as e:
        _log(f"[wake-lock] not started: {e}")
    # Agent mail (MC-1166 7d-1): installs the read-only question-ownership reader
    # (reads only; works with every mail flag off) and starts the recovery
    # supervisor ONLY if agent_mail_supervisor_enabled is true (default off).
    # Roll back: delete this block.
    try:
        from mc import agent_mail_supervisor as _mail_supervisor
        _mail_supervisor.start_default(app)
        atexit.register(_mail_supervisor.stop_default)
    except Exception as e:
        _log(f"[agent-mail] supervisor not started: {e}")
    # Offline question channel: picks up emailed answers to questions raised by
    # unattended runs and resumes the agent through the normal follow-up path.
    # Self-disabling — the poller no-ops when nothing is outstanding or no mail
    # credentials are configured. Roll back: question_channel=off.
    if str(CONFIG.get('question_channel', 'email')).lower() != 'off':
        try:
            from mc import question_channel as _qchan
            _qchan.start_poller(int(CONFIG.get('question_channel_poll_s', 120)))
        except Exception as e:
            _log(f"[question-channel] poller not started: {e}")
    _boot_phase('guardrail hooks', _install_guardrail_hooks_on_boot)
    _log(f"[boot] ready to serve after {_time.time() - _BOOT_T0:.2f}s")


def _install_guardrail_hooks_on_boot(clayrune_home: Optional[Path] = None) -> None:
    """Generate Clayrune's PER-LAUNCH guardrail hook files (W2 redesign,
    docs/VENDOR_AGNOSTIC_PROGRAM.md §3) under `~/.clayrune/hooks/` — never the
    vendor CLI's own global config. Only for a vendor whose CLI
    `health_check().installed` is true. `tools/guards/install_hooks.py` is a
    standalone script (not a package under mc/), loaded here by file path
    rather than moved — see that module's own docstring for the full
    per-vendor injection design (flag/env var per vendor, verified additive
    for Claude/Gemini/Qwen) and mc/guardrail_hooks.py for the generated file
    locations every dispatch path reads at launch time.

    `_APP_DIR` (this file's own `_resolve_dirs()`) and `sys.executable` are
    passed explicitly rather than left to the installer's own defaults:
    those defaults resolve relative to install_hooks.py's OWN location and
    THIS process's own interpreter, which is correct when a human runs the
    script by hand from a permanent checkout, but would bake a throwaway
    worktree path if this ever ran from one. Unlike the superseded
    global-config design, a broken path here just means the generated file
    is wrong — dispatch paths check `guardrail_hooks.launch_file_if_exists`
    and add no flag at all when generation hasn't produced a usable file, so
    this never turns into every shell call failing closed. Best-effort: one
    vendor's generation failure (e.g. a malformed real ~/.codex/hooks.json
    for the codex merge) must not block boot; `generate_for_boot` already
    isolates that per vendor, this is a second layer for the loader itself.

    INSTANCE ISOLATION (added 2026-09-18): when `clayrune_home` is left at
    its default (None) AND `MC_DATA_DIR` is set, this resolves to
    `<MC_DATA_DIR>/.clayrune` instead of the real `~/.clayrune`. A second
    server.py pointed at its own MC_DATA_DIR (exactly what
    tests/conftest.py's `tmp_data_dir` fixture does, and what a manually
    spun-up second instance does) used to regenerate the REAL
    `~/.clayrune/hooks/{claude,gemini,qwen}-settings.json` on every boot —
    once, that clobbered the LIVE server's guard with a path pointed at a
    temp dir that was later deleted, which would have blocked every agent's
    shell command. The one production call site (`boot()`, see
    tests/test_guardrail_hooks_boot.py) still passes no override at all —
    the default (None) is resolved by `mc.guardrail_hooks.clayrune_home()`,
    NOT here: the readers call that same function, and resolving it on the
    write side only (as this function did until 2026-09-19) wrote the file
    under MC_DATA_DIR while every launch looked under ~/.clayrune and went
    out unguarded. One rule, one place.
    """
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'clayrune_install_hooks', _APP_DIR / 'tools' / 'guards' / 'install_hooks.py')
        if spec is None or spec.loader is None:
            raise ImportError('could not load tools/guards/install_hooks.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        installed = [name for name in mod.VENDOR_CONFIGS
                     if _agent_runtime.get_runtime(name).health_check().installed]
        # Frozen build (MC-975 follow-up, 2026-09-25): `_APP_DIR/mc/process_guard.py`
        # and `sys.executable` name real files/interpreters only in a source
        # checkout. In a PyInstaller build sys.executable IS the app binary and
        # process_guard.py exists only as bundled bytecode, so passing them
        # explicitly here would skip hook_invocation_tokens's frozen branch
        # (it only fires when BOTH are left None) and generate a command
        # pointing at a script that doesn't exist. Passing None/None instead
        # lets it emit `<app> --clayrune-hook process-guard` (mc/hook_entry.py).
        frozen = getattr(sys, 'frozen', False)
        results = mod.generate_for_boot(
            clayrune_home=clayrune_home,
            guard_script=None if frozen else _APP_DIR / 'mc' / 'process_guard.py',
            python_exe=None if frozen else sys.executable,
            installed_vendors=installed,
        )
        for r in results:
            if r.get('error'):
                _log(f"[guardrail-hooks] {r['vendor']}: not generated ({r['error']})")
            elif r.get('changed'):
                _log(f"[guardrail-hooks] {r['vendor']}: launch hook file written/updated at {r['path']}")
    except Exception as e:
        _log(f"[guardrail-hooks] startup generation failed: {e}")


if __name__ == '__main__':
    # Bind first (MC-1060): a second instance must exit before boot() touches
    # shared state. The bind replaces boot()'s connect-probe port check.
    _listeners = _reserve_listeners(PORT)
    boot(check_port=False)
    _log(f"Clayrune running at http://localhost:{PORT}")
    _serve_reserved(_listeners)
