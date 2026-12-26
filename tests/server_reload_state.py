"""Put back what a server reload rebinds (MC-1299).

WHY THIS EXISTS
---------------
Dozens of fixtures point the app at a temp dir by running `server.py` again:
`importlib.reload(server)`, or `sys.modules.pop('server')` and a fresh import.
That rebinds `state.CONFIG` to a new dict, every path constant in `server`, and,
through the `wire()` / `register()` calls, globals all over `mc.*`. Nothing put
them back, so every later test in the same process ran against a finished
test's temp folder.

WHAT IT DOES
------------
`capture()` before a file's first test keeps a shallow copy of the namespace of
`server` and every loaded `mc` module, plus `state.CONFIG` and the environment.
`restore()` after each test's fixtures are torn down does nothing unless `server`
was run again (or replaced) since. If it was, every name is bound to the SAME
object it held at the file's start, so `from mc.x import y` references and the
CONFIG dict stay identical, not merely equal. One snapshot per file, not per
test: a per-test copy cost about 3% of a run.

It runs from conftest's teardown hook rather than from a fixture because
`monkeypatch` undoes after ordinary fixtures finalize: restoring earlier would
let that undo write the reloaded values back.

A module other than `server` that is reloaded gets its own namespace back the
same way.

Changes made without a reload are not covered here: `wiring_state.py` handles the
app's seams and caches, tests use `monkeypatch` for what they set by hand, and
`shared_state_guard.py` reports the rest.
"""
from __future__ import annotations

import copy
import os
import sys
import types

_ENV_IGNORE = ("PYTEST_",)


def app_modules() -> dict:
    """{name: module} for `server`, `mc` and every loaded `mc.*`."""
    return {name: mod for name, mod in list(sys.modules.items())
            if mod is not None
            and (name == "server" or name == "mc" or name.startswith("mc."))}


def _still_loading(mod) -> bool:
    """Another thread is in the middle of importing it. Its namespace is half
    filled, so as a "before" copy it would report, then delete, the rest."""
    return bool(getattr(mod.__dict__.get("__spec__"), "_initializing", False))


def env_now() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith(_ENV_IGNORE)}


def _copy_value(v):
    try:
        return copy.deepcopy(v)
    except Exception:  # a lock or handle in CONFIG: keep the object itself
        return v


def _marker():
    """Changes exactly when `server` was run again or swapped."""
    mod = sys.modules.get("server")
    return mod, getattr(mod, "__dict__", {}).get("app")


class Snapshot:
    def __init__(self):
        self.server, self.app = _marker()
        self.modules = {name: (mod, dict(mod.__dict__))
                        for name, mod in app_modules().items()
                        if not _still_loading(mod)}
        state =sys.modules.get("mc.state")
        self.config = getattr(state, "CONFIG", None)
        self.config_items = ({k: _copy_value(v) for k, v in self.config.items()}
                             if isinstance(self.config, dict) else {})
        self.env = env_now()


def preload_server() -> None:
    """Import `server` before the first test, about a second once per run.

    Importing it wires every blueprint. When that first happened inside a test
    file, the file's "before" copy held unwired modules: putting it back left
    `server` imported but unwired, and the next file that used a route failed
    on a None. Which files import it cannot be read off the collected items: a
    fixture can come from another test file."""
    if "server" in sys.modules:
        return
    try:
        import server  # noqa: F401
    except Exception as e:  # the tests that need it report it themselves
        sys.modules.pop("server", None)
        print(f"[tests] server could not be imported before the run: {e!r}")


def capture() -> Snapshot:
    return Snapshot()


def server_was_rerun(snap: Snapshot) -> bool:
    if snap.server is None:
        return False  # nothing to put back: it was not imported yet
    mod, app = _marker()
    return mod is not snap.server or app is not snap.app


def _reloaded(snap: Snapshot) -> list:
    """Modules run again by `importlib.reload` (it assigns a new `__spec__`)."""
    return [(mod, saved) for mod, saved in snap.modules.values()
            if mod.__dict__.get("__spec__") is not saved.get("__spec__")]


def restore(snap: Snapshot) -> bool:
    """Put everything back if `server` was rerun since `capture()`. A reload of
    any other app module puts back just that module."""
    if snap is None:
        return False
    if snap.server is None or not server_was_rerun(snap):
        for mod, saved in _reloaded(snap):
            _restore_namespace(mod.__dict__, saved)
        return False
    sys.modules["server"] = snap.server
    for name, (mod, saved) in snap.modules.items():
        sys.modules.setdefault(name, mod)
        _restore_namespace(mod.__dict__, saved)
    if isinstance(snap.config, dict):
        _restore_config(snap.config, snap.config_items)
    _restore_env(snap.env)
    return True


def _restore_namespace(live: dict, saved: dict) -> None:
    for key, value in saved.items():
        if not key.startswith("__") and (key not in live or live[key] is not value):
            live[key] = value
    for key in [k for k in live if k not in saved and not k.startswith("__")]:
        # A submodule imported during the test binds itself on its package.
        if not isinstance(live[key], types.ModuleType):
            del live[key]


def _restore_config(config: dict, items: dict) -> None:
    for key in [k for k in config if k not in items]:
        del config[key]
    for key, value in items.items():
        if key not in config or config[key] != value:
            config[key] = value


def _restore_env(saved: dict) -> None:
    now = env_now()
    for key in now.keys() - saved.keys():
        os.environ.pop(key, None)
    for key, value in saved.items():
        if now.get(key) != value:
            os.environ[key] = value
