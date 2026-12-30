"""Shared fixtures for the Clayrune main-app test suite.

Mirrors the shape of control_plane/tests/conftest.py (env-isolation +
in-memory stubs + a call recorder) but for the Flask app and github_sync.

Scope (deliberately small — IMPROVEMENT_PLAN_V2.md P1-5):
  - `repo_root`        : path to the repo, also put on sys.path
  - `tmp_data_dir`     : isolates MC_DATA_DIR so importing `server` and any
                         filesystem writes land in a throwaway temp dir
  - `fake_gh`          : a programmable, recording stand-in for the `gh` CLI
                         injected into github_sync.subprocess.run
  - `gs`               : the github_sync module, register()-wired to an
                         in-memory project store, with fake_gh active
  - `project_store`    : dict-backed {project_id: project} the gs fixture
                         loads/saves through

These work standalone-ish but pytest is the supported runner.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

# ── No test may start the operator's REAL remote tunnel ──────────────────────
# Since 2026-12-20 only server.boot() starts the connector; before that,
# `import mc_remote` (pulled in transitively by `import server`) did, in a
# daemon thread calling tunnel_supervisor.maybe_start(). The switch stays, for
# tests that boot a server. On a machine that already has a device
# enrolled, that starts a LIVE attestation loop: it re-attests to the control
# plane every ~5s for the REST OF THE PYTEST SESSION and shells out to
# `tasklist` from a NON-MAIN thread (cloudflared.reap_orphans).
#
# subprocess.run is a process global, so those foreign calls land inside any
# test that has it patched. Measured 2026-09-11: 62 such spawns in one suite
# run, the last of them in the file collected immediately before
# test_spawn_sites.py, which failed intermittently with KeyError('input')
# because calls[0] was the tunnel's tasklist rather than the oneshot() call it
# was asserting the prompt-injection fence on.
#
# MC_REMOTE_ENABLED is mc_remote's own documented kill switch
# (mc_remote/config.py) and must be set BEFORE mc_remote.config is imported —
# conftest is imported before any test module, so here is the only place it
# works. setdefault so an operator can still opt a run back in.
os.environ.setdefault("MC_REMOTE_ENABLED", "0")

# A server restart re-execs with MC_RESTART_FROM_PID set, and anything an older
# server spawned (an agent shell running this suite) may still carry it. The
# port-conflict guard reads it as "wait 15s for my parent to release the port",
# so a stale value turns stranger-holder tests into long waits. Tests that need
# it set it themselves with monkeypatch.
os.environ.pop("MC_RESTART_FROM_PID", None)

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Shared spawn/route fixtures are imported by several test modules. Their
# opt-in MCP dependency must be visible to every importing module as well.
from codex_mcp_fixture import codex_mcp_cli  # noqa: E402,F401

# ── pytest's temp root is per-USER, not per-checkout (MC-965) ────────────────
# `%TEMP%/pytest-of-<user>` is shared by every checkout and every worktree on
# the box, so concurrent agent runs land in one numbered-dir space and one run
# can garbage-collect another's dirs. Worse, it only takes one unremovable
# entry to break EVERY later run on the machine: measured 2026-09-22, a
# `pytest-current` symlink pointing at `..` had become unreadable (WinError 5
# on readlink AND on rmdir), so pytest's `cleanup_dead_symlinks` raised inside
# `pytest_sessionfinish` — every run since exited 1 with NO summary printed,
# whatever the tests actually did. Give each checkout its own root; pytest
# reads PYTEST_DEBUG_TEMPROOT at getbasetemp() time, so setting it here works
# and the numbered-dir/retention behaviour is unchanged.
if not os.environ.get("PYTEST_DEBUG_TEMPROOT"):
    import hashlib as _hashlib
    _tag = _hashlib.sha1(str(_REPO_ROOT).encode()).hexdigest()[:10]
    _temproot = Path(tempfile.gettempdir()) / f"clayrune-pytest-{_tag}"
    _temproot.mkdir(parents=True, exist_ok=True)
    os.environ["PYTEST_DEBUG_TEMPROOT"] = str(_temproot)

# ── ~/.clayrune is LIVE operator state; the suite gets its own (MC-965) ──────
# The operator-state resolver in mc.locations honours CLAYRUNE_HOME. Without it,
# measured 2026-09-22 with MC_LIVE_STATE_TRACE_READS=1, 60 reads across 15 test
# modules went to the operator's real dir — 52 of them to
# `incognito_sessions.json`, which the RUNNING Clayrune appends to every time a
# session is marked incognito. Those tests build agent context, and an entry
# there changes what gets injected, so their input was whatever the box had
# done that hour. Per-test monkeypatching cannot fix this: the reads happen in
# modules imported at collection.
os.environ.setdefault(
    "CLAYRUNE_HOME",
    str(Path(os.environ["PYTEST_DEBUG_TEMPROOT"]) / "clayrune-home"))
Path(os.environ["CLAYRUNE_HOME"]).mkdir(parents=True, exist_ok=True)

# Set the workspace fallback before collection. It stays in effect after a
# server reload or CONFIG replacement, and is inherited by test subprocesses.
# `from conftest import ...` runs this file a second time; keep the first folder.
if not os.path.isdir(os.environ.get("MC_TEST_PROJECTS_DIR", "")):
    _test_projects = tempfile.TemporaryDirectory(prefix="clayrune-test-projects-")
    os.environ["MC_TEST_PROJECTS_DIR"] = _test_projects.name

# ── the whole session runs against a THROWAWAY data root (MC-965) ───────────
# `server.py` binds CONFIG_PATH, DATA_DIR, SCHEDULES_PATH, the delegation
# SQLite db and ~20 more constants off `_DATA_ROOT` at IMPORT time, and in dev
# mode `_DATA_ROOT` is the repo root. 94 test modules `import server` at module
# level, so whichever one collection reaches first decides for the entire
# session — and it decided "the operator's live files". In an agent worktree
# `data/projects` and `data/uploads` are symlinks back into the main checkout,
# so even a throwaway worktree read the live records.
#
# The `tmp_data_dir` fixture cannot fix this (63 of the 94 use it): by the time
# a fixture runs, the module constants are already bound. MC_DATA_DIR has to be
# set before the first import, which is here.
#
# Measured 2026-09-22: with the root isolated, the full suite is 4251 passed /
# 12 skipped — identical to running against the live tree. Nothing in the suite
# wanted the operator's data; it was reading it by accident.
#
# `data/agent_reference` and `data/skills` are tracked REPO assets, not state,
# so they are copied in. Everything else starts empty, every run.
if not os.environ.get("MC_DATA_DIR"):
    import shutil as _shutil

    _iso_parent = Path(os.environ["PYTEST_DEBUG_TEMPROOT"])
    # PID-suffixed: two concurrent runs in one checkout must not share a root.
    _iso_root = _iso_parent / f"data-root-{os.getpid()}"
    _shutil.rmtree(_iso_root, ignore_errors=True)
    (_iso_root / "data").mkdir(parents=True, exist_ok=True)
    for _asset in ("agent_reference", "skills"):
        _src = _REPO_ROOT / "data" / _asset
        if _src.is_dir():
            _shutil.copytree(_src, _iso_root / "data" / _asset, dirs_exist_ok=True,
                             ignore=_shutil.ignore_patterns("_proposed", "_archive"))
    os.environ["MC_DATA_DIR"] = str(_iso_root)
    # Concurrent runs in this checkout share _iso_parent. Only collect roots
    # whose owning PID is gone; another live pytest still reads its root.
    # PID reuse conservatively retains a directory. Without psutil, retain
    # old roots rather than guessing (os.kill(pid, 0) is unsafe on Windows).
    try:
        import psutil as _psutil
    except ImportError:
        _psutil = None
    for _old in _iso_parent.glob("data-root-*"):
        _owner = _old.name.removeprefix('data-root-')
        if (_old != _iso_root and _owner.isdigit() and _psutil is not None
                and not _psutil.pid_exists(int(_owner))):
            _shutil.rmtree(_old, ignore_errors=True)

# ── No test may write the operator's LIVE state (MC-965) ─────────────────────
# Mechanism, roots and escape hatches: tests/live_state_guard.py. Installed
# HERE, at initial-conftest import, because server.py binds DATA_DIR /
# SCHEDULES_PATH / CONFIG_PATH off `_DATA_ROOT` at IMPORT time — a fixture that
# runs later is already too late for the module-level constants.
import live_state_guard as _live_guard  # noqa: E402

_live_guard.install()


@pytest.fixture(autouse=True)
def _no_live_state_writes():
    """Fail the test that (or whose leaked thread) wrote live operator state."""
    before = len(_live_guard.VIOLATIONS)
    yield
    new = _live_guard.VIOLATIONS[before:]
    if new:
        raise AssertionError("live operator state written:\n  " + "\n  ".join(new))


# ── No test may leave `server` (or any loaded module) shadowed (MC-1212, MC-1223) ──
# Mechanism and the incident: tests/import_shadow_guard.py. Hook wrappers, not a
# fixture: the check has to run after EVERY fixture's teardown (a
# monkeypatch.syspath_prepend is undone there), and at collection there is no
# fixture at all.
import import_shadow_guard as _shadow_guard  # noqa: E402
# Same wrappers, second job: method patches left on a shared runtime instance
# (monkeypatch's undo re-assigns a bound method onto the instance) are deleted
# again. Mechanism and the incident: tests/runtime_singleton_guard.py.
import runtime_singleton_guard as _runtime_guard  # noqa: E402
# Third and fourth: undo what a server reload rebinds, then fail the file that
# leaves shared state changed. tests/server_reload_state.py, shared_state_guard.py.
import server_reload_state as _reload_state  # noqa: E402
import shared_state_guard as _state_guard  # noqa: E402

_SHADOW_BEFORE = pytest.StashKey[tuple]()
_RUNTIME_BEFORE = pytest.StashKey[dict]()
_FILE_STATE = pytest.StashKey()


def pytest_collection_finish(session):
    _reload_state.preload_server()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    item.stash[_SHADOW_BEFORE] = (_shadow_guard.snapshot(),
                                  _shadow_guard.server_identity_problem() is None)
    item.stash[_RUNTIME_BEFORE] = _runtime_guard.snapshot()
    held = item.session.stash.get(_FILE_STATE, None)
    if held is None or held.path != item.location[0]:
        item.session.stash[_FILE_STATE] = _state_guard.capture(item.location[0])
    return (yield)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item, nextitem):
    try:
        result = yield
    except BaseException:
        # The teardown's own error is the one to report; still undo a new shadow.
        before, _ok = item.stash.get(_SHADOW_BEFORE, (None, False))
        _shadow_guard.check_and_repair(before, server_was_ok=False)
        _runtime_guard.restore(item.stash.get(_RUNTIME_BEFORE, None), item.nodeid)
        _state_guard.undo_reload(item.session.stash.get(_FILE_STATE, None))
        raise
    _runtime_guard.restore(item.stash.get(_RUNTIME_BEFORE, None), item.nodeid)
    _state_guard.undo_reload(item.session.stash.get(_FILE_STATE, None))
    before, server_was_ok = item.stash.get(_SHADOW_BEFORE, (None, False))
    problems = _shadow_guard.check_and_repair(before, server_was_ok=server_was_ok)
    if problems:
        raise _shadow_guard.ImportShadowLeak(
            _shadow_guard.message(problems, f"test {item.nodeid}"))
    if nextitem is None or nextitem.location[0] != item.location[0]:
        _state_guard.check(item.session.stash.get(_FILE_STATE, None))
        item.session.stash[_FILE_STATE] = None
    return result


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector):
    is_module = isinstance(collector, pytest.Module)
    before = _shadow_guard.snapshot() if is_module else None
    server_was_ok = is_module and _shadow_guard.server_identity_problem() is None
    report = yield
    if is_module:
        problems = _shadow_guard.check_and_repair(before, server_was_ok=server_was_ok)
        if problems and report.outcome == "passed":
            report.outcome = "failed"
            report.longrepr = _shadow_guard.message(
                problems, f"importing {collector.nodeid}")
    return report


@pytest.fixture(autouse=True)
def _desk_oauth_reads_no_real_vault(monkeypatch):
    """`mc.desk_oauth` decides signed-in / not from the vault's metadata. A test
    that did not set that up must read "no sign-in" (the legacy pasted-token path),
    never this machine's real vault: with X signed in, desk_publish/desk_accounts
    tests would otherwise change behaviour. Tests of the connector itself replace
    `_meta` with their own fake."""
    try:
        from mc import desk_oauth
    except Exception:
        return
    monkeypatch.setattr(desk_oauth, '_meta', lambda service, account_id=None: None)


@pytest.fixture(autouse=True)
def _desk_oauth_x_port_is_ephemeral(monkeypatch):
    """X's sign-in return address is a FIXED port (`desk_oauth.X_CALLBACK_PORT`,
    53682) and a port is machine-wide: every pytest run on this box (parallel agent
    worktrees run the Desk suite at once) and a live Clayrune mid-sign-in all bind
    the same one. A test that took it lost the race to whichever process held it
    and got `port_busy`, a different test each run (2026-10-29: two other agents'
    Desk suites were holding 53682 while these failed). Port 0 = the OS picks a free
    one per flow; the flow's redirect follows the port actually bound. A test of the
    busy-port refusal sets its own port."""
    try:
        from mc import desk_oauth
    except Exception:
        return
    monkeypatch.setattr(desk_oauth, 'X_CALLBACK_PORT', 0)


@pytest.fixture(autouse=True)
def _no_inherited_unattended_launch_marker(monkeypatch):
    """A dispatched agent runs with CLAYRUNE_LAUNCHED_UNATTENDED=1, and
    steward/fence.py arms on it when the server lookup is unavailable. Inherited
    into pytest, it armed the fence in every test expecting an attended session:
    12 fence tests failed whenever the suite ran inside a dispatched agent and
    passed in a manual chat. Tests that want it set it themselves."""
    monkeypatch.delenv('CLAYRUNE_LAUNCHED_UNATTENDED', raising=False)


@pytest.fixture(autouse=True)
def _stub_claude_fence_self_test(request, monkeypatch):
    """Every UNATTENDED Claude spawn self-tests the fence first
    (mc/fence_fail_closed.launch_cmd) by running a real subprocess. Dozens of
    spawn-path tests swap subprocess.Popen for a fake and dispatch with an
    unattended trigger_type; the self-test would run through that fake and
    refuse the launch. Stubbed to pass; the one file that exercises the real
    self-test sets REAL_FENCE_SELF_TEST = True at module level."""
    if getattr(request.module, 'REAL_FENCE_SELF_TEST', False):
        return
    try:
        from mc import fence_fail_closed
    except Exception:
        return
    monkeypatch.setattr(fence_fail_closed, 'claude_fence_self_test',
                        lambda **k: (True, 'stubbed by tests/conftest.py'))


@pytest.fixture(autouse=True)
def _no_real_repository_start_check(monkeypatch):
    """A saved Desk repository is started once after Save (mc/desk_connect/github_start_check.py,
    MC-1095). In a test that gate process would read this machine's REAL approval store and Vault,
    not the test's monkeypatched ones. Stubbed to a working answer; the check's own tests keep a
    reference to the real `handshake` taken at import."""
    try:
        from mc.desk_connect import github_start_check
    except Exception:
        return
    monkeypatch.setattr(github_start_check, 'handshake',
                        lambda argv, cwd, deadline_s=0, scrub=None: {'ok': True, 'tools': 0, 'server': 'conftest stub'})


def stub_codex_auth_state(monkeypatch, state=('not_logged_in', None)):
    """Stop a test from asking the operator's real Codex CLI who is signed in.

    `CodexRuntime._codex_auth_state` shells out to `codex login status`
    (mc/agent_runtime.py, 3195f02 -- a correct product fix: a bare
    OPENAI_API_KEY is not bearer auth, so the badge has to ask the CLI). Any
    test that hits `GET /api/providers` therefore spawns the REAL codex.CMD
    and trips the CLI guard below: measured 2026-09-23 on pristine master,
    `tests/test_agent_routes.py -k providers_endpoint` plus
    test_vision_bridge gives "7 passed, 7 errors", every error an ERROR at
    teardown. Those assertions never look at the answer -- they were reading
    the box's live sign-in state for nothing, and the result differed between
    a signed-in box and a signed-out one.

    NOT autouse, on purpose: tests/test_provider_runtimes.py tests this exact
    method and must see the real implementation. Call it from a module-level
    autouse fixture in the files that only need the endpoint to answer.
    """
    from mc.agent_runtime import CodexRuntime
    monkeypatch.setattr(CodexRuntime, '_codex_auth_state',
                        lambda self: state, raising=False)


# Mirrors the live ~/.codex/models_cache.json shape as of codex-cli 0.155.1
# (2026-09-23): 'list' entries in priority order, plus two 'hide' entries that
# must never reach the picker.
_LIVE_CODEX_CACHE_MODELS = [
    {'slug': 'gpt-6-astra', 'display_name': 'GPT-6-Astra', 'visibility': 'list', 'priority': 1},
    {'slug': 'gpt-6-sol', 'display_name': 'GPT-6-Sol', 'visibility': 'list', 'priority': 2},
    {'slug': 'gpt-6-luna', 'display_name': 'GPT-6-Luna', 'visibility': 'list', 'priority': 3},
    {'slug': 'gpt-reserve', 'display_name': 'GPT-Reserve', 'visibility': 'hide', 'priority': 3},
    {'slug': 'gpt-5.6-sol', 'display_name': 'GPT-5.6-Sol', 'visibility': 'list', 'priority': 4},
    {'slug': 'gpt-5.6-terra', 'display_name': 'GPT-5.6-Terra', 'visibility': 'list', 'priority': 7},
    {'slug': 'gpt-5.6-luna', 'display_name': 'GPT-5.6-Luna', 'visibility': 'list', 'priority': 8},
    {'slug': 'gpt-5.5', 'display_name': 'GPT-5.5', 'visibility': 'list', 'priority': 12},
    {'slug': 'codex-auto-review', 'display_name': 'Codex Auto Review', 'visibility': 'hide', 'priority': 43},
]


def stub_codex_models_cache(monkeypatch, tmp_path, models=_LIVE_CODEX_CACHE_MODELS, *, missing=False):
    """Point CodexRuntime.model_choices() at a throwaway fixture file instead
    of the operator's real ~/.codex/models_cache.json (AGENT_RULES.md: tests
    must not read live operator state). `missing=True` simulates no cache file
    at all, to exercise the static-fallback path; `models=None` writes a
    fixture with an empty/malformed `models` field for the same purpose.
    """
    from mc.agent_runtime import CodexRuntime
    path = tmp_path / 'codex_models_cache_fixture.json'
    if not missing:
        payload = {'models': models} if models is not None else {'models': 'not-a-list'}
        path.write_text(json.dumps(payload), encoding='utf-8')
    monkeypatch.setattr(CodexRuntime, '_model_cache_path', lambda self: path, raising=False)
    CodexRuntime._model_cache.clear()
    return path


# ── No test may launch a REAL model CLI ──────────────────────────────────────
# Precedent: af7e0a3 (pytest spawned a real `claude auth login`). Measured
# 2026-09-18: a daemon `_do_respawn` thread leaked out of a rollover test
# (tests/test_midturn_rollover.py), outlived its monkeypatched subprocess.Popen,
# and launched the real claude.exe with the production flag set
# (--dangerously-skip-permissions) plus a handoff prompt on stdin — 5 of 10
# runs. Patching `Popen.__init__` (not the module attribute) catches every route
# in: subprocess.run/check_output, a Popen reference captured before a test
# patched it, and threads that outlive their test. Tests that install a fake
# `subprocess.Popen` never reach this. An attempt raises AND is recorded,
# because the caller is often a daemon thread whose `except Exception` would
# swallow the raise; the autouse fixture below turns every record into a test
# failure and `pytest_sessionfinish` catches the ones that land after teardown.
# MC_LIVE_CLI_TESTS=1 opts a run back in (the MC_LIVE_AUTH_TESTS precedent).
# One entry per runtime in mc.agent_runtime's registry (kiro's binary is
# `kiro-cli`, or `kiro`); tests/test_no_real_cli_guard.py pins the set to it.
_REAL_CLI_NAMES = frozenset({"claude", "codex", "gemini", "qwen",
                             "opencode", "goose", "aider", "kiro", "kiro-cli"})
_REAL_CLI_ATTEMPTS: list[str] = []


class RealCliSpawnBlocked(Exception):
    """A test tried to launch a real model CLI."""


def _cli_argv0(args) -> str:
    if isinstance(args, (str, bytes, os.PathLike)):
        first = os.fsdecode(args).strip().split(None, 1)
        first = first[0] if first else ""
    else:
        try:
            first = os.fsdecode(args[0]) if args else ""
        except (TypeError, IndexError):
            first = ""
    name = os.path.basename(first.strip("\"'")).lower()
    return name.rsplit(".", 1)[0] if "." in name else name


# A shell or terminal wrapper whose real target is a model CLI further along the
# command: `start "" cmd /k "\"...\\gemini.CMD\""` (agent_routes.
# _launch_terminal_for_binary on win32) has argv0 `start`, so the argv0 check
# alone let a real sign-in window through (2026-11-18, three gemini windows a day
# from full suite runs). Only these wrappers are scanned, so an ordinary command
# that merely mentions a CLI name in an argument is not refused.
_CLI_WRAPPERS = frozenset({"start", "cmd", "osascript", "powershell", "pwsh",
                           "sh", "bash", "x-terminal-emulator", "gnome-terminal",
                           "konsole", "xfce4-terminal", "xterm"})
_WRAPPED_CLI_RE = re.compile(
    r"(?:^|[\\/\s\"'])(?:" + "|".join(sorted(_REAL_CLI_NAMES)) +
    r")(?:\.(?:exe|cmd|bat|ps1))?(?=$|[\s\"'])", re.IGNORECASE)


def _wrapped_cli(args) -> bool:
    if _cli_argv0(args) not in _CLI_WRAPPERS:
        return False
    if isinstance(args, (str, bytes, os.PathLike)):
        text = os.fsdecode(args)
    else:
        try:
            text = " ".join(os.fsdecode(a) for a in args)
        except TypeError:
            return False
    return bool(_WRAPPED_CLI_RE.search(text))


def _is_version_probe(args) -> bool:
    """`<cli> --version` is the provider-detection probe (test_providers_endpoint_ok
    runs it against every installed vendor). It starts no model session."""
    if isinstance(args, (str, bytes, os.PathLike)):
        parts = os.fsdecode(args).split()
    else:
        try:
            parts = [os.fsdecode(a) for a in args]
        except TypeError:
            return False
    return len(parts) == 2 and parts[1] in ("--version", "-v", "-V")


def _install_real_cli_guard() -> None:
    import subprocess
    if getattr(subprocess.Popen.__init__, "_mc_cli_guard", False):
        return
    real_init = subprocess.Popen.__init__

    def guarded_init(self, args, *a, **kw):
        if ((_cli_argv0(args) in _REAL_CLI_NAMES or _wrapped_cli(args))
                and not _is_version_probe(args)
                and os.environ.get("MC_LIVE_CLI_TESTS") != "1"):
            import threading
            msg = (f"{os.environ.get('PYTEST_CURRENT_TEST', '-')} | thread "
                   f"{threading.current_thread().name} | {str(args)[:200]}")
            _REAL_CLI_ATTEMPTS.append(msg)
            raise RealCliSpawnBlocked(
                "a test tried to launch a real model CLI (blocked by "
                f"tests/conftest.py; set MC_LIVE_CLI_TESTS=1 to allow): {msg}")
        return real_init(self, args, *a, **kw)

    guarded_init._mc_cli_guard = True
    subprocess.Popen.__init__ = guarded_init


_install_real_cli_guard()


# The Popen guard above cannot see a CLI the supervisor shim starts: with
# `agent_survive_restart_enabled` ON, `mc.agent_shim_client.launch` writes the
# argv into spec.json and `spawn_detached` starts Python -> trampoline -> shim,
# and the SHIM execs the CLI in a fresh interpreter this conftest never ran in
# (MC-1150 P3 review: the flag-ON Mode B interrupt and Mode A mid-turn roll
# reached a real `claude` this way). The last place the argv is still visible
# to the test process is the spec the launch just wrote, so refuse there.
# Same opt-in, same record list, same failure path as the Popen guard.
def _install_real_shim_cli_guard() -> None:
    from mc import agent_shim_client as client
    if getattr(client.spawn_detached, "_mc_cli_guard", False):
        return
    real_spawn = client.spawn_detached

    def guarded_spawn(sdir, *a, **kw):
        spec = client.read_json(os.path.join(os.fspath(sdir), "spec.json")) or {}
        argv = spec.get("argv") or []
        if (argv and _cli_argv0(argv) in _REAL_CLI_NAMES and not _is_version_probe(argv)
                and os.environ.get("MC_LIVE_CLI_TESTS") != "1"):
            import threading
            msg = (f"{os.environ.get('PYTEST_CURRENT_TEST', '-')} | thread "
                   f"{threading.current_thread().name} | shim spec argv "
                   f"{str(argv)[:200]} mode={spec.get('mode')}")
            _REAL_CLI_ATTEMPTS.append(msg)
            raise RealCliSpawnBlocked(
                "a test tried to launch a real model CLI under the supervisor shim "
                f"(blocked by tests/conftest.py; set MC_LIVE_CLI_TESTS=1 to allow): {msg}")
        return real_spawn(sdir, *a, **kw)

    guarded_spawn._mc_cli_guard = True
    client.spawn_detached = guarded_spawn


_install_real_shim_cli_guard()


@pytest.fixture
def survive_restart_off(monkeypatch):
    """Pin `agent_survive_restart_enabled` OFF for a test that asserts on the
    plain `subprocess.Popen` its call site makes. The flag is read from the
    operator's live config, so a test that mocks Popen and does not pin it
    would, with the flag ON, bypass its own mock and run the real CLI under a
    shim. Flag-ON behaviour is covered by tests that set the flag themselves
    and run an owned stand-in CLI (tests/fake_claude_streamjson.py)."""
    from mc import state
    monkeypatch.setitem(state.CONFIG, "agent_survive_restart_enabled", False)


@pytest.fixture(autouse=True)
def _no_real_cli_spawn():
    """Fail the test that (or whose leaked thread) tried to launch a real CLI."""
    before = len(_REAL_CLI_ATTEMPTS)
    yield
    new = _REAL_CLI_ATTEMPTS[before:]
    if new:
        raise AssertionError("real model CLI launch attempted:\n  " + "\n  ".join(new))


@pytest.fixture(autouse=True)
def _isolated_codex_models_cache(tmp_path, monkeypatch):
    """CodexRuntime.model_choices() reads the operator's REAL
    ~/.codex/models_cache.json, which the Codex CLI rewrites whenever OpenAI
    ships a model — so any test touching the Codex catalog (model_supported,
    is_stale_pin, latest_for) would change verdict on a vendor release. Every
    test starts pointed at a path that does not exist (static fallback); a
    test that wants the live-cache path calls stub_codex_models_cache()."""
    _ar = sys.modules.get('mc.agent_runtime')
    if _ar is None:
        yield
        return
    missing = tmp_path / 'no_codex_models_cache.json'
    monkeypatch.setattr(_ar.CodexRuntime, '_model_cache_path',
                        lambda self=None: missing, raising=False)
    _ar.CodexRuntime._model_cache.clear()
    yield
    _ar.CodexRuntime._model_cache.clear()


@pytest.fixture(autouse=True)
def _isolated_claude_model_catalog(tmp_path, monkeypatch):
    """Same reason for the list Claude Code downloads (mc/claude_model_catalog.py):
    every test starts without one. The file is still read lazily, so the module is
    imported here even when the test itself never does."""
    from mc import claude_model_catalog
    missing = tmp_path / 'no_claude_model_catalog'
    monkeypatch.setattr(claude_model_catalog, 'catalog_dir', lambda: missing)


@pytest.fixture(autouse=True)
def _isolated_doc_write_cache_file(tmp_path):
    """list_written_markdown() warms from, and debounce-saves to,
    ~/.clayrune/doc_write_cache.json. A test must never read the operator's
    real cache (stale entries would answer for synthetic transcripts) nor
    write into it. Every test gets a private file and a not-yet-loaded store."""
    # Import, never sys.modules.get: a test that imports the store later would
    # otherwise run against the real file.
    import mc.doc_write_cache_store as _st
    between_tests = _st.CACHE_FILE
    _st.reset_for_tests(tmp_path / 'doc_write_cache.json')
    yield
    _st.reset_for_tests(between_tests)


@pytest.fixture(autouse=True)
def _isolated_allowance_state():
    """Importing server.py wires mc.allowance_state to the REAL
    data/allowance_state.json, so a vendor that is genuinely out of quota on
    the box running the suite (Codex, 2026-09-19) made unrelated dispatch
    tests raise "out of allowance". Every test starts with empty, unwired
    allowance state; a test that needs some sets it itself."""
    # Imported lazily from sys.modules, never with `from mc import ...`: a
    # fresh import inside a fixture broke subprocess handle inheritance under
    # pytest capture on Windows (DuplicateHandle -> WinError 50, measured
    # 2026-09-19 in test_system_update_frozen / test_uninstallers). If the
    # module was never imported, no test can be reading its state anyway.
    _as = sys.modules.get('mc.allowance_state')
    if _as is None:
        yield
        return
    saved = (_as.STATE_PATH, _as._STATE)
    _as.STATE_PATH, _as._STATE = None, {}
    yield
    _as.STATE_PATH, _as._STATE = saved


@pytest.fixture(autouse=True)
def _isolated_incognito_registry(tmp_path, monkeypatch):
    """The suite's CLAYRUNE_HOME (set above) is shared by every test and is
    never emptied between runs, so `incognito_sessions.json` there kept every
    mark any test had ever made. Since 2026-12-01 an incognito session marks
    ALL its ids, and memory readers skip a marked row: a dispatch test that
    ran an incognito chat with transcript id `c1` took `c1` out of memory for
    every later test (tests/test_habit_report.py's reconciler tests saw
    nothing to scribe). Every test starts with its own empty registry."""
    # sys.modules, never a fresh import: see `_isolated_allowance_state`.
    _reg = sys.modules.get('mc.incognito_registry')
    if _reg is not None:
        _reg._pending.clear()
        # ... and what the process last read: a registry file a test removes
        # is answered from there (a file lost under a running server), which
        # would hand this test the previous test's marks.
        _reg._last_good.clear()
    suite_home = os.environ.get('CLAYRUNE_HOME')
    _ar = sys.modules.get('mc.agent_runtime')
    if _ar is None:
        # Nothing to redirect yet. A test that imports the runtime later reads
        # the suite's file, so it must not inherit an earlier run's marks.
        # Only ever the suite's own throwaway home, never an operator's.
        if suite_home and Path(suite_home).is_relative_to(os.environ['PYTEST_DEBUG_TEMPROOT']):
            (Path(suite_home) / 'incognito_sessions.json').unlink(missing_ok=True)
        yield
        return
    real_path = _ar._incognito_registry_path
    private = tmp_path / 'incognito_sessions.json'

    def _path():
        # A test that moves CLAYRUNE_HOME itself gets the registry it asked for.
        if os.environ.get('CLAYRUNE_HOME') != suite_home:
            return real_path()
        return private

    monkeypatch.setattr(_ar, '_incognito_registry_path', _path)
    yield


def pytest_sessionfinish(session, exitstatus):
    # A leaked thread can fire after the last test's teardown; nothing else sees it.
    if _REAL_CLI_ATTEMPTS and session.exitstatus == 0:
        session.exitstatus = 1
        print("\nreal model CLI launch attempted after test teardown:\n  "
              + "\n  ".join(_REAL_CLI_ATTEMPTS))
    if _live_guard.VIOLATIONS or _live_guard.READS or _live_guard.VENDOR_WRITES:
        _live_guard.dump()
        if _live_guard.VIOLATIONS and session.exitstatus == 0:
            session.exitstatus = 1


# Make the app modules importable when running `pytest` from anywhere.
sys.path.insert(0, str(_REPO_ROOT))

# Between tests the doc-write cache points into the suite's throwaway home, so a
# late debounced save never reaches ~/.clayrune.
import mc.doc_write_cache_store as _doc_cache_store  # noqa: E402

_doc_cache_store.CACHE_FILE = Path(os.environ["CLAYRUNE_HOME"]) / "doc_write_cache.json"


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return _REPO_ROOT


@pytest.fixture
def tmp_data_dir(tmp_path, monkeypatch):
    """Point MC_DATA_DIR at a throwaway dir.

    server.py does `DATA_DIR.mkdir(...)` etc. at import time off _DATA_ROOT,
    which is `os.environ['MC_DATA_DIR']` when set. Setting this BEFORE server
    is imported keeps the real ./data tree untouched.
    """
    d = tmp_path / "mc_data"
    d.mkdir()
    monkeypatch.setenv("MC_DATA_DIR", str(d))
    # Avoid colliding with a running instance's port if anything reads it.
    monkeypatch.setenv("MC_PORT", "0")
    return d


# ─── Fake gh CLI ─────────────────────────────────────────────────────────────


class _CompletedProcess:
    """Minimal stand-in for subprocess.CompletedProcess."""

    def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeGh:
    """Programmable, recording replacement for `gh` via subprocess.run.

    Usage in a test::

        fake_gh.on(["issue", "list"], stdout=json.dumps([...]))
        fake_gh.on(["issue", "create"], stdout="https://github.com/o/r/issues/7")
        ...
        assert fake_gh.count(["issue", "close"]) == 0

    Matching: a handler registered with prefix tokens matches if those tokens
    appear in order anywhere in the gh argv (after the leading 'gh'). Last
    registered matching handler wins, so tests can override defaults.
    """

    def __init__(self):
        self.calls: list[list[str]] = []          # full argv incl. 'gh'
        self._handlers: list[tuple[list[str], object]] = []

    # -- configuration -------------------------------------------------------

    def on(self, match: list[str], *, returncode: int = 0,
           stdout: str = "", stderr: str = "", callback=None):
        """Register a response for argv containing `match` tokens in order.

        `callback(argv) -> (returncode, stdout, stderr)` takes precedence and
        lets a test vary the response per call (e.g. unique issue numbers).
        """
        self._handlers.append((list(match), callback or (returncode, stdout, stderr)))
        return self

    # -- query ---------------------------------------------------------------

    def _argv_matches(self, match: list[str], argv: list[str]) -> bool:
        i = 0
        for tok in argv:
            if i < len(match) and tok == match[i]:
                i += 1
        return i == len(match)

    def count(self, match: list[str]) -> int:
        return sum(1 for c in self.calls if self._argv_matches(match, c[1:]))

    def calls_matching(self, match: list[str]) -> list[list[str]]:
        return [c for c in self.calls if self._argv_matches(match, c[1:])]

    # -- the subprocess.run shim --------------------------------------------

    def run(self, cmd, **kwargs):
        argv = list(cmd)
        self.calls.append(argv)
        gh_args = argv[1:] if argv and argv[0] == "gh" else argv
        # Last matching handler wins.
        for match, resp in reversed(self._handlers):
            if self._argv_matches(match, gh_args):
                if callable(resp):
                    rc, out, err = resp(argv)
                else:
                    rc, out, err = resp
                return _CompletedProcess(rc, out, err)
        # Unconfigured gh call → empty success (mirrors `gh` with no output).
        return _CompletedProcess(0, "", "")


@pytest.fixture
def fake_gh(monkeypatch):
    from mc import github_sync
    fg = FakeGh()
    monkeypatch.setattr(github_sync.subprocess, "run", fg.run)
    return fg


@pytest.fixture
def project_store() -> dict:
    return {}


@pytest.fixture
def gs(fake_gh, project_store, monkeypatch):
    """github_sync, register()-wired to the in-memory project_store.

    Rate limit + per-project lock state are module globals; clear them so
    tests don't interfere with each other.
    """
    from mc import github_sync
    importlib.reload(github_sync)
    # fake_gh patched the pre-reload module; re-patch the fresh one.
    fg = fake_gh
    monkeypatch.setattr(github_sync.subprocess, "run", fg.run)

    activity_log: list[tuple[str, str]] = []

    def _log_activity(pid, msg):
        activity_log.append((pid, msg))

    def _load_project(pid):
        p = project_store.get(pid)
        return json.loads(json.dumps(p)) if p is not None else None

    def _save_project(pid, project):
        project_store[pid] = json.loads(json.dumps(project))

    _now = ["2026-05-17T00:00:00Z"]

    def _now_iso():
        return _now[0]

    github_sync.register(
        popen_flags=0,
        startupinfo=None,
        log_activity=_log_activity,
        load_project=_load_project,
        save_project=_save_project,
        now_iso=_now_iso,
    )
    github_sync._activity_log = activity_log   # test introspection
    github_sync._set_now = lambda s: _now.__setitem__(0, s)
    return github_sync


@pytest.fixture(autouse=True)
def _desk_publish_username_cache_empty():
    """`desk_publish` keeps the X handle per account for the life of the process
    (one `/2/users/me` per account, not per post). Tests fake the handle with
    different names under the same account key, so each starts with no cache."""
    try:
        from mc import desk_publish
    except Exception:
        yield
        return
    desk_publish._username_cache.clear()
    yield


@pytest.fixture(autouse=True)
def _codex_live_usage_never_spawns(monkeypatch):
    """The usage bar asks the real `codex app-server` when its rollout sample
    is stale (mc/codex_live_usage.py). Fixture rollouts here are dated in the
    past, so without this every usage test would spawn the operator's codex.
    Tests of the live path set their own `_read_snapshot`."""
    try:
        from mc import codex_live_usage
    except Exception:
        yield
        return
    codex_live_usage.reset_for_tests()
    monkeypatch.setattr(codex_live_usage, "_read_snapshot", lambda: None)
    yield
    codex_live_usage.reset_for_tests()


@pytest.fixture(autouse=True)
def _claude_live_usage_never_spawns(monkeypatch):
    """The usage route starts the operator's `claude` when it has no recent
    reading (mc/claude_live_usage.py). Tests of that path set their own answer."""
    try:
        from mc import claude_live_usage
    except Exception:
        yield
        return
    claude_live_usage.reset_for_tests()
    monkeypatch.setattr(claude_live_usage, "_run_usage_command", lambda: None)
    yield
    claude_live_usage.reset_for_tests()


@pytest.fixture(autouse=True)
def _browser_operate_starts_disabled(monkeypatch):
    from mc import browser_operate, browser_operate_auth
    monkeypatch.setattr(browser_operate, '_enabled', False)
    monkeypatch.setattr(browser_operate, '_epoch', 0)
    monkeypatch.setattr(browser_operate, '_grants', {})
    monkeypatch.setattr(browser_operate_auth, '_verifier', None)
    monkeypatch.setattr(browser_operate_auth, '_cookie_secret', '')


@pytest.fixture
def browser_policy_auth(tmp_path, monkeypatch):
    """Pin an isolated verifier for tests that write a browser policy directly."""
    from mc import browser_operate_auth
    from mc.blueprints import local_auth

    path = tmp_path / 'browser-policy-auth.json'
    record = {'pw_salt': 'ab' * 16, 'pw_hash': 'cd' * 32}
    path.write_text(json.dumps(record), encoding='utf-8')
    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', path)
    monkeypatch.setattr(browser_operate_auth, '_verifier', browser_operate_auth._read(record))
