// Settings -> System -> "Runtime and availability": the install-wide worktree
// switch (worktree_isolation_enabled, read live by
// mc/blueprints/agent_routes.py _maybe_isolate_worktree). Each project's own
// opt-out stays in its Safety dialog (project-safety-settings.js).
//
// An ordinary Settings key, saved through toggleSetting -> PUT /api/config,
// which is human-only and passcode-gated on the server.

export function worktreeIsolationSettingRow(cfg, {toggle}) {
  return `<div class="settings-row">
        <div>
          <div class="settings-label">Separate copy for each extra agent</div>
          <div class="settings-hint">When several agents are open on a project, the second and later ones each work in their own copy of the folder (a git worktree), so they do not overwrite each other. Needs a git project; without git they share the folder. Applies to the next agent you start, no restart. A project can opt out from its menu under Safety.</div>
        </div>
        ${toggle('worktree_isolation_enabled', cfg.worktree_isolation_enabled)}
      </div>`;
}
