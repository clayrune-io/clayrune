"""Scope saved provider credentials to the provider they were saved under.

Settings > Agent Providers saves env vars (data/provider_env.json) per provider
and the server writes every one of them into its own os.environ so non-Claude
CLIs (Goose, Aider, Qwen, ...) inherit them at spawn. Claude children inherit
the same environ, and Claude Code ranks ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN
ABOVE the claude.ai subscription login (and `claude -p` asks no approval), so an
ANTHROPIC_API_KEY saved for Goose/Aider/Qwen silently moved every Claude run
from the user's plan onto API billing.

`scope_claude_env` is applied to the env of every Claude child. For each guarded
name that a NON-claude provider saved, the Claude child gets:
  1. the value saved under the claude provider, else
  2. the value the server's own shell had at process start, else
  3. nothing (the var is removed, so the subscription login is used).
A guarded name nobody else saved is left exactly as it is in the env.

Last, an ANTHROPIC_API_KEY the user DECLINED in Claude Code's own terminal is
dropped (`_drop_declined_api_key`). The TUI keeps that answer in
customApiKeyResponses.rejected of the global config (keyed by the trimmed key's
last 20 chars) and stays on the plan; `claude -p` never reads it and would bill
the key. Approved, unanswered and unreadable-config cases are left alone.
ANTHROPIC_AUTH_TOKEN has no such prompt in Claude Code, so it is not checked.

The original-env snapshot is taken at import, before `_hydrate_provider_env_into_os`
(agent_routes.wire) or `agent_provider_set_env` can write anything.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, Mapping, MutableMapping, Optional

from mc.utf8_stdio import with_utf8_stdio

# Auth vars Claude Code prefers over the subscription login.
CLAUDE_GUARDED_ENV = frozenset({'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN'})

CLAUDE_PROVIDER = 'claude'

_ORIGINAL_ENV: Dict[str, str] = {
    k.upper(): v for k, v in os.environ.items() if k.upper() in CLAUDE_GUARDED_ENV
}

_lock = threading.Lock()
# provider -> {guarded name -> saved value}. Guarded names only: every other
# saved var stays reachable through os.environ for all runtimes, as before.
_saved: Dict[str, Dict[str, str]] = {}


def note_saved(provider: str, key: str, value: Any) -> None:
    """Record that `provider` saved `key`=`value`. Empty/None clears the record
    (agent_provider_set_env treats an empty value as "clear the override")."""
    name = (key or '').upper()
    if name not in CLAUDE_GUARDED_ENV:
        return
    with _lock:
        if value is None or str(value) == '':
            _saved.get(provider, {}).pop(name, None)
        else:
            _saved.setdefault(provider, {})[name] = str(value)


def scope_claude_env(env: MutableMapping[str, str]) -> MutableMapping[str, str]:
    """Apply the scoping above to `env` in place and return it."""
    with _lock:
        by_provider = {p: dict(kv) for p, kv in _saved.items() if kv}
    for name in CLAUDE_GUARDED_ENV:
        if not any(p != CLAUDE_PROVIDER and name in kv for p, kv in by_provider.items()):
            continue
        # Windows env names are case-insensitive; drop every spelling.
        for k in [k for k in env if k.upper() == name]:
            del env[k]
        value = by_provider.get(CLAUDE_PROVIDER, {}).get(name) or _ORIGINAL_ENV.get(name)
        if value:
            env[name] = value
    _drop_declined_api_key(env)
    return env


def _claude_global_config_path(env: Mapping[str, str]) -> str:
    """The global config the Claude child will read: $CLAUDE_CONFIG_DIR/.claude.json
    when the child env sets it, else ~/.claude.json (Node's os.homedir())."""
    lookup = {k.upper(): v for k, v in env.items()}
    config_dir = lookup.get('CLAUDE_CONFIG_DIR')
    if config_dir:
        return os.path.join(config_dir, '.claude.json')
    home = lookup.get('USERPROFILE' if os.name == 'nt' else 'HOME') or os.path.expanduser('~')
    return os.path.join(home, '.claude.json')


def _declined_api_key_suffixes(env: Mapping[str, str]) -> frozenset:
    """customApiKeyResponses.rejected of that config; empty on any read error."""
    try:
        with open(_claude_global_config_path(env), encoding='utf-8') as f:
            rejected = json.load(f)['customApiKeyResponses']['rejected']
    except Exception:
        return frozenset()
    if not isinstance(rejected, list):
        return frozenset()
    return frozenset(r for r in rejected if isinstance(r, str))


def _drop_declined_api_key(env: MutableMapping[str, str]) -> None:
    """Remove ANTHROPIC_API_KEY when the user rejected it in Claude Code's TUI
    (same normalisation as Claude Code: key.trim().slice(-20))."""
    names = [k for k in env if k.upper() == 'ANTHROPIC_API_KEY']
    keys = {str(env[k]).strip()[-20:] for k in names if str(env[k]).strip()}
    if not keys:
        return
    if keys & _declined_api_key_suffixes(env):
        for k in names:
            del env[k]


def relaunch_env(base: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """Env for a relaunched SERVER (in-app restart, self-update swap).

    The running server's environ is already hydrated with every provider's saved
    keys; a successor that inherited it would snapshot a Goose-saved key as the
    shell's own (`_ORIGINAL_ENV`) and hand it to Claude. Restore the guarded
    names to their pre-hydration state: original shell value, or absent. Never
    carries a guarded value that was not in the original shell; the successor
    re-hydrates the saved ones from provider_env.json itself."""
    env = dict(os.environ if base is None else base)
    for k in [k for k in env if k.upper() in CLAUDE_GUARDED_ENV]:
        del env[k]
    env.update(_ORIGINAL_ENV)
    return env


def claude_child_env(base: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """A scoped copy of `base` (default: the server's environ) for a Claude
    child that has no trigger_type (probes, one-shots, housekeeping). Spawn
    sites that do have one go through launch_marker.launch_env, which applies
    the same scoping."""
    return with_utf8_stdio(scope_claude_env(dict(os.environ if base is None else base)))
