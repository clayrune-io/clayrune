# Clayrune file locations

The locations below describe the current layout. `mc.locations` resolves the shared roots.

| What | Default | Override and compatibility |
| --- | --- | --- |
| Automatically created project workspaces | `~/MissionControl/<project>` | `auto_workspace_base` takes precedence and is the workspace picker's starting folder. A project can also point to an existing folder. The separate `projects_base` setting defaults to `Path.home()`. |
| Server config and application data | `<checkout>/config.json` and `<checkout>/data/` | A direct source server uses nonempty `MC_DATA_DIR` as the root. The source desktop launcher starts from its checkout and passes that root to Flask. |
| Packaged config and application data | `%APPDATA%/MissionControl` or `~/MissionControl` when `APPDATA` is absent | Packaged entry points honor an explicit `MC_DATA_DIR`, including an empty value, which denotes the current directory. Standalone workers use the packaged default if the override is empty. Packaged server assets come from the bundle. |
| Project records, uploads, and embedded database | `<data root>/data/projects/`, `<data root>/data/uploads/`, and `<data root>/data/mc.db` | The standalone SQLite fallback uses the current directory as its data root when `MC_DATA_DIR` is unset or empty. The backup tool and memory snapshot data check fall back to the checkout. Standalone developer harness paths also fall back to the checkout and preserve an explicit empty override. |
| Vault, operator state, default backups, and sender ledger | `~/.clayrune/` | Nonempty `CLAYRUNE_HOME` takes precedence. Home lookup checks `USERPROFILE`, then `HOME`, then `Path.home()`. Serve-file's vault exclusion resolves this same root to a real path. |
| Hook launch configs | `~/.clayrune/hooks/` | A nonempty `MC_DATA_DIR` selects `<data root>/.clayrune/hooks/` in source and packaged runs. |
| Browser profiles and downloads | `~/.clayrune/browser_profiles*` and `~/.clayrune/browser_downloads/` | A source server with nonempty `MC_DATA_DIR` uses the absolute instance path under `<data root>/.clayrune/`. Packaged apps keep their home paths so existing browser sign-ins still work. |
| Legacy home stores | `~/.clayrune/` | The memory snapshot destination, agent-mail enrollment, mail config, provider preference backups, update ID, document cache, install ID, usage reset, and transform working directory use `Path.home()`. The MCP installer uses the profile-home lookup. The mail pause marker is checked in both the legacy home and the sender ledger home. |

Project-relative `.clayrune/` paths identify project-owned worktrees, harness files, or other local metadata. The Python literal guard inventories those uses and the retained legacy literals in the human-owned fence, separately packaged remote code, and standalone tools. Standalone hook scripts and project import sources remain outside this change.

Pytest sets `MC_TEST_PROJECTS_DIR` before collection, and a test's explicit `auto_workspace_base` still takes precedence. The live-state guard also rejects writes to the real default workspace.
