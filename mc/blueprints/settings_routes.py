"""Settings / config / folder-browse family — blueprint 1.14 (the final
app-level API extraction; MODERNIZATION_PLAN.md mop-up).

Moved VERBATIM from server.py (app-to-bp route-decorator swap is the only edit
applied to the moved text, plus the documented `CONFIG` -> `state.CONFIG`
live-alias rewrite — the 1.7/1.10/1.11/memory precedent). 10 routes:

  * GET   /api/config                       (get_config)
  * PUT   /api/config                       (update_config)
  * GET   /api/browse/folders               (browse_folders)
  * POST  /api/browse/create_folder         (browse_create_folder)
  * GET   /api/settings/domains             (get_domains)
  * POST  /api/settings/domains/add         (add_domain)
  * PATCH /api/settings/domains/<domain_id> (update_domain)
  * DEL   /api/settings/domains/<domain_id> (delete_domain)
  * POST  /api/list-directory               (list_directory)
  * POST  /api/create-folder                (create_folder)

Plus the supporting constants/helpers used ONLY by these routes (re-derived by
AST free-name pass — the 1.13/memory method): DEFAULT_DOMAINS, _load_settings /
_save_settings (the settings.json store), _CONFIG_EDITABLE_KEYS and
_RESPAWN_TRIGGER_KEYS.

DELIBERATELY LEFT in server.py (entry-point / app-shell static, NOT API):
the `/` index, `/sw.js`, `/manifest.json`, `/assets/<filename>` serve routes,
and the env-gated MC_REMOTE_LOCAL_MOCK dev mock-CP routes (/v1/nonce,
/v1/attest, /api/_mock/connect) — those register on `app`.

WIRING (re-derived via AST + proven by ruff F821 + import + pytest): three
path/const slots arrive via wire() — CONFIG_PATH (update_config's persist
target; STAYS in server.py because _load_config reads it at module init),
PROJECTS_BASE (list-directory/create-folder default base; STAYS because
project_routes.wire() also passes it), and SETTINGS_PATH (the settings.json
store path; the 1.7 SESSION_LABELS_PATH wired-placeholder pattern — the
_DATA_ROOT const stays home). CONFIG is NOT wired — it is read (get_config /
browse_folders) AND mutated in-place + persisted (update_config) live via
state.CONFIG, which is the SAME dict object server.py binds at startup
(`_mc_state.CONFIG = CONFIG`). agent_sessions is imported from mc.state and
mutated in-place only (update_config's respawn-flag path: it sets
`_sess['_needs_respawn'] = True` on live Mode-B sessions — a dict-value write,
never a rebind). The respawn mechanism is therefore fully self-contained: no
extra fn slot is needed (the 1.6 _LAST_SYSTEM_STATUS-style "rebound global"
problem does not apply — nothing here rebinds CONFIG or agent_sessions, only
mutates them).

NO import cycle: imports leaf modules only (mc.state, mc.core, flask, stdlib).
"""
from contextlib import nullcontext
from pathlib import Path
import json

from mc import locations
from mc.ui_field_validation import validate_colors

from flask import Blueprint, abort, current_app, jsonify, request

from mc import provider_preferences
from mc import state
from mc import browser_agent_read, browser_operate, browser_operate_auth, browser_route_access
from mc import agent_shim_client, engine_tier_fallback, retry_budgets, retry_capabilities
from mc import quick_replies
from mc.characters import clean_avatar
from mc.atomic_json import write_json_atomic
from mc.core import _log
from mc.state import agent_sessions
from mc.unattended import is_unattended_caller
from mc.blueprints.secrets_routes import _require_human_passcode

bp = Blueprint('settings_routes', __name__)

# ── wired by server.py (see wire()) ──────────────────────────────────────────
# Path/const seams. CONFIG_PATH + PROJECTS_BASE STAY in server.py (other init /
# families read them); SETTINGS_PATH is the wired-placeholder (1.7 pattern).
CONFIG_PATH: Path = None  # type: ignore[assignment]
PROJECTS_BASE: Path = None  # type: ignore[assignment]
SETTINGS_PATH: Path = None  # type: ignore[assignment]


def wire(*, config_path, projects_base, settings_path):
    """Late-bind the three path/const seams. Called once by server.py before
    register_blueprint."""
    global CONFIG_PATH, PROJECTS_BASE, SETTINGS_PATH
    CONFIG_PATH = config_path
    PROJECTS_BASE = projects_base
    SETTINGS_PATH = settings_path


DEFAULT_DOMAINS = [
    {'id': 'general', 'label': 'General', 'color': 'var(--text-dim)', 'bg': 'var(--surface3)'},
    {'id': 'trading', 'label': 'Trading', 'color': 'var(--accent)', 'bg': 'var(--accent-dim)'},
    {'id': 'infra', 'label': 'Infra', 'color': 'var(--purple-text)', 'bg': 'var(--purple-dim)'},
    {'id': 'hobby', 'label': 'Hobby', 'color': 'var(--amber-text)', 'bg': 'var(--amber-dim)'},
]

def _load_settings(*, for_update=False):
    defaults = {'domains': list(DEFAULT_DOMAINS)}
    try:
        with open(SETTINGS_PATH, encoding='utf-8') as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            raise ValueError('expected a settings object')
        defaults.update(saved)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        _log(f'[settings] could not read domain settings: {type(exc).__name__}', flush=True)
        if for_update:
            response = jsonify({'error': 'domain settings could not be read'})
            response.status_code = 409
            abort(response)
    return defaults

def _save_settings(settings):
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(SETTINGS_PATH, settings, indent=2, ensure_ascii=False)


