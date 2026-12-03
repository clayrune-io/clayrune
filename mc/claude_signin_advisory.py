"""Keep Claude Code's sign-in expiry notice in server diagnostics."""
from mc.core import _log


def log_if_advisory(line: str) -> bool:
    if not line.startswith("Warning: this sign-in can end at any time from now until "):
        return False
    _log(f"[claude warning] {line}")
    return True
