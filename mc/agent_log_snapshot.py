"""The public log snapshot used by status polling and stream resets."""

from typing import Any

from mc.split_send import LINE_IDS, line_ids
from mc.state import terminal_sessions


def payload(lines: list[str], epoch: float, taken_back: int) -> dict[str, Any]:
    # The SSE cursor counts raw lines. Keep their positions even when an
    # expired terminal marker is absent from the visible log.
    raw_lines = list(lines)
    timestamps = getattr(lines, 'ts', ())
    visible = []
    visible_ts = []
    positions = []
    for i, line in enumerate(raw_lines):
        if line.startswith('[terminal:') and line.split(':', 2)[1] not in terminal_sessions:
            continue
        visible.append(line)
        visible_ts.append(timestamps[i] if i < len(timestamps) else None)
        positions.append(i + 1)

    ids = line_ids(visible)
    return {
        'log_lines': visible,
        'log_line_ts': visible_ts,
        'log_cursor': len(raw_lines),
        'log_epoch': epoch,
        'log_taken_back': taken_back,
        **({LINE_IDS: ids} if ids else {}),
        **({'log_line_indices': positions} if len(positions) != len(raw_lines) else {}),
    }
