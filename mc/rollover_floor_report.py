"""Recent fresh-session floors per character, from the rollover log (MC-1178).

The resolver (mc/rollover_threshold.py) ignores a per-character limit that is
under a chat's fresh floor plus MIN_THRESHOLD. Settings uses this to say so.
Read-only: mc/rollover_decision.py owns the log's writes.
"""
import json
from pathlib import Path
from typing import Any

from mc.core import _log

TAIL_BYTES = 256 * 1024
MAX_FILES = 64
PER_CHARACTER = 20


def _tail_lines(path: Path, limit: int) -> list[bytes]:
    with path.open('rb') as stream:
        start = max(0, stream.seek(0, 2) - limit)
        # One byte early, so a window that opens on a line boundary keeps it.
        stream.seek(max(0, start - 1))
        data = stream.read(limit + 1)
    lines = data.split(b'\n')
    return lines[1:] if start else lines


def _log_files(directory: Path, limit: int) -> list[Path]:
    stamped = []
    try:
        for path in directory.glob('*.jsonl'):
            stamped.append((path.stat().st_mtime, path))
    except OSError as error:
        _log(f'[rollover-floors] log listing failed: {error}', flush=True)
    return [path for _, path in sorted(stamped, reverse=True)[:limit]]


def recent_floors(
    directory: Path, *, tail_bytes: int = TAIL_BYTES, max_files: int = MAX_FILES,
    per_character: int = PER_CHARACTER,
) -> dict[str, dict[str, Any]]:
    """`{scope:name: {low, high, count, latest_ts}}` over each character's last
    `per_character` recorded floors. A character with none is absent. Reads at
    most `tail_bytes` from each of the `max_files` most recently written logs.
    """
    seen: dict[str, list[tuple[str, int]]] = {}
    for path in _log_files(directory, max_files):
        try:
            lines = _tail_lines(path, tail_bytes)
        except OSError as error:
            _log(f'[rollover-floors] read of {path.name} failed: {error}', flush=True)
            continue
        malformed = 0
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                malformed += 1
                continue
            if not isinstance(row, dict):
                malformed += 1
                continue
            ref, floor, ts = row.get('character'), row.get('fresh_floor_tokens'), row.get('ts')
            if isinstance(ref, str) and ref and type(floor) is int and floor > 0:
                seen.setdefault(ref, []).append((ts if isinstance(ts, str) else '', floor))
        if malformed:
            _log(f'[rollover-floors] skipped {malformed} malformed line(s) in {path.name}',
                 flush=True)

    report = {}
    for ref, rows in seen.items():
        recent = sorted(rows)[-per_character:]
        floors = [floor for _, floor in recent]
        report[ref] = {'low': min(floors), 'high': max(floors),
                       'count': len(floors), 'latest_ts': recent[-1][0] or None}
    return report
