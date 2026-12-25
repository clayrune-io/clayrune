"""Is an API key for this provider saved in Clayrune? Yes or no, never the key.

The Settings key box used to say "(saved, paste to replace)" whenever the
provider was signed in. Codex signed in through ChatGPT has no key at all, so
the box claimed a key nobody had saved. Sign-in state and a saved key are
separate facts; this module answers only the second, from provider_env.json.
A key that exists only in the shell environment is not saved.
"""
from __future__ import annotations

from typing import Any, Mapping

# The one env var each provider's Settings key box edits. Must match
# PROVIDER_AUTH_KEYS in static/js/provider-auth.js (pinned by
# tests/test_provider_saved_key.py).
KEY_FIELD = {
    'gemini': 'GEMINI_API_KEY',
    'codex': 'CODEX_API_KEY',
    'aider': 'OPENAI_API_KEY',
    'opencode': 'OPENCODE_API_KEY',
    'goose': 'OPENAI_API_KEY',
    'kiro': 'AWS_PROFILE',
    'qwen': 'DASHSCOPE_API_KEY',
}

# Older saves that still feed the box's variable at startup
# (agent_routes._hydrate_provider_env_into_os).
_LEGACY_FIELD = {'codex': 'OPENAI_API_KEY'}


def is_saved(provider: str, saved_env: Mapping[str, Any]) -> bool:
    """`saved_env` is the parsed provider_env.json. Clearing a key in Settings
    stores an empty string, which counts as not saved."""
    row = saved_env.get(provider)
    if not isinstance(row, dict):
        return False
    names = (KEY_FIELD.get(provider), _LEGACY_FIELD.get(provider))
    return any(bool(str(row.get(n) or '').strip()) for n in names if n)
