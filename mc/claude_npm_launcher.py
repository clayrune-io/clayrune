"""Resolve npm's stock Windows batch forwarder for spawning Claude Code."""
from pathlib import Path


_NATIVE = Path("node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
# Only bypass npm's plain forwarder. A custom launcher can set environment
# variables or perform other setup, even with the npm package installed beside it.
_FORWARDER = r"""
@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0
"%dp0%\node_modules\@anthropic-ai\claude-code\bin\claude.exe" %*
"""


def executable(launcher: Path) -> Path:
    if launcher.name.lower() != "claude.cmd":
        return launcher
    native = launcher.parent / _NATIVE
    if native.is_file():
        try:
            lines = launcher.read_bytes().lower().splitlines()
        except OSError:
            return launcher
        # Preserve command boundaries while ignoring npm's alignment spaces.
        actual = [line.split() for line in lines if line.strip()]
        expected = [line.split() for line in _FORWARDER.lower().encode().splitlines() if line.strip()]
        if actual == expected:
            return native
    return launcher
