"""Make a Desk-launched Claude child unreachable by Claude peer messages (B1H).

Claude Code's ListAgents / SendMessage put text straight into another session on
this machine, from any project. No Clayrune route sees it, so the Desk callback
revocation (mc/desk_dispatch_launch.py) cannot run: a message absorbed mid-turn
leaves only a bare `command_lifecycle` id in the stream-json output, with no
text and no sender (measured on 2.1.337). So the child refuses peer input in the
CLI itself, with `crossSessionInbound: "refuse"` in the `--settings` file Popen
receives. This stops it RECEIVING; it can still send.

`--channels` and `--remote-control` (settings `agent_channels` and
`agent_remote_control`) are two more ways in that no Clayrune route sees, so a
Desk child is started without them, whatever those settings say.

Every Claude spawn site reaches this through `launch_marker.launch_cmd`, so a
respawn, rollover or revival keeps the refusal.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from mc import claude_cli_min_version as _cli
from mc import desk_peer_fence_verified as _verified
from mc.desk_dispatch_launch import LAUNCH_PREFIX, SINK_KEYS
from mc.desk_dispatch_owner import is_desk_sink
from mc.guardrail_hooks import hooks_dir

SETTING = 'crossSessionInbound'
# The oldest version the refusal has been observed on. An older CLI may ignore
# the key without a word, so it counts as unfenced until someone measures it.
MIN_CLI = _verified.BASELINE
_REMOTE_CONTROL_MIN_CLI = (2, 1, 339)


class DeskPeerFenceError(RuntimeError):
    """A Desk child cannot be started with peer messages refused."""


def is_desk_child(session: Mapping[str, Any]) -> bool:
    """The launch stamp survives a redirect, which clears only the live sink."""
    return (str(session.get('trigger_id') or '').startswith(LAUNCH_PREFIX)
            or any(is_desk_sink(session.get(key) or '') for key in SINK_KEYS))


def cli_version(binary: str) -> Optional[_cli.Version]:
    raw = _cli.installed_version(binary) or ''
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:\s+\(Claude Code\))?', raw.strip()):
        return None
    return _cli.version_tuple(raw)


def refusal_reason(version: Optional[_cli.Version]) -> str:
    """Desk dispatch requires a recorded pass for the installed version."""
    have = _verified.version_text(version) if version is not None else 'unreadable'
    if version is None or version < MIN_CLI:
        return (f'Desk dispatch to Claude needs Claude Code {_verified.version_text(MIN_CLI)} '
                f'or newer to refuse messages from other sessions. This CLI version is {have}.')
    if not _verified.verified(version):
        return (f'Desk dispatch is unavailable because Claude Code {have} has no passing peer-message '
                f'check. From the Clayrune directory, run {_verified.CANARY_COMMAND}.')
    return ''


def fence_settings(version: Optional[_cli.Version]) -> Dict[str, Any]:
    settings: Dict[str, Any] = {SETTING: 'refuse'}
    if version is not None and version >= _REMOTE_CONTROL_MIN_CLI:
        settings['disableRemoteControl'] = True
    return settings


def _write(settings: Dict[str, Any]) -> Path:
    """Content-addressed, and rewritten on any mismatch: the file carries the
    guardrail hooks, so an edited copy must not be reused."""
    text = json.dumps(settings, indent=2, sort_keys=True)
    folder = hooks_dir() / 'desk'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"claude-settings-{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}.json"
    if not path.is_file() or path.read_text(encoding='utf-8') != text:
        tmp = path.with_name(f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
        tmp.write_text(text, encoding='utf-8')
        tmp.replace(path)
    return path


def _without_remote_input(cmd: List[str]) -> List[str]:
    """`cmd` without the flags `ClaudeRuntime.build_command` emits as
    `--channels <value>` and a bare `--remote-control`. The CLI reads a following
    non-flag as the latter's optional [name], so that goes with it."""
    out: List[str] = []
    i = 0
    while i < len(cmd):
        flag, equals, _ = cmd[i].partition('=')
        if flag == '--channels':
            i += 1 if equals else 2
        elif flag == '--remote-control':
            i += 1
            if not equals and i < len(cmd) and not cmd[i].startswith('-'):
                i += 1
        else:
            out.append(cmd[i])
            i += 1
    return out


def launch_cmd(cmd: List[str], session: Optional[Mapping[str, Any]]) -> List[str]:
    """`cmd` itself for every session the Desk did not launch. For a Desk child,
    a copy without channels or Remote Control whose settings refuse peer
    messages; raises rather than start one that can be reached."""
    if not session or not is_desk_child(session):
        return cmd
    version = cli_version(cmd[0])
    reason = refusal_reason(version)
    if reason:
        raise DeskPeerFenceError(reason)
    out = _without_remote_input(cmd)
    try:
        at = out.index('--settings') + 1 if '--settings' in out else None
        # `--settings` takes one value, so the refusal rides in the same file
        # as the guardrail hooks the command already names.
        settings = json.loads(Path(out[at]).read_text(encoding='utf-8')) if at else {}
        settings.update(fence_settings(version))
        path = str(_write(settings))
    except Exception as e:
        raise DeskPeerFenceError(
            f'Desk dispatch could not write the settings that refuse messages '
            f'from other sessions: {e}') from e
    if at is None:
        out += ['--settings', path]
    else:
        out[at] = path
    return out