# ── Global config endpoints ────────────────────────────────────────────────

_CONFIG_EDITABLE_KEYS = {
    'project_open_timing_enabled',
    browser_operate.CONFIG_KEY,
    quick_replies.CONFIG_KEY,
    'hivemind_role_fallbacks', 'hivemind_complexity_tiers',
    'user_name', 'agent_name', 'agent_avatar', 'agent_model', 'agent_effort',
    'provider_defaults',
    'agent_max_turns',
    'agent_permission_mode', 'agent_channels', 'agent_remote_control',
    'use_streaming_agent', 'condense_enabled', 'condense_threshold_kb',
    'condense_model', 'condense_mode', 'index_line_budget',
    'index_line_hard_floor', 'index_byte_budget', 'index_cli_fit',
    'scribe_enabled', 'scribe_model', 'scribe_reconcile_enabled',
    'thread_names_enabled',
    'scribe_reconcile_cap', 'scribe_checkpoint_enabled',
    'scribe_checkpoint_kb', 'scribe_why_enabled', 'read_floor_topk',
    'read_floor_link_expand',
    # Ranker constants (S4). Must stay in lockstep with server.py's defaults
    # dict — a key present in one and not the other either has no default or
    # silently ignores every PUT. tests/test_ranker_constants.py pins both.
    'bm25_b',
    'bm25_title_boost',
    'bm25_mint_length_class',
    'memory_query_stopwords',
    'read_floor_archive_quota',
    # Cold session search (MC-918) — mc/memory_fts.py. Rollback lever +
    # default cold-hit count for the /memory/search cold tier.
    'session_fts_enabled', 'session_fts_cold_k',
    # Per-turn memory delivery (MC-944) — mc/memory_turn.py. Read live at the
    # next stdin write, no respawn needed (like read_floor_topk).
    'memory_turn_refresh_enabled', 'memory_turn_budget_bytes',
    'memory_turn_cold_probe_enabled',
    # Position full/compact trim (2026-09-24) — same module. Read live at
    # the next stdin write, no respawn needed.
    'memory_turn_position_compact_enabled', 'memory_turn_position_full_every',
    # Plan-time negation interrupt (MC-944) — mc/negation_interrupt.py. Read
    # live per scan, no respawn needed.
    'negation_interrupt_mode', 'negation_interrupt_max_hits',
    'negation_interrupt_window_tokens',
    # Mid-task memory push (MC-944) — mc/memory_push.py. Read live per tool
    # call, no respawn needed.
    'memory_push_mode', 'memory_push_min_score', 'memory_push_max_per_turn',
    # Archive dedupe semantics (MC-964 Step A). Read at the next corpus build
    # (per-file cache invalidates like any other memory setting) — no respawn.
    'archive_dedupe_legacy_enabled',
    # Allowance-state hardening (MC-964 T4/T5, mc/allowance_unverified.py,
    # mc/memory_state_trigger.py). Read live per dispatch / context build.
    'allowance_unverified_ttl_hours', 'allowance_conflict_note_metadata_enabled',
    # Habit-cue report mode + complaint exclusion (mc/habit_report.py). Read live.
    'habit_report_enabled', 'habit_complaint_exclusion_enabled',
    # Per-turn conduct-rule tail (mc/behavior_tail.py). Read live at the next
    # context build / stdin write — no respawn needed (like read_floor_topk).
    'behavior_tail_enabled', 'behavior_tail_compact_enabled',
    # Per-turn clock stamp + gap briefing (mc/turn_clock.py). Read live at the
    # next stdin write / follow-up — no respawn needed.
    'turn_clock_enabled', 'turn_clock_gap_briefing_enabled',
    'turn_clock_gap_threshold_minutes',
    # Artifact coverage advisory (mc/artifact_coverage.py). Read live at turn
    # end — no respawn needed.
    'artifact_coverage_enabled',
    # Model auto-upgrade gate (mc/model_upgrade.py). Read live by
    # POST /api/model-upgrades/run — no respawn needed.
    'model_auto_upgrade_enabled',
    # Orphan agent-CLI process sweep (MC-991 Phase 2, mc/process_sweep.py).
    # Read live by the periodic loop and POST /api/system/process-sweep — no
    # respawn needed. process_sweep_enabled OFF blocks every kill path, no
    # per-call override; process_sweep_dry_run reports without killing.
    'process_sweep_enabled', 'process_sweep_dry_run',
    # Daily agent-CLI update (MC-1025, mc/cli_update.py). Read live inside every
    # pass -- OFF stops all checks and updates, no restart.
    'cli_auto_update_enabled',
    # Daily update-check ping (mc/update_ping.py). Read live every pass. The
    # disclosure flag and the URL are deliberately NOT here.
    'update_ping_enabled',
    # Leaked pane-Chromium sweep (MC-997, mc/blueprints/browser_routes.py).
    # Read live by the periodic loop and the startup pass — no respawn needed.
    'browser_pane_leak_sweep_enabled',
    # Mask secrets a page shows in /api/browser/read and the picker
    # (mc/browser_read_redact.py). Read live per read, no restart.
    'browser_read_redact_secrets',
    'long_session_advisory_enabled', 'long_session_advisory_turns',
    'context_rollover_tokens', 'context_rollover_by_character', 'context_rollover_overrides',
    'midturn_rollover_enabled',
    # Plan stall guard (mc/plan_record.py, MC-1174). Read live at each turn end.
    'plan_stall_guard_enabled',
    # Per-agent skill scoping (mc/skill_scoping.py). Read at each spawn.
    'agent_skill_scoping_enabled',
    # Keep-awake wake lock (mc/wake_lock.py). Reconciler reads both live —
    # no respawn, no restart. Without these here the Settings toggle
    # rendered OFF and silently failed to save (found 2026-07-16).
    'keep_awake_enabled', 'keep_awake_poll_s',
    'idle_eviction_enabled', 'idle_eviction_minutes', 'background_wait_max_minutes',
    # Secrets vault idle auto-lock (MC-949 follow-up, mc/secrets_store.py).
    # Read live via state.CONFIG.get() on every load_master_key() call and
    # every 60s sweeper tick — no respawn, no restart.
    'vault_idle_lock_minutes',
    'vault_keep_unlocked_on_restart',
    'projects_base', 'shared_rules_path', 'port', 'log_level',
    # Delivery payload accounting is advisory only: 0 disables the warning,
    # and this setting never gates dispatch or completion.
    'delegation_payload_warning_bytes',
    'mobile_brief_replies_enabled', 'brief_replies_always_enabled',
    'agent_emojis_enabled',
    # Phone notification privacy (push_mobile._hidden_push_body). Read live.
    'push_hide_text_enabled',
    'auto_model_enabled', 'auto_model_classifier_model',
    'auto_model_classifier_timeout_secs',
    # Per-model context-profile overrides (mc/context_profile.py). Read live
    # at the next context build — no respawn needed (like read_floor_topk).
    'context_profile_overrides',
    'sticky_agent_settings',
    'activity_states_enabled',
    # The loop-closer's kill switch. Exploration readback is the ONE learned
    # artifact that reaches an agent with no promotion step — it goes from one
    # session's transcript straight into the next session's context. Everything
    # else waits for a human to click promote. So it is exactly the thing you
    # want to be able to switch off from a phone, without a config edit and a
    # restart. Per-turn (read at dispatch) → no respawn needed.
    'exploration_readback_enabled', 'exploration_read_floor_topk',
    # Cross-agent coordination layer (Phase 0, default-OFF). Per-turn read at
    # the next context build — no respawn needed (like read_floor_topk).
    'coordination_enabled', 'coordination_read_floor_topk',
    'coordination_interrupt_enabled',
    # Scheduler master kill-switch. Read live by _scheduler_loop every 30s —
    # no restart, no respawn, and per-schedule `enabled` flags stay untouched
    # so unpausing restores exactly the prior state.
    'scheduler_paused',
    # Per-agent worktree isolation (b264200a). Read at dispatch — takes effect
    # for the next agent started, no respawn or restart needed.
    'worktree_isolation_enabled',
    'agent_survive_restart_enabled',
    # Generalized steward-fence arming (UNATTENDED_AGENT_PERMISSIONS_AUDIT).
    # Read live by steward/fence.py (via GET /api/session/trigger-type,
    # which piggybacks this flag) on every PreToolUse call — no respawn or
    # restart needed. Protected by the unattended-caller gate below like
    # every other key here: an agent session cannot switch its own backstop
    # off.
    'fence_unattended_enabled',
    # Default OFF. PUT remains passcode- and unattended-caller-gated.
    'aider_restricted_adapter_enabled',
    # MC-1148 dark API, read live; existing human/passcode gates apply.
    'test_run_progress_enabled',
    # MC-1171 masked test verdict line (mc/test_run_masking.py). Read live.
    'masked_test_verdict_enabled',
    # MC-1179 SF30: retention window in days, read live by the daily sweep.
    'test_run_retention_days',
    # Codex unattended sandbox (UNATTENDED_AGENT_PERMISSIONS_AUDIT §4 risk #1).
    # Read at dispatch/followup time by mc/blueprints/agent_routes.py
    # (_dispatch_via_runtime) — no respawn or restart needed. Same
    # unattended-caller gate as every other key here: an unattended Codex
    # session cannot switch its own sandboxing off.
    'codex_unattended_sandbox',
    # Vendor context file auto-sync (mc/vendor_context_sync.py). Read at
    # dispatch time by mc/blueprints/agent_routes.py (_dispatch_via_runtime)
    # -- no respawn or restart needed.
    'vendor_context_sync_enabled',
    # Phase 4 Distiller (v2.1 §11 global keys).
    'distiller_enabled_global', 'distiller_cross_project_enabled',
    'distiller_write_lessons',
    'distiller_model', 'distiller_window_days',
    'distiller_cost_cap_tokens_per_project_per_day',
    'distiller_proposal_dedupe_days',
    'distiller_cross_project_walk_debounce_session_count',
    'distiller_cross_project_walk_debounce_seconds',
    # Backup destination override (MC-945 follow-up, mc/backup.py). Blank/unset
    # falls back to ~/.clayrune/backups — validated in update_config below so a
    # bad value (inside the repo or data/projects/) is refused, not persisted.
    'backup_dest_dir',
    # Scheduled auto-backup (MC-983, BACKUP_EXPORT_SPEC.md §7 Phase 4). Both
    # read live off state.CONFIG by mc/blueprints/backup_routes.py's
    # background loop — no respawn needed. 'backup_schedule': 'off'|'daily'
    # |'weekly', unset == off. 'backup_keep': int >=1, default 3, validated
    # below like backup_dest_dir so a bad value is refused, not persisted.
    'backup_schedule', 'backup_keep',
    # Daily copy of every project's memory directory (mc/memory_snapshot.py).
    # All three read live by its hourly tick: no respawn, no restart. Validated
    # below, so a destination inside the repo or data/projects/ is refused.
    'memory_snapshot_enabled', 'memory_snapshot_keep', 'memory_snapshot_dest_dir',
    # MEMORY_DESIGN_V2_SPEC.md §16 step 1 (MC-944), Condition 9. Four keys
    # already read live by mc/memory.py but missing from this set until now —
    # every PUT of one returned 200 {"updated": []} and silently changed
    # nothing. server.py's defaults dict carries the matching fallback values.
    'positions_enabled', 'read_floor_position_reserve',
    'position_trigger_max_df', 'continuity_enabled',
    # §4.6's remaining new keys (three of the table's thirteen already shipped
    # under different names in steps 5/8 — see the defaults-dict comment in
    # server.py for which, and docs/_journal/9adaef68-memory-v2.md).
    'memory_index_byte_cap', 'session_log_ring',
    'negation_ledger_max', 'negation_pin_max', 'read_floor_negation_reserve',
    'memory_gate_mode', 'memory_cold_probe_k', 'memory_fetch_calls_per_turn',
    'memory_mint_on_close', 'trigger_phrase_bigrams',
    # First-run / Settings provider choice. Read live by every dispatch path
    # that doesn't have a more specific pin (agent_routes.py, hivemind_routes.py,
    # mc.agent_runtime.default_runtime_name) — no respawn needed, it only
    # matters for the NEXT session/dispatch, never a live one.
    'default_provider',
    # First-run SETUP completed (static/js/first-run.js). A property of the
    # install — setup writes server state (providers, default_provider, the
    # LAN passcode) — so it is config, not localStorage: a second browser or
    # a phone must not re-run first-run on an install that is already set up.
    # The guided TOUR keeps its own per-browser localStorage flag.
    'setup_completed',
    # Dev-checkout opt-in (2026-09-14 update-blocked incident) — read live by
    # project_routes.update_project on every project-path save. Operator
    # knob like the rest of this set: an unattended agent must not be able to
    # grant itself write access to the app's own source by flipping this on.
    'allow_project_in_install_dir',
    # Desk v1 (MC-977, R0 plan T0a). `desk_v1` is inert since the legacy Desk
    # was deleted (MC-1179 pass 04): nothing reads it, but it stays editable so
    # a stale browser tab that still saves it is not refused. `user_timezone`
    # is read by the v1 shell's time helper.
    'desk_v1', 'user_timezone',
    # Desk v1 R1-W (MC-1021 S0): the v1 store reads live data only when on.
    'desk_v1_live',
    'desk_research_enabled',
    'desk_dispatch_enabled', 'desk_agent_actions_enabled',
    'desk_suppression_impressions',
    # MC-964 steps 7 + 8 (Settings > Agent > Retrieval). Both read live off
    # state.CONFIG per turn (mc/memory.py _mint_enabled / negation ledger),
    # default False; human-only like the rest of this set.
    'memory_mint_triggers_enabled', 'negation_ledger_enabled',
    # MC-966 (Settings > Appearance). Bottom usage strip visibility; read live
    # by static/js/system-status.js's render gate off `_globalConfig` — no
    # respawn needed. Default ON (unset/None reads as enabled client-side, the
    # same "absent key = default" convention as `desk_v1`).
    'usage_bar_enabled',
    # MC-961 opt-in engine fallback (Settings > Agent > Advanced). Read live
    # by mc/engine_fallback.py at the one dispatch choke point
    # (agent_routes._apply_engine_fallback) — no respawn needed. Default []
    # (off); validated below, same "refuse a bad write outright" reasoning as
    # default_provider just above.
    'engine_fallback_order',
    engine_tier_fallback.CONFIG_KEY,
    # MC-1071: weekly pace routing. Defaults live in mc/engine_pace.py;
    # alternate character mappings are human-owned install data.
    'engine_pace_enabled', 'engine_pace_margin_points',
    'engine_pace_ceiling_percent', 'engine_pace_alternates',
    'claude_resume_fresh_prompt',
    'unattended_retry',
    'limit_resume_enabled',
}

