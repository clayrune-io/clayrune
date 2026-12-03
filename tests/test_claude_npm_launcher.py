"""Exercise the Windows process boundary with a local argv recorder."""
import json
import shutil
import subprocess
import sys

import pytest

from mc.agent_runtime import ClaudeRuntime
from mc.claude_npm_launcher import executable


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows batch forwarding")
def test_mode_a_prompt_and_trailing_flags_reach_npm_claude(tmp_path, monkeypatch):
    launcher = tmp_path / "claude.cmd"
    native = tmp_path / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    native.parent.mkdir(parents=True)
    native.touch()
    launcher.write_text(
        "@ECHO off\nGOTO start\n:find_dp0\nSET dp0=%~dp0\nEXIT /b\n"
        ":start\nSETLOCAL\nCALL :find_dp0\n"
        r'"%dp0%\node_modules\@anthropic-ai\claude-code\bin\claude.exe"   %*' + "\n"
    )
    recorder = tmp_path / "record.py"
    recorder.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    monkeypatch.setattr(shutil, "which", lambda name: str(launcher))
    runtime = ClaudeRuntime()
    assert runtime.resolve_binary_str() == str(native)
    assert runtime.resolve_binary() == launcher  # still locates the npm install for updates

    # Run the same two invocation shapes against Python, entirely offline.
    wrapper = tmp_path / "record.cmd"
    wrapper.write_text(launcher.read_text().replace(
        r'"%dp0%\node_modules\@anthropic-ai\claude-code\bin\claude.exe"', f'"{sys.executable}"'))
    prompt = "[Now 2026-12-03 12:53 PST]\n\nOrdinary message body"
    for resume in ([], ["-r", "previous-session"]):
        args = [*resume, "-p", prompt, "--output-format", "stream-json"]
        before = subprocess.check_output([wrapper, recorder, *args], timeout=10)
        after = subprocess.check_output([sys.executable, recorder, *args], timeout=10)
        assert json.loads(before) == [*resume, "-p", prompt.splitlines()[0]]
        assert json.loads(after) == args


def test_preserves_custom_launcher_beside_npm_install(tmp_path):
    native = tmp_path / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    native.parent.mkdir(parents=True)
    native.touch()
    launcher = tmp_path / "claude.cmd"
    launcher.write_text("@echo Custom launcher\n")
    assert executable(launcher) == launcher
