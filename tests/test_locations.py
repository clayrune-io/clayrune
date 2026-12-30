"""Compatibility and ownership checks for the current file layout."""
from __future__ import annotations

import ast
import importlib
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from mc import locations


def test_locations_import_without_application(repo_root):
    subprocess.run(
        [sys.executable, "-c",
         "import sys; import mc.locations; "
         "assert 'server' not in sys.modules and 'flask' not in sys.modules"],
        cwd=repo_root, check=True,
    )


def test_workspace_default_survives_server_reload_and_config_replacement(tmp_data_dir, monkeypatch):
    import server
    from mc import state

    suite_projects = Path(os.environ["MC_TEST_PROJECTS_DIR"])
    assert suite_projects.is_dir()
    assert suite_projects != locations.default_projects_folder()
    importlib.reload(server)
    assert Path(state.CONFIG["auto_workspace_base"]) == suite_projects

    client = server.app.test_client()
    monkeypatch.setattr(state, "CONFIG", {})
    response = client.get("/api/browse/folders")
    assert response.status_code == 200
    assert Path(response.json["workspace_base"]) == suite_projects

    response = client.post("/api/project/location-probe",
                           json={"name": "Location probe"},
                           headers={"Origin": "http://localhost:5199"})
    assert response.status_code == 200, response.json
    assert (suite_projects / "location-probe" / ".claude" / "settings.json").is_file()

    explicit = tmp_data_dir / "explicit-workspaces"
    state.CONFIG["auto_workspace_base"] = str(explicit)
    response = client.get("/api/browse/folders")
    assert response.status_code == 200
    assert Path(response.json["workspace_base"]) == explicit
    assert explicit.is_dir()


def test_workspace_production_default(monkeypatch):
    monkeypatch.delenv("MC_TEST_PROJECTS_DIR")
    assert locations.projects_folder() == Path.home() / "MissionControl"
    assert locations.projects_folder("") == locations.projects_folder()
    assert locations.projects_folder("relative/workspaces") == Path("relative/workspaces")


@pytest.mark.parametrize("frozen", [False, True])
def test_home_resolvers_keep_different_overrides(tmp_path, monkeypatch, frozen):
    profile = tmp_path / "profile"
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAYRUNE_HOME")
    monkeypatch.delenv("MC_DATA_DIR")
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    assert locations.clayrune_home() == profile / ".clayrune"
    assert locations.hook_home() == locations.legacy_clayrune_home()
    assert Path(locations.browser_home()) == locations.legacy_clayrune_home()

    monkeypatch.setenv("CLAYRUNE_HOME", "vault")
    monkeypatch.setenv("MC_DATA_DIR", "instance")
    assert locations.clayrune_home() == Path("vault")
    assert locations.legacy_clayrune_home() == Path.home() / ".clayrune"
    assert locations.hook_home() == Path("instance/.clayrune")
    expected = Path.home() if frozen else Path.cwd() / "instance"
    assert Path(locations.browser_home()) == expected / ".clayrune"


@pytest.mark.parametrize("override", [None, "", "instance"])
def test_data_root_compatibility(tmp_path, repo_root, monkeypatch, override):
    if override is None:
        monkeypatch.delenv("MC_DATA_DIR")
    else:
        monkeypatch.setenv("MC_DATA_DIR", override)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    source_root = tmp_path / "source"

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert locations.data_root() == (Path(override) if override else repo_root)
    assert locations.app_data_root(source_root) == (Path(override) if override else source_root)
    assert locations.app_data_root(source_root, desktop=True) == source_root

    monkeypatch.setattr(sys, "frozen", True)
    frozen_root = tmp_path / "MissionControl"
    entry_root = Path(override) if override is not None else frozen_root
    assert locations.app_data_root(source_root) == entry_root
    assert locations.app_data_root(source_root, desktop=True) == entry_root
    assert locations.data_root() == (Path(override) if override else frozen_root)
    assert locations.source_data_root(source_root) == (Path(override) if override else source_root)
    assert locations.source_data_root(default=None) == (Path(override) if override else Path.cwd())
    assert locations.source_data_root(source_root, allow_empty_override=True) == (
        Path(override) if override is not None else source_root
    )

    # A packaged Mac normally has no APPDATA entry.
    monkeypatch.delenv("APPDATA")
    mac_root = Path.home() / "MissionControl"
    assert locations.app_data_root(source_root, desktop=True) == (
        Path(override) if override is not None else mac_root
    )
    assert locations.data_root() == (Path(override) if override else mac_root)