# Respawn-trigger ("Tier-1") settings: baked into the spawn (CLI flags or the
# --append-system-prompt-file context) and re-applied on a `-r` respawn. When
# `sticky_agent_settings` is on, flipping any of these marks live Mode B
# sessions to resume into a fresh process at the next turn boundary.
#
# System-prompt settings ARE included since 2026-07-11: CLI ≥2.1.206 rebuilds
# the system prompt from flags on EVERY invocation, so a `-r` respawn that
# re-appends the context DOES apply them (the sticky respawn rebuilds the
# context from current CONFIG — see agent_routes' sticky-settings respawn).
# The old Tier-1a/1b split rested on a 2.1.158-era canary test whose result
# was reversed by a 2026-07-11 re-test — see discovery memory
# claude-resume-ignores-append-system-prompt.
#
# Still excluded: per-turn settings (brief phone-mode, auto-router,
# scribe-checkpoint) take effect next turn for free; `read_floor_topk` only
# matters at the next fresh context build; agent_name/user_name change
# rarely; MCP set is per-project (not a global key here).
_RESPAWN_TRIGGER_KEYS = {
    'agent_model', 'agent_effort', 'agent_max_turns', 'agent_permission_mode',
    'agent_channels', 'agent_remote_control', 'use_streaming_agent',
    # --include-partial-messages is a launch flag, so a live session only starts
    # (or stops) emitting stream_event after a respawn.
    'activity_states_enabled',
    'claude_resume_fresh_prompt',
    # System-prompt directive — rides in the context the sticky respawn rebuilds.
    'brief_replies_always_enabled',
    # Same: the emoji permission line rides in the context the respawn rebuilds.
    'agent_emojis_enabled',
}

