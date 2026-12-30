"""Keep Claude's weekly percentage current while no Claude chat is running.

Chats report the percentage as they run, so an idle Claude had none. Claude
Code's own `/usage` command answers headless without a model turn or tokens,
and the CLI does its own sign-in, so Clayrune never handles the login (MC-1270).

This module owns only when to ask, like `codex_live_usage`:

  * asked for by a dashboard reading the usage route, never by a timer;
  * nothing runs while a reading younger than `STALE_AFTER_S` exists;
  * one run at a time and at most one per `STALE_AFTER_S`. After a failed run
    the next may start sooner: `RETRY_AFTER_S`, doubling up to `STALE_AFTER_S`;
  * in the background, because a run takes seconds and the route must not wait.

A CLI that treated `/usage` as a prompt would spend tokens on every run, so one
answer that used a model turn stops this until the server restarts.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mc import claude_usage_source, state
from mc.core import _log

STALE_AFTER_S = 10 * 60   # inside claude_usage_source's 15 minutes, so no gap
RETRY_AFTER_S = 2 * 60    # a busy machine can time one run out
_TIMEOUT_S = 60

_WEEK = re.compile(
    r'Current week \(all models\): (?P<pct>\d+(?:\.\d+)?)% used.*?resets '
    r'(?:(?P<month>[A-Z][a-z]{2}) (?P<day>\d{1,2}),? (?:at )?)?'
    r'(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?(?P<half>am|pm) \((?P<zone>[^)]+)\)')

_run_lock = threading.Lock()
_last_run = 0.0
_failures = 0
_disabled = False


def _run_usage_command() -> dict | None:
    """Seam: tests replace this, so no test starts the CLI."""
    from mc import agent_runtime
    binary = agent_runtime.ClaudeRuntime().resolve_binary()
    if not binary:
        return None
    from mc import run_ledger
    with run_ledger.record(provider='claude', kind='check', feature='usage meter read',
                           uses_model=False) as run:
        result = subprocess.run(
            [str(binary), '-p', '/usage', '--output-format', 'json', '--no-session-persistence',
             '--strict-mcp-config', '--setting-sources', '', '--tools', '', '--max-budget-usd', '0.01'],
            stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', timeout=_TIMEOUT_S,
            cwd=tempfile.gettempdir(), creationflags=agent_runtime._POPEN_FLAGS)
        run.done(exit_code=result.returncode)
    return json.loads(result.stdout)


def parse_week(text: str, now: datetime) -> tuple[float, float] | None:
    """(percent used, reset epoch) from the command's text, or None."""
    m = _WEEK.search(text)
    if not m:
        return None
    try:
        zone = ZoneInfo(m['zone'])
    except (ZoneInfoNotFoundError, ValueError):
        zone = None   # Windows without tzdata; the CLI prints this machine's zone
    local = now.astimezone(zone)
    hour = int(m['hour']) % 12 + (12 if m['half'] == 'pm' else 0)
    wall = datetime(local.year, local.month, local.day, hour, int(m['minute'] or 0))
    if m['month']:
        month = datetime.strptime(m['month'], '%b').month
        wall = wall.replace(month=month, day=int(m['day']))
        if wall < local.replace(tzinfo=None) - timedelta(days=1):
            wall = wall.replace(year=wall.year + 1)
    elif wall <= local.replace(tzinfo=None):
        wall += timedelta(days=1)
    reset = wall.replace(tzinfo=zone) if zone else wall.astimezone()
    return float(m['pct']), reset.timestamp()


def _read_once() -> bool:
    """True when a reading was stored."""
    global _disabled
    try:
        answer = _run_usage_command()
        if answer is None:
            return False
        if answer.get('num_turns') != 0:
            _disabled = True
            _log('[claude-live-usage] /usage ran as a model turn; not asking again '
                 'until restart', flush=True)
            return False
        week = parse_week(str(answer.get('result') or ''), datetime.now(timezone.utc))
        if week is None:
            _log('[claude-live-usage] no weekly percentage in the /usage answer', flush=True)
            return False
        claude_usage_source.observe_usage_command(*week)
        return True
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        _log(f'[claude-live-usage] /usage failed: {type(e).__name__}: {e}', flush=True)
        return False


def _has_recent_reading() -> bool:
    week = (claude_usage_source.read_usage_limits() or {}).get('seven_day')
    return bool(week) and (time.time() - datetime.fromisoformat(week['sampled_at']).timestamp()
                           < STALE_AFTER_S)


def _wait_s() -> int:
    if not _failures:
        return STALE_AFTER_S
    return min(RETRY_AFTER_S * 2 ** min(_failures - 1, 8), STALE_AFTER_S)


def refresh_if_stale(*, force: bool = False) -> threading.Thread | None:
    """Start a background read when one is due. `force` is the manual refresh:
    it skips the age checks, and the caller may join the returned thread."""
    global _last_run
    source = str(state.CONFIG.get('claude_usage_source') or 'local').strip().lower()
    if _disabled or source != 'local':
        return None
    if not force and (time.time() - _last_run < _wait_s() or _has_recent_reading()):
        return None
    if not _run_lock.acquire(blocking=False):
        return None
    _last_run = time.time()

    def run():
        global _failures
        stored = False
        try:
            stored = _read_once()
        finally:
            _failures = 0 if stored else _failures + 1
            _run_lock.release()

    thread = threading.Thread(target=run, name='claude-live-usage', daemon=True)
    thread.start()
    return thread


def reset_for_tests() -> None:
    global _last_run, _failures, _disabled
    _last_run, _failures, _disabled = 0.0, 0, False
