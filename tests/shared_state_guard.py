"""Fail the test file that leaves shared application state changed (MC-1299).

WHY THIS EXISTS
---------------
`state.CONFIG`, the environment and the globals of `server` and `mc.*` live for
the whole pytest process. A test that changes one and does not put it back makes
a later, unrelated file fail, and which file depends on the order.

WHAT IT CHECKS
--------------
Compares the state before a file's first test with the state after its last
teardown (all fixtures, `monkeypatch` included, are gone by then):

  1. the environment (pytest's own `PYTEST_*` excepted);
  2. `state.CONFIG` is the same dict with the same contents;
  3. `sys.modules['server']` is the same object;
  4. every global of `server` and `mc.*` is bound to the same object (equal
     is enough for strings, numbers, paths and tuples), and none was added or
     removed;
  5. the chat, browser, terminal, hivemind, pending-launch and tracked-process
     registries in `mc.state` gained and lost no entry.

NOT checked: what a list, dict or set held by some other module global
contains. Those are mostly caches and locks that are meant to fill.

The failure is raised on the file's last test and names the file and each name.
Reported names are then put back, so one leak costs one red.

Before the comparison, `wiring_state.py` puts back what the app's own seams
(`wire()`, `register()`, `configure()`) and lazy caches changed.

`ALLOWED` is the list of names a file may leave changed, each with its reason.
Add to it only for state that is meant to outlive a test; a test that sets a
value uses `monkeypatch`, and a server reload is undone by
`server_reload_state.py`.

`MC_STATE_GUARD_REPORT=<file>` lists the findings there instead of failing.
"""
from __future__ import annotations

import fnmatch
import os
import sys
import types

import server_reload_state as _reload_state
import wiring_state as _wiring

_REPORT = os.environ.get("MC_STATE_GUARD_REPORT", "").strip()

# (pattern over "module.name" / "env[KEY]" / "CONFIG[key]", reason)
ALLOWED: tuple = (
    ("mc.run_ledger_spawn_watch._installed",
     "an audit hook cannot be removed; resetting the flag would add a second one"),
    ("mc.blueprints.browser_routes._swept_orphans",
     "once-per-process latch; resetting it would let a later test sweep profiles again"),
    ("mc.cli_health_version._generation",
     "a counter that only moves forward, so older cached answers stay invalid"),
    ("mc.agent_log_version._last_epoch",
     "a process-wide cursor floor that advances even when tests replace a live chat"),
)

_REGISTRIES = ("agent_sessions", "browser_sessions", "pending_launches",
               "terminal_sessions", "tracked_processes", "_hivemind_sessions")
_BY_VALUE = (str, int, float, bytes, tuple, frozenset, os.PathLike, type(None))


class SharedStateLeak(AssertionError):
    """A test file left shared application state changed."""


class FileState:
    def __init__(self, path: str):
        self.path = path
        self.snap = _reload_state.capture()
        self.registries = _registries()


def capture(path: str) -> FileState:
    return FileState(path)


def undo_reload(held: FileState | None) -> None:
    """After each test: a server or module reload goes back to the file's start."""
    if held is not None:
        _reload_state.restore(held.snap)


def _registries() -> dict:
    state = sys.modules.get("mc.state")
    return {n: dict(getattr(state, n, {})) for n in _REGISTRIES}


def _same(before, after) -> bool:
    if before is after:
        return True
    if type(before) is type(after) and isinstance(before, _BY_VALUE):
        try:
            return bool(before == after)
        except Exception:
            return False
    return False


def _allowed(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern, _why in ALLOWED)


def _short(v) -> str:
    try:
        text = repr(v)
    except Exception:
        text = f"<{type(v).__name__}>"
    return text if len(text) <= 80 else text[:36] + " ... " + text[-36:]


def findings(before: FileState) -> list:
    """[(name, description, undo or None)] for everything left changed."""
    snap = before.snap
    out = []

    env = _reload_state.env_now()
    for key in sorted(set(snap.env) | set(env)):
        old, new = snap.env.get(key), env.get(key)
        if old != new:
            # Values are not printed: an environment holds credentials.
            what = "added" if old is None else "removed" if new is None else "changed"
            out.append((f"env[{key}]", f"env[{key}] {what}", _env_undo(key, old)))

    state = sys.modules.get("mc.state")
    config = getattr(state, "CONFIG", None)
    if snap.config is not None and config is not snap.config:
        out.append(("mc.state.CONFIG", "mc.state.CONFIG is a different dict", None))
    elif isinstance(config, dict):
        for key in sorted(set(config) | set(snap.config_items), key=str):
            if (key in config) != (key in snap.config_items) or (
                    key in config and config[key] != snap.config_items[key]):
                out.append((f"CONFIG[{key}]", f"state.CONFIG[{key!r}] changed",
                            _item_undo(config, snap.config_items, key)))

    if snap.server is not None and sys.modules.get("server") is not snap.server:
        out.append(("sys.modules.server", "sys.modules['server'] is a different module",
                    _item_undo(sys.modules, {"server": snap.server}, "server")))

    for mod_name, (mod, saved) in sorted(snap.modules.items()):
        live = mod.__dict__
        for key in sorted(set(saved) | set(live)):
            if key.startswith("__") or (mod_name == "mc.state" and key == "CONFIG"):
                continue
            name = f"{mod_name}.{key}"
            if key not in live:
                out.append((name, f"{name} removed", _item_undo(live, saved, key)))
            elif key not in saved:
                if not isinstance(live[key], types.ModuleType):
                    out.append((name, f"{name} added", _item_undo(live, saved, key)))
            elif not _same(saved[key], live[key]):
                out.append((name, f"{name} rebound {_short(saved[key])} -> {_short(live[key])}",
                            _item_undo(live, saved, key)))

    for reg, now in _registries().items():
        was = before.registries[reg]
        gained, lost = now.keys() - was.keys(), was.keys() - now.keys()
        if gained or lost:
            out.append((f"mc.state.{reg}",
                        f"mc.state.{reg} gained {sorted(map(str, gained))[:5]} "
                        f"lost {sorted(map(str, lost))[:5]}",
                        _registry_undo(reg, was, gained, lost)))

    return [f for f in out if not _allowed(f[0])]


def _env_undo(key, old):
    def undo():
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old
    return undo


def _registry_undo(reg, was, gained, lost):
    def undo():
        live = getattr(sys.modules["mc.state"], reg)
        for key in gained:
            live.pop(key, None)
        for key in lost:
            live[key] = was[key]
    return undo


def _item_undo(live: dict, saved: dict, key):
    def undo():
        if key in saved:
            live[key] = saved[key]
        else:
            live.pop(key, None)
    return undo


def check(before: FileState | None) -> None:
    """Raise (or, in report mode, record) what `before.path` left changed."""
    if before is None:
        return
    _wiring.put_back(before.snap.modules)
    found = findings(before)
    if not found:
        return
    for _name, _text, undo in found:
        if undo:
            undo()
    lines = [text for _name, text, _undo in found]
    if _REPORT:
        with open(_REPORT, "a", encoding="utf-8") as f:
            f.write(f"## {before.path}\n" + "".join(f"  {x}\n" for x in lines))
        return
    shown = lines[:20] + ([f"... and {len(lines) - 20} more"] if len(lines) > 20 else [])
    raise SharedStateLeak(
        f"{before.path} left shared state changed (tests/shared_state_guard.py):\n  "
        + "\n  ".join(shown)
        + "\nUse monkeypatch.setattr / setitem / setenv for what a test sets itself.")