def _upload_limit_bytes():
    """Largest file a chat can attach, or 0 for no limit. Flask's own cap counts
    the whole request, so leave room for the form around the file."""
    try:
        per_file = max(0, int(state.CONFIG.get('upload_max_file_bytes') or 0))
    except (TypeError, ValueError):
        per_file = 0
    request_cap = current_app.config.get('MAX_CONTENT_LENGTH') or 0
    limits = [n for n in (per_file, request_cap - 2048) if n > 0]
    return min(limits, default=0)

@bp.route('/api/config')
def get_config():
    """Return editable config plus read-only retry capability metadata."""
    return jsonify({**{k: state.CONFIG.get(k) for k in _CONFIG_EDITABLE_KEYS},
                    'agent_survive_restart_enabled': agent_shim_client.enabled(state.CONFIG),
                    browser_operate.CONFIG_KEY: browser_operate.enabled(),
                    engine_tier_fallback.CONFIG_KEY: engine_tier_fallback.get_mode(state.CONFIG),
                    retry_budgets.CONFIG_KEY: retry_budgets.durations(state.CONFIG),
                    quick_replies.CONFIG_KEY: quick_replies.global_list(state.CONFIG),
                    'upload_limit_bytes': _upload_limit_bytes(),
                    'unattended_retry_capabilities': retry_capabilities.settings_rows()})

