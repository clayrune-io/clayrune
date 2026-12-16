"""Durable Claude Code peer-refusal observations, keyed by exact CLI version."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from mc.agent_log_file import transaction
from mc.atomic_json import read_text_with_retry, write_json_atomic
from mc.claude_cli_min_version import Version

BASELINE: Version = (2, 1, 337)  # Live refusal documented in DESK_DISPATCH.md.
CANARY_COMMAND = 'python tools/desk-peer-fence-canary.py'
FILENAME = 'desk_peer_fence_verified.json'


def path() -> Path:
    root = os.environ.get('MC_DATA_DIR')
    if root:
        return Path(root) / 'data' / FILENAME
    if getattr(sys, 'frozen', False):
        return Path(os.environ.get('APPDATA', str(Path.home()))) / 'MissionControl' / 'data' / FILENAME
    return Path(__file__).resolve().parents[1] / 'data' / FILENAME


def version_text(version: Version) -> str:
    return '.'.join(map(str, version))


def _load(record: Path) -> dict:
    try:
        results = json.loads(read_text_with_retry(record))
    except FileNotFoundError:
        return {version_text(BASELINE): {'passed': True, 'detail': 'Documented in DESK_DISPATCH.md'}}
    if not isinstance(results, dict):
        raise ValueError('expected an object keyed by Claude Code version')
    return results


def verified(version: Version) -> bool:
    try:
        entry = _load(path()).get(version_text(version))
    except (ValueError, OSError) as e:
        print(f'[desk-peer-fence] Could not read verification record: {e}', file=sys.stderr, flush=True)
        return False
    return isinstance(entry, dict) and entry.get('passed') is True


def record(version: Version, passed: bool, detail: str) -> None:
    target = path()
    with transaction(target):
        results = _load(target)
        results[version_text(version)] = {'passed': passed, 'detail': detail}
        write_json_atomic(target, results, indent=2)