# One entry per literal occurrence. Existing project-relative names and
# standalone contracts are permitted without exempting whole files.
_ALLOWED = {
    # Project-local directories, path recognition and reserved names.
    "mc/agent_worktree.py": (".clayrune", ".clayrune/"),
    "mc/blueprints/dev_harness_routes.py": (".clayrune",),
    "mc/delegation_transcript_reconcile.py": (".clayrune",),
    "mc/desk_explorer_guard.py": (".clayrune",),
    "mc/desk_project_media.py": (".clayrune",),
    "mc/dev_harness_diff.py": (".clayrune/agents/dh_probe",),
    "mc/dev_harness_panel.py": (".clayrune",),
    "mc/dev_harness_runner.py": (".clayrune/agents/dh_probe",),
    "mc/dev_harness_sources.py": (
        ".clayrune/dev-harness/guidance",
        ".clayrune/dev-harness/guidance/", ".clayrune/dev-harness/guidance/",
        ".clayrune/dev-harness/sources.lock.json", ".clayrune/dev-harness/sources.lock.json",
    ),
    "mc/documents_presented.py": (".clayrune", ".clayrune"),
    "mc/hivemind_integration.py": (".clayrune",),
    "mc/memory.py": (".clayrune",),
    "mc/project_import_media.py": (".clayrune",),
    "mc/project_import_scan.py": (".clayrune",),
    "mc/project_sync.py": (".clayrune/", ".clayrune"),
    "mc/resume_cwd.py": (".clayrune", ".clayrune"),
    "mc/skills.py": (".clayrune",),
    "steward/core.py": (".clayrune",),
    "tools/smoke/dev_harness_server.py": (".clayrune/\n__pycache__/\n", ".clayrune", ".clayrune"),
    "tools/smoke/fixtures/team_create_proxy.py": (".clayrune",),
    "tools/worktree-sandbox/sandbox_test.py": (".clayrune/\n",),

    # Separately packaged remote code, human-owned fence and standalone tools.
    "mc_remote/attestation.py": (".clayrune",),
    "mc_remote/cloudflared.py": (".clayrune",),
    "mc_remote/cloudflared_update.py": (".clayrune",),
    "steward/fence.py": (".clayrune", ".clayrune"),
    "tools/agent-mail-keygen.py": (".clayrune",),
    "tools/mail-mcp/server.py": (".clayrune",),
    "tools/memory-eval/_checkout.py": (".clayrune",),
    "tools/memory-eval/memory_health.py": (".clayrune",),
    "tools/provider-live/survive_restart_proof.py": (".clayrune", ".clayrune", ".clayrune"),
    "tools/steward_role_migrate.py": (".clayrune",),
}

_LOCATION_LITERAL = re.compile(
    r"^(?:(?:~|\$HOME|\$\{HOME\}|%USERPROFILE%|%APPDATA%)/)?"
    r"(?:\.clayrune|MissionControl)(?:/|$)"
)


def test_storage_root_literals_have_one_owner(repo_root):
    roots = ("mc", "mc_remote", "mc_remote_iface", "steward", "tools", "installer")
    sources = [repo_root / "app.py", repo_root / "server.py"]
    for root in roots:
        for directory, subdirs, filenames in os.walk(repo_root / root):
            subdirs[:] = [name for name in subdirs
                          if not name.startswith(".") and name not in {"node_modules", "__pycache__"}]
            if Path(directory) == repo_root / "tools":
                # tools/_* is gitignored scratch that exists on one machine only.
                subdirs[:] = [name for name in subdirs if not name.startswith("_")]
                filenames = [name for name in filenames if not name.startswith("_")]
            sources.extend(Path(directory) / name for name in filenames if name.endswith(".py"))

    unexpected = []
    for path in sorted(sources):
        name = path.relative_to(repo_root).as_posix()
        if name == "mc/locations.py":
            continue
        source = path.read_text(encoding="utf-8-sig")
        if ".clayrune" not in source and "MissionControl" not in source:
            continue
        allowed = Counter(_ALLOWED.get(name, ()))
        for node in ast.walk(ast.parse(source, filename=name)):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if not _LOCATION_LITERAL.match(node.value.replace("\\", "/")):
                continue
            if allowed[node.value] <= 0:
                unexpected.append(f"{name}:{node.lineno} {node.value!r}")
            allowed[node.value] -= 1
    assert not unexpected, "Use mc.locations for storage roots:\n" + "\n".join(unexpected)