@bp.route('/api/config', methods=['PUT'])
@provider_preferences.serialized_write
def update_config():
    """Update config keys and persist to config.json."""
    data = request.get_json(silent=True)
    if browser_operate_auth.reduction_only(data):
        refused = browser_route_access.refuse_dashboard('disable unattended browser operate')
        if refused is not None:
            return refused
        try:
            browser_agent_read.set_unattended_enabled(False)
        except OSError as e:
            return jsonify({'error': f'failed to save browser Operate setting: {e}'}), 500
        return jsonify({'ok': True, 'updated': [browser_operate.CONFIG_KEY],
                        'rejected': [], 'respawn_flagged': 0})
    if is_unattended_caller():
        # _CONFIG_EDITABLE_KEYS is the Settings panel's own surface — every
        # key on it (agent_permission_mode, exploration_readback_enabled,
        # scheduler_paused, ...) is an operator knob, not something an agent
        # session decides for itself. See docs/_review/2026-09-10_security.md
        # F5. project_id=None: config is global, so any running non-manual
        # session anywhere refuses this call.
        return jsonify({'error': 'this action needs a human — an unattended '
                                 'agent session cannot change settings; ask '
                                 'the user to change it from the Settings UI'}
                       ), 403
    if not isinstance(data, dict):
        return jsonify({'error': 'send a JSON object'}), 400
    if ('agent_survive_restart_enabled' in data
            and type(data['agent_survive_restart_enabled']) is not bool):
        return jsonify({'error': 'agent_survive_restart_enabled must be true or false'}), 400
    operate_proof = None
    if browser_operate.CONFIG_KEY in data:
        refused = browser_route_access.refuse_dashboard('change unattended browser operate')
        if refused is not None:
            return refused
        if type(data[browser_operate.CONFIG_KEY]) is not bool:
            return jsonify({'error': 'browser_unattended_operate_enabled must be true or false'}), 400
    # MC-995: is_unattended_caller() alone is forgeable — every config write
    # also requires the retyped dashboard passcode (sharpest single item in
    # the human-proof-guard inventory: this route can flip fence_unattended_
    # enabled/agent_permission_mode/scheduler_paused in one call).
    if data.get(browser_operate.CONFIG_KEY) is True:
        from mc.human_only_gate import refuse_non_human
        if refused := refuse_non_human('enable unattended browser operate'):
            return refused
        if transport_error := browser_route_access.enable_transport_error():
            return jsonify({'error': transport_error}), 409
        operate_proof = browser_operate_auth.snapshot()
        refusal = browser_operate_auth.require(data)
    else:
        if data.get(browser_operate.CONFIG_KEY) is False:
            try:
                browser_agent_read.set_unattended_enabled(False)
            except OSError as e:
                return jsonify({'error': f'failed to save browser Operate setting: {e}'}), 500
        refusal = _require_human_passcode(data)
    if refusal is not None:
        return refusal
    if 'hivemind_role_fallbacks' in data or 'hivemind_complexity_tiers' in data:
        from mc import hivemind_fallback, hivemind_roster
        try:
            hivemind_fallback.validate_config({**state.CONFIG, **data}, hivemind_roster.parse_character_ref)
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
    if 'desk_suppression_impressions' in data:
        from mc.desk_outcomes import validate_threshold
        try:
            data['desk_suppression_impressions'] = validate_threshold(data['desk_suppression_impressions'])
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
    if quick_replies.CONFIG_KEY in data:
        try:
            data[quick_replies.CONFIG_KEY] = quick_replies.validate_list(
                data[quick_replies.CONFIG_KEY], quick_replies.CONFIG_KEY)
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
    from mc.setup_preferences import prepare_preferences
    try:
        rejected = prepare_preferences(state.CONFIG, data)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    if (isinstance(state.CONFIG.get('provider_defaults'), dict) or 'provider_defaults' in data) and any(
            key in data for key in ('agent_model', 'agent_effort', *provider_preferences.ROLE_FIELDS)):
        return jsonify({'error': 'Use provider_defaults for model and effort preferences'}), 409
    if 'test_run_retention_days' in data:
        value = data['test_run_retention_days']
        if type(value) is not int or value < 0:
            return jsonify({'error': 'test_run_retention_days must be a non-negative integer (0 keeps everything)'}), 400
    if 'delegation_payload_warning_bytes' in data:
        value = data['delegation_payload_warning_bytes']
        if isinstance(value, bool):
            return jsonify({'error': 'delegation_payload_warning_bytes must be a non-negative integer'}), 400
        try:
            if int(value) != value or int(value) < 0:
                raise ValueError
            data['delegation_payload_warning_bytes'] = int(value)
        except (TypeError, ValueError, OverflowError):
            return jsonify({'error': 'delegation_payload_warning_bytes must be a non-negative integer'}), 400
    # Validated here, not just where it's drawn (same reasoning as
    # agent_avatar below): a bad backup_dest_dir persisted to config.json
    # would silently redirect every future backup into the repo or
    # data/projects/ until someone noticed. Refused outright, not rewritten.
    if data.get('backup_dest_dir'):
        from mc import backup as _backup
        try:
            _backup.validate_backup_dest_dir(data['backup_dest_dir'])
        except _backup.BackupError as e:
            return jsonify({'error': str(e)}), 400
    if 'backup_schedule' in data:
        val = str(data['backup_schedule'] or 'off').strip().lower()
        if val not in ('off', 'daily', 'weekly'):
            return jsonify({'error': "backup_schedule must be 'off', 'daily' or 'weekly'"}), 400
        data['backup_schedule'] = val
    if 'backup_keep' in data:
        val = data['backup_keep']
        try:
            if isinstance(val, bool) or int(val) != val or int(val) < 1:
                raise ValueError
            keep = int(val)
        except (TypeError, ValueError):
            return jsonify({'error': 'backup_keep must be an integer >= 1'}), 400
        data['backup_keep'] = keep
    if 'index_cli_fit' in data:
        from mc import memory_index_fit as _index_fit
        try:
            data['index_cli_fit'] = _index_fit.validate_mode(data['index_cli_fit'])
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
    if 'memory_snapshot_enabled' in data and not isinstance(data['memory_snapshot_enabled'], bool):
        return jsonify({'error': 'memory_snapshot_enabled must be true or false'}), 400
    if 'memory_snapshot_keep' in data:
        from mc import memory_snapshot as _memory_snapshot
        try:
            data['memory_snapshot_keep'] = _memory_snapshot.validate_keep(data['memory_snapshot_keep'])
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
    if 'memory_snapshot_dest_dir' in data:
        from mc import memory_snapshot as _memory_snapshot
        dest = data['memory_snapshot_dest_dir']
        if dest is None:
            dest = ''
        if not isinstance(dest, str):
            return jsonify({'error': 'memory_snapshot_dest_dir must be a path, or empty for the default'}), 400
        dest = dest.strip()
        refusal = _memory_snapshot.dest_refusal(dest) if dest else None
        if refusal:
            return jsonify({'error': refusal}), 400
        data['memory_snapshot_dest_dir'] = dest
    if data.get('default_provider'):
        # Same reasoning as character_routes._validated_engine's provider
        # check: a saved default that isn't a registered runtime would
        # silently fall through to 'claude' everywhere it's read, which is
        # more confusing than refusing the write outright.
        from mc import agent_runtime as _agent_runtime
        try:
            known = {r.name for r in _agent_runtime.available_runtimes()}
        except Exception:
            known = set()
        prov = str(data['default_provider']).strip().lower()
        if known and prov not in known:
            return jsonify({'error': f'unknown provider {prov!r} — available: '
                                     f'{", ".join(sorted(known))}'}), 400
        data['default_provider'] = prov
    if (engine_tier_fallback.CONFIG_KEY in data
            and data[engine_tier_fallback.CONFIG_KEY] not in engine_tier_fallback.MODES):
        return jsonify({'error': 'tier_fallback_mode must be ask, auto, or off'}), 400
    if 'engine_fallback_order' in data:
        # Same reasoning as default_provider above: a hand-typed or stale
        # entry naming a provider that doesn't exist on this box would sit in
        # config.json silently skipped by resolve_fallback() forever — refuse
        # the write instead so the mistake surfaces immediately in the UI.
        from mc import agent_runtime as _agent_runtime
        from mc import engine_fallback as _engine_fallback
        raw = data['engine_fallback_order']
        if not isinstance(raw, list):
            return jsonify({'error': 'engine_fallback_order must be a list'}), 400
        try:
            known = {r.name for r in _agent_runtime.available_runtimes()}
        except Exception:
            known = set()
        cleaned = _engine_fallback.get_order({'engine_fallback_order': raw})
        if known:
            bad = [e['provider'] for e in cleaned if e['provider'] not in known]
            if bad:
                return jsonify({'error': f'unknown provider(s): {", ".join(sorted(set(bad)))} — '
                                         f'available: {", ".join(sorted(known))}'}), 400
        data['engine_fallback_order'] = cleaned
    if retry_budgets.CONFIG_KEY in data:
        try:
            data[retry_budgets.CONFIG_KEY] = retry_budgets.validate_block(data[retry_budgets.CONFIG_KEY])
        except ValueError as e:
            return jsonify({'error': str(e)}), 400
    updated = {}
    for k, v in data.items():
        if k in _CONFIG_EDITABLE_KEYS:
            # The one key with a shape. Cleaned HERE rather than only where it
            # is drawn, because config.json is read by other surfaces and a
            # sentence stored in a face field is a second name field — the cap
            # is the only thing stopping that (mc.characters.clean_avatar).
            if k == 'agent_avatar':
                v = clean_avatar(v)
            updated[k] = v
    operate = updated.get(browser_operate.CONFIG_KEY)
    persisted = {k: v for k, v in updated.items() if k != browser_operate.CONFIG_KEY}
    operate_error = None
    with (browser_operate.lock if operate is True else nullcontext()):
        if operate is True and not browser_operate_auth.proof_current(operate_proof):
            return jsonify({'error': 'bad_passcode'}), 403
        if persisted:
            try:
                if 'provider_defaults' in updated:
                    provider_preferences.backup_legacy_preferences(state.CONFIG, identity='global')
                    persisted['provider_preferences_version'] = provider_preferences.SCHEMA_VERSION
                write_json_atomic(CONFIG_PATH, {**state.CONFIG, **persisted,
                                               browser_operate.CONFIG_KEY: False},
                                  indent=2, ensure_ascii=False)
            except Exception as e:
                return jsonify({'error': f'failed to save config: {e}'}), 500
            state.CONFIG.update(persisted)
        if operate is True:
            try:
                browser_agent_read.set_unattended_enabled(True)
            except OSError as e:
                updated.pop(browser_operate.CONFIG_KEY)
                operate_error = f'failed to save browser Operate setting: {e}'
    if 'provider_preferences_version' in persisted:
        updated['provider_preferences_version'] = persisted['provider_preferences_version']
    # Sticky settings: if a spawn-baked (Tier-1) key changed, flag live Mode B
    # claude sessions to resume into a fresh process at their next turn boundary
    # so the change actually takes effect (a running CLI can't see spawn-baked
    # changes). Best-effort; agent_followup reads `_needs_respawn` under lock.
    respawn_flagged = 0
    if state.CONFIG.get('sticky_agent_settings', False):
        flipped = [k for k in updated if k in _RESPAWN_TRIGGER_KEYS]
        if flipped:
            for _sess in list(agent_sessions.values()):
                if (_sess.get('mode') == 'B'
                        and (_sess.get('provider') or 'claude').lower() == 'claude'
                        and _sess.get('process_alive')):
                    _sess['_needs_respawn'] = True
                    respawn_flagged += 1
            if respawn_flagged:
                _log(f"[sticky-settings] {flipped} changed → flagged "
                     f"{respawn_flagged} live Mode B session(s) for respawn")
    result = {'ok': operate_error is None, 'updated': list(updated), 'rejected': rejected,
              'respawn_flagged': respawn_flagged}
    if operate_error:
        return jsonify({**result, 'error': operate_error}), 500
    return jsonify(result)


