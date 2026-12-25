"""Put back app wiring and lazy caches a test file changed (MC-1299).

WHY THIS EXISTS
---------------
Tests point a module at test doubles through its own seam (`desk_routes.wire()`,
`github_sync.register()`, `delegation_waiting.configure()` and so on), and a
first use fills module caches. Neither is undone by a fixture, so the next file
ran with a finished test's fakes and temp paths.

WHAT IT DOES
------------
Once per file, after the last teardown, every name below that changed is bound
again to the object it held before the file's first test:

  * what a seam function rebinds. This is read from the source, not listed by
    hand: `global` names in a seam and in the helpers it calls, and
    `other_module.NAME = ...` assignments in them.
  * the caches in `LAZY`.

It waits for the end of the file so a module-scoped fixture that wires once
keeps working for every test in its file. A value a test sets by hand is not
covered: that is `monkeypatch`'s job, and `shared_state_guard.py` reports it.
"""
from __future__ import annotations

import ast
import functools
import sys
import types

SEAMS = frozenset({"wire", "register", "configure", "configure_spool", "init",
                   "bind_worker", "install_reader", "set_root",
                   "set_live_process_source"})

# Filled on first use and safe to fill again, so each file starts where the one
# before it did.
LAZY = {
    "mc.secrets_store": ("_forms_cache", "_last_key_use", "_exec_token",
                         "_unlocked_key", "_legacy_keyring_entry_cached",
                         "_lock_notified"),
    "mc.agent_mail_factory": ("_factory",),
    "mc.transform_sandbox": ("_cached",),
    "mc.desk_connect.registry": ("_cache",),
    "mc.desk_connect.mcp_catalogue": ("_cache",),
    "mc.desk_connect.purpose_verification": ("_loaded_from",),
    "mc.skill_watch": ("_skills",),
    "mc.workflows": ("_boot_adoption_done",),
    "mc.agent_shim_adopt": ("_CHECKPOINTER",),
    "mc.claude_model_catalog": ("_cache",),
    "mc.desk_keep_ready": ("_pass",),
    # What `stale_code.capture()` records when the server starts.
    "mc.stale_code": ("_app_dir", "_git", "_load_project", "_started_commit",
                      "_cache", "_cached_at"),
}


@functools.lru_cache(maxsize=None)
def _seam_writes(path: str) -> tuple:
    """(own global names, (module alias, name) pairs) the seams in `path` write."""
    try:
        with open(path, encoding="utf-8") as f:
            source = f.read()
        if not any(f"def {name}(" in source for name in SEAMS):
            return frozenset(), frozenset()
        tree = ast.parse(source)
    except (OSError, SyntaxError, ValueError):
        return frozenset(), frozenset()
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    todo = [name for name in funcs if name in SEAMS]
    seen, own, other = set(todo), set(), set()
    while todo:
        for node in ast.walk(funcs[todo.pop()]):
            if isinstance(node, ast.Global):
                own.update(node.names)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in funcs and node.func.id not in seen:
                    seen.add(node.func.id)
                    todo.append(node.func.id)
            elif (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)
                    and isinstance(node.value, ast.Name)):
                other.add((node.value.id, node.attr))
    return frozenset(own), frozenset(other)


def _wired_names(modules: dict) -> dict:
    """{module name: names to put back} for the modules in `modules`."""
    wanted: dict = {}
    for name, (mod, saved) in modules.items():
        path = getattr(mod, "__file__", None)
        if not (name.startswith("mc.") and path):
            continue
        own, other = _seam_writes(path)
        wanted.setdefault(name, set()).update(own)
        for alias, attr in other:
            target = saved.get(alias)
            if isinstance(target, types.ModuleType) and target.__name__ in modules:
                wanted.setdefault(target.__name__, set()).add(attr)
    for name, names in LAZY.items():
        wanted.setdefault(name, set()).update(names)
    return wanted


def put_back(modules: dict) -> None:
    """`modules` is `server_reload_state.Snapshot.modules` from the file's start."""
    for name, names in _wired_names(modules).items():
        if name not in modules:
            continue
        mod, saved = modules[name]
        live = mod.__dict__
        for key in names:
            if key in saved and live.get(key) is not saved[key]:
                _stop(live.get(key))
                live[key] = saved[key]
    _forget_failed_store_read()


def _forget_failed_store_read() -> None:
    """`desk_store_guard` refuses every write on a thread whose last read failed.
    A file that ends on such a read would leave the next one unable to save."""
    guard = sys.modules.get("mc.desk_store_guard")
    if guard is not None:
        guard._last_read.__dict__.clear()


def _stop(value) -> None:
    """A worker started by the file must not outlive it."""
    checkpointer = sys.modules.get("mc.agent_shim_adopt")
    cls = getattr(checkpointer, "Checkpointer", None)
    if cls is not None and isinstance(value, cls):
        value.stop()
