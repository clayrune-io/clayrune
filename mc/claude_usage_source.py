"""Claude allowance observations from the CLI: its stream, its `/usage` command
or its pod status line."""

import json
import logging
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from typing import TypeGuard

from mc import state


_WINDOWS = ('five_hour', 'seven_day', 'seven_day_opus', 'seven_day_sonnet',
            'seven_day_overage_included')
_STATUSLINE_WINDOWS = ('five_hour', 'seven_day')
_MAX_AGE_SECONDS = 15 * 60
_MAX_DOCUMENT_BYTES = 64 * 1024
_RUNNER_POLL_SECONDS = 60
_STREAM_WINDOWS: dict[str, dict] = {}
_STREAM_LOCK = threading.Lock()
_RUNNER_LOCK = threading.Lock()
_runner_cache: tuple[str, float, dict] = ('', 0, {})
_logger = logging.getLogger(__name__)


def _epoch_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _numeric(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (float, int)) and not isinstance(value, bool)


def _window(value: object, reset: object, sampled: float, source: str,
            *, scale: int = 1) -> dict | None:
    if not _numeric(value) or not 0 <= value <= 100 / scale:
        return None
    if not _numeric(reset) or not sampled < reset:
        return None
    try:
        resets_at = _epoch_iso(reset)
    except (OverflowError, OSError, ValueError):
        return None
    return {'utilization': value * scale, 'resets_at': resets_at,
            'sampled_at': _epoch_iso(sampled), 'source': source}


def observe_stream(info: dict) -> None:
    """Capture explicit utilization fractions from a normal rate_limit_event."""
    windows = info.get('unifiedWindows')
    candidates = dict(windows) if isinstance(windows, dict) else {}
    primary = info.get('rateLimitType')
    # The top-level window can omit utilization even when its unified
    # entry carries it. Start from that entry and overlay reported fields.
    if isinstance(primary, str):
        detail = candidates.get(primary)
        candidates[primary] = {**(detail if isinstance(detail, dict) else {}), **info}
    with _STREAM_LOCK:
        sampled = time.time()
        for kind in _WINDOWS:
            info_window = candidates.get(kind)
            if not isinstance(info_window, dict):
                continue
            observed = _window(info_window.get('utilization'), info_window.get('resetsAt'),
                               sampled, 'claude_stream', scale=100)
            if observed is None:
                _STREAM_WINDOWS.pop(kind, None)
            else:
                _STREAM_WINDOWS[kind] = observed


def observe_usage_command(percent: float, reset: float) -> None:
    """Capture the weekly percentage Claude Code's `/usage` command printed."""
    observed = _window(percent, reset, time.time(), 'claude_usage_command')
    if observed is not None:
        with _STREAM_LOCK:
            _STREAM_WINDOWS['seven_day'] = observed


def _parse_runner_document(doc: object) -> dict:
    if not isinstance(doc, dict) or doc.get('source') != 'claude_statusline':
        raise ValueError('expected a Claude status-line document')
    sampled_at = doc.get('sampled_at')
    if not isinstance(sampled_at, str):
        raise ValueError('missing sample time')
    timestamp = datetime.fromisoformat(sampled_at.replace('Z', '+00:00'))
    if timestamp.tzinfo is None:
        raise ValueError('sample time has no timezone')
    sampled = timestamp.timestamp()
    windows = doc.get('rate_limits')
    if not isinstance(windows, dict):
        return {}
    out = {}
    for kind in _STATUSLINE_WINDOWS:
        raw = windows.get(kind)
        if isinstance(raw, dict):
            observed = _window(raw.get('used_percentage'), raw.get('resets_at'),
                               sampled, 'claude_statusline')
            if observed is not None:
                out[kind] = observed
    return out


def _read_runner(location: str) -> dict:
    if location.lower().startswith(('http://', 'https://')):
        with urllib.request.urlopen(location, timeout=6) as response:
            raw = response.read(_MAX_DOCUMENT_BYTES + 1)
    else:
        path = Path(location).resolve()
        if path.name.casefold() == '.credentials.json':
            raise ValueError('usage document cannot be a login file')
        with path.open('rb') as stream:
            raw = stream.read(_MAX_DOCUMENT_BYTES + 1)
    if len(raw) > _MAX_DOCUMENT_BYTES:
        raise ValueError('usage document is too large')
    return _parse_runner_document(json.loads(raw))


def _runner_windows(now: float, *, refresh: bool) -> dict:
    global _runner_cache
    location = str(state.CONFIG.get('claude_usage_runner_doc') or '').strip()
    if not location:
        return {}
    with _RUNNER_LOCK:
        previous_location, fetched, cached = _runner_cache
        if not refresh and previous_location == location and now - fetched < _RUNNER_POLL_SECONDS:
            return cached
        try:
            windows = _read_runner(location)
        except (ValueError, OSError, OverflowError, RuntimeError, HTTPException) as exc:
            _logger.warning('Claude status-line document unavailable (%s)', type(exc).__name__)
            windows = {}
        _runner_cache = location, now, windows
        return windows


def read_usage_limits(*, refresh: bool = False) -> dict | None:
    """Read fresh observations. Refresh only re-reads a configured pod document."""
    source = str(state.CONFIG.get('claude_usage_source') or 'local').strip().lower()
    if source == 'runner':
        windows = _runner_windows(time.time(), refresh=refresh)
    else:
        with _STREAM_LOCK:
            windows = dict(_STREAM_WINDOWS)
    now = time.time()
    oldest, current = _epoch_iso(now - _MAX_AGE_SECONDS), _epoch_iso(now)
    return {kind: dict(win) for kind, win in windows.items()
            if oldest <= win['sampled_at'] <= current < win['resets_at']} or None
