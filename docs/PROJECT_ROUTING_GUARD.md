# Project creation and field permissions (MC-1195)

`POST /api/project/<project_id>` requires a dashboard caller for every new
project and for changes to protected fields on an existing project. Ordinary
edits to existing records are open. A protected key counts even when its value
is unchanged or null. A refused request applies none of its fields.

The route reuses `refuse_non_human` from the batch-2 write gates. It checks
unattended caller status, browser Origin, and managed process attribution. The
existing safety-key refusal and proof for steward-role bindings still apply.
Existing-record writes containing `id` or `project_path` also require the
dashboard passcode under MC-1080. If a concurrent request creates the record
before the locked save, the route checks the original fields and proof under
the existing-record rule. Project creation itself needs no passcode.

| Access | Submitted fields | Reason |
| --- | --- | --- |
| Dashboard | New record with any body | Registers a workspace and initializes project state |
| Dashboard and passcode on existing records | `id`, `project_path` | Project identity and workspace routing |
| Dashboard | `workspace_path`, `workspace_dir`, `workspace_root`, `worktree_path`, `cwd`, `agent_cwd`, `_agent_cwd`, `working_dir`, `working_directory`, `_is_ideas_workspace`, `_is_incognito_project`, `_is_onboarding_project`, `_is_steward_workspace` | Workspace routing and execution context |
| Dashboard | `provider`, `provider_overrides`, `provider_preferences_version`, `agent_model`, `agent_effort`, `default_character`, `roster` | Engine and agent selection |
| Dashboard | `enabled_mcp_servers`, `mcp_servers`, `skills`, `enabled_skills`, `disabled_skills`, `tools`, `enabled_tools`, `disabled_tools`, `agent_channels`, `agent_remote_control`, `steward_last_cycle_at`, `mcp_*`, `skill_*`, `skills_*`, `tool_*`, `tools_*` | Tool, skill and channel access. The steward timestamp determines which newly installed skills are introduced in its next cycle |
| Dashboard | `github_*`, `code_sync_*`, `remote_*`, `app_address`, `app_url`, `social_queue`, `notify_push_enabled`, `notify_turn_complete` | External sync, browser targets, publishing approvals and push delivery |
| Dashboard | `merge_requires_review`, `verify_command`, `verify_timeout_seconds`, `cold_review_required`, `worktree_isolation`, `worktree_base_branch`, `worktree_shared_runtime`, `steward_mode`, `steward_objective`, `steward_cadence_minutes`, `steward_assignment`, `distiller_*` | Review, unattended execution and learning policy. `code_sync_branch` is also an existing safety key |
| Open on existing records | `name`, `description`, `summary`, `status`, `blocked`, `blocked_reason`, `current_task`, `next_action`, `activity_log`, `log_msg`, `domain`, `modal_color`, `emoji`, `display_order`, `backlog_key`, `backlog_seq`, `last_completed`, `pinned_conversation`, `pinned_conversations`, `beacon_cadence_hours` | Description, progress, display and bookkeeping. Beacon cadence sets a staleness threshold |
| Open on existing records | `use_streaming_agent` | Selects the agent process lifecycle for new chats |
| Open on existing records | Other top-level keys outside the protected sets and prefixes | Legacy metadata passthrough. The route accepts arbitrary JSON keys, so review the gate whenever a new runtime consumer reads one |
| Request-only or server-managed | `passcode`, `backlog`, `last_updated`, derived display fields | Proof is discarded, backlog replacement is ignored, and timestamps and display values are computed by the server |

The sync fields currently used by the runtime are `github_repo`,
`github_sync_enabled`, `github_last_sync`, `code_sync_branch`,
`code_sync_branch_prefix`, `code_sync_remote`, `code_sync_enabled`,
`code_sync_auto_pull`, `code_sync_auto_commit`, `code_sync_dismissed_commits`,
`code_sync_last_error`, `code_sync_last_fetch` and `code_sync_status`.
The learning fields are `distiller_mode`, `distiller_min_recurrence`,
`distiller_preference_min_recurrence`, `distiller_min_turns`,
`distiller_skip_errors`, `distiller_max_topics_per_session`,
`distiller_max_preferences_per_session` and `distiller_max_explorations_per_session`.
Derived fields stripped before saving are `social_pending_count`,
`backlog_open_count`, `backlog_proposed_count`, `backlog_done_count`,
`backlog_total_count`, `backlog_next_text`, `last_updated_relative` and `live_agent`.

## Dashboard callers

Create Project and Claude project import post to the project endpoint directly.
The typed workspace field and the folder picker use the shared dashboard
passcode dialog before posting. On cancel, the typed field restores the saved
path and the picker stays open. A refusal from the server stays visible in the
dashboard.
