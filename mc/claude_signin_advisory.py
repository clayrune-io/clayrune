"""Keep Claude Code's sign-in expiry notice in server diagnostics."""
from mc.core import _log


# Claude Code prints one of three expiry lines on stderr as the login's hard
# end approaches ("ends between", "can end at any time", "may have ended").
# All share this prefix. Other "Warning: " lines (e.g. the ant-auth fallback
# billing notice) must stay visible, so do not widen this to "Warning: ".
_PREFIX = "Warning: this sign-in "


def log_if_advisory(line: str) -> bool:
    if not line.startswith(_PREFIX):
        return False
    _log(f"[claude warning] {line}")
    return True