@bp.route('/api/setup/complete', methods=['POST'])
@provider_preferences.serialized_write
def setup_complete():
    """Record that first-run setup was finished or declined ("Not now").

    Exists because `setup_completed` could previously be written ONLY through
    the passcode-gated PUT /api/config (MC-995). A fresh install has no
    passcode, so "Not now" raised a "set a passcode" form; closing it (or any
    400 on the other keys batched into that PUT) dropped the write, and every
    new browser/origin ran first-run again (backlog c9c82caf). The flag gates
    a wizard and grants no capability, so it does not need the retyped
    passcode; PUT /api/config keeps requiring one for everything else, this
    flag included. Sets true only, never false: re-arming the wizard stays a
    Settings action. Refuses an unattended agent session, same gate as
    PUT /api/config.
    """
    if is_unattended_caller():
        return jsonify({'error': 'this action needs a human — an unattended '
                                 'agent session cannot change settings'}), 403
    # Read-merge-write (as mc.agent_runtime.maybe_set_sole_provider_default):
    # a concurrent editor of unrelated keys in config.json is not clobbered.
    try:
        with open(CONFIG_PATH, encoding='utf-8') as f:
            on_disk = json.load(f)
    except FileNotFoundError:
        on_disk = dict(state.CONFIG)
    except (OSError, ValueError) as exc:
        _log(f'[settings] could not read config while completing setup: {exc}', flush=True)
        return jsonify({'error': 'could not read config'}), 500
    if not isinstance(on_disk, dict):
        return jsonify({'error': 'config must be an object'}), 500
    on_disk['setup_completed'] = True
    try:
        write_json_atomic(CONFIG_PATH, on_disk, indent=2, ensure_ascii=False)
    except Exception as e:
        _log(f"[settings] failed to persist setup_completed: {e}", flush=True)
        return jsonify({'error': f'failed to save config: {e}'}), 500
    state.CONFIG['setup_completed'] = True
    return jsonify({'ok': True, 'setup_completed': True})


# ── Folder browse (for project_path picker) ─────────────────────────────────

@bp.route('/api/browse/folders')
def browse_folders():
    """List immediate subdirectories of the requested path. Used by the
    project_path picker UI so users can choose a folder without typing.
    Hidden / dot-prefixed dirs are filtered out."""
    raw = (request.args.get('path') or '').strip()
    if not raw:
        # Default landing: the auto-workspace base (creates if missing).
        base = locations.projects_folder(state.CONFIG.get('auto_workspace_base'))
        try:
            base.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            _log(f"[settings] creating workspace base failed: {e}", flush=True)
        target = base
    else:
        target = Path(raw).expanduser()

    try:
        target = target.resolve()
    except Exception:
        return jsonify({'error': 'invalid path'}), 400

    if not target.exists() or not target.is_dir():
        return jsonify({'error': 'not a directory', 'path': str(target)}), 404

    folders = []
    try:
        for entry in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            try:
                if not entry.is_dir():
                    continue
                if entry.name.startswith('.'):
                    continue
                folders.append({'name': entry.name, 'path': str(entry)})
            except Exception:
                continue
    except PermissionError:
        return jsonify({'error': 'permission denied', 'path': str(target)}), 403
    except Exception as e:
        return jsonify({'error': str(e), 'path': str(target)}), 500

    parent = str(target.parent) if target.parent != target else None
    home = str(Path.home())
    base = str(locations.projects_folder(state.CONFIG.get('auto_workspace_base')))
    return jsonify({
        'path': str(target),
        'parent': parent,
        'folders': folders,
        'home': home,
        'workspace_base': base,
    })


@bp.route('/api/browse/create_folder', methods=['POST'])
def browse_create_folder():
    """Create a new subdirectory inside the given parent. Used by the picker
    so users can spin up a fresh workspace folder without leaving the UI."""
    data = request.get_json() or {}
    parent = (data.get('parent') or '').strip()
    name = (data.get('name') or '').strip()
    if not parent or not name:
        return jsonify({'error': 'parent and name required'}), 400
    # Reject path-traversal / absolute names.
    if any(c in name for c in ('/', '\\', ':')) or name in ('.', '..'):
        return jsonify({'error': 'invalid folder name'}), 400
    target = Path(parent).expanduser() / name
    try:
        target.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        return jsonify({'error': 'folder already exists', 'path': str(target)}), 409
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    return jsonify({'ok': True, 'path': str(target)})


# ── Domain settings ─────────────────────────────────────────────────────────

@bp.route('/api/settings/domains')
def get_domains():
    settings = _load_settings()
    return jsonify(settings.get('domains', []))

@bp.route('/api/settings/domains/add', methods=['POST'])
def add_domain():
    data = request.get_json() or {}
    error = validate_colors(data)
    if error:
        return jsonify({'error': error}), 400

    domain_id = (data.get('id') or '').strip().lower().replace(' ', '_')
    domain_id = ''.join(c for c in domain_id if c.isalnum() or c == '_')
    if not domain_id:
        return jsonify({'error': 'id required'}), 400
    label = data.get('label', domain_id.capitalize())
    color = data.get('color', 'var(--text-dim)')
    bg = data.get('bg', 'var(--surface3)')
    settings = _load_settings(for_update=True)
    domains = settings.get('domains', [])
    if any(d['id'] == domain_id for d in domains):
        return jsonify({'error': 'domain already exists'}), 409
    domains.append({'id': domain_id, 'label': label, 'color': color, 'bg': bg})
    settings['domains'] = domains
    _save_settings(settings)
    return jsonify({'ok': True, 'domain': domains[-1]})

@bp.route('/api/settings/domains/<domain_id>', methods=['PATCH'])
def update_domain(domain_id):
    data = request.get_json() or {}
    error = validate_colors(data)
    if error:
        return jsonify({'error': error}), 400

    settings = _load_settings(for_update=True)
    domains = settings.get('domains', [])
    domain = next((d for d in domains if d['id'] == domain_id), None)
    if not domain:
        return jsonify({'error': 'not found'}), 404
    if 'color' in data:
        domain['color'] = data['color']
    if 'bg' in data:
        domain['bg'] = data['bg']
    if 'label' in data:
        domain['label'] = data['label']
    settings['domains'] = domains
    _save_settings(settings)
    return jsonify({'ok': True})

@bp.route('/api/settings/domains/<domain_id>', methods=['DELETE'])
def delete_domain(domain_id):
    if domain_id == 'general':
        return jsonify({'error': 'cannot delete general domain'}), 400
    settings = _load_settings(for_update=True)
    domains = settings.get('domains', [])
    before = len(domains)
    domains = [d for d in domains if d['id'] != domain_id]
    if len(domains) == before:
        return jsonify({'error': 'not found'}), 404
    settings['domains'] = domains
    _save_settings(settings)
    return jsonify({'ok': True})


@bp.route('/api/list-directory', methods=['POST'])
def list_directory():
    from mc.human_only_gate import refuse_non_human

    refusal = refuse_non_human('browse host directories')
    if refusal is not None:
        return refusal
    data = request.get_json() or {}
    path = (data.get('path') or '').strip()
    target = Path(path) if path else PROJECTS_BASE
    try:
        target = target.resolve()
    except Exception as e:
        return jsonify({'error': f'Invalid path: {e}'}), 400
    if not target.is_dir():
        return jsonify({'error': f'Not a directory: {target}'}), 400
    try:
        dirs = sorted(
            item.name for item in target.iterdir()
            if item.is_dir() and not item.name.startswith('.')
        )
        return jsonify({
            'path': str(target),
            'parent': str(target.parent) if target.parent != target else None,
            'dirs': dirs,
            'projects_base': str(PROJECTS_BASE),
        })
    except PermissionError:
        return jsonify({'error': f'Permission denied: {target}'}), 403
    except Exception as e:
        return jsonify({'error': f'Failed to list directory: {e}'}), 500


@bp.route('/api/create-folder', methods=['POST'])
def create_folder():
    data = request.get_json()
    folder_name = (data or {}).get('name', '').strip()
    parent = (data or {}).get('parent', '').strip()
    if not folder_name:
        return jsonify({'error': 'Folder name is required'}), 400
    # Prevent path traversal in folder name
    if '..' in folder_name or folder_name.startswith(('/', '\\')):
        return jsonify({'error': 'Invalid folder name'}), 400
    base = Path(parent) if parent else PROJECTS_BASE
    if not base.is_dir():
        return jsonify({'error': f'Parent directory does not exist: {base}'}), 400
    target = base / folder_name
    if target.exists():
        return jsonify({'error': 'Folder already exists', 'path': str(target)}), 409
    try:
        target.mkdir(parents=True, exist_ok=False)
    except Exception as e:
        return jsonify({'error': f'Failed to create folder: {e}'}), 500
    return jsonify({'ok': True, 'path': str(target)})
