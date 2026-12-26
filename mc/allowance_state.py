"""Per-vendor allowance state — VENDOR_AGNOSTIC_PROGRAM.md §4.

Ron's bar: the ONLY reason an installed, signed-in agent may be refused is
vendor allowance, and it must be shown, never silently rerouted. This module
is the single place that:

  1. Parses each adapter's real exhaustion signal into one normalized shape
     (`detect(provider, msg)` — never invented text, only what the vendor's
     own CLI actually sends; see each `detect_from_*` docstring for the
     evidence it is built from).
  2. Holds the resulting state per vendor, server-side, OUTSIDE `DATA_DIR`
     (`data/projects/` — CLAUDE.md's `load_projects()` rule: anything else
     written there becomes a malformed "project" and 500s both restart
     endpoints). Mirrors `mc/blueprints/system_routes.py`'s
     `SYSTEM_STATUS_PATH` sibling-file pattern exactly.
  3. Answers the two questions callers actually need: `is_exhausted(vendor)`
     for a dispatch-time refusal, and `refusal_message(vendor)` for the
     user-facing text naming the vendor, the limit and the reset time.

A terminal failure is never content (Fenn #4): callers that observe an
ALLOWANCE_EXHAUSTED event record it here and raise/refuse — they never let
the quota text ride through as if it were the model's answer.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Optional

from mc import allowance_unverified as _unverified
from mc import claude_allowance_scope as _scope
from mc.atomic_json import write_json_atomic
from mc.core import _log

# Wired by server.py at startup, same pattern as
# system_routes.SYSTEM_STATUS_PATH — a sibling of data/system_status.json,
# never a member of data/projects/.
STATE_PATH: Optional[Path] = None

_lock = threading.Lock()
_STATE: Dict[str, dict] = {}

# Reused from agent_routes.py's own `_QUOTA_ERROR_HINTS` heuristic (kept as a
# separate copy — that one lives in a module allowance_state must not import,
# to avoid a blueprint importing back into this seam). Applied only to
# providers whose CLI gives no structured exhaustion field (Gemini, Qwen);
# Claude and Codex are detected from real structured fields instead.
_TEXT_HINTS = ('quota', 'rate limit', 'resource_exhausted', '429',
               'too many requests', 'usage limit')
# '429' only counts as a whole number: "read 1429 bytes" is not a rate limit
# (MC-1179 OS23). The other hints are phrases and stay substring matches.
_TEXT_429_RE = re.compile(r'(?<![0-9a-z])429(?![0-9a-z])')


def wire(state_path) -> None:
    global STATE_PATH
    STATE_PATH = Path(state_path)
    _load()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load() -> None:
    global _STATE
    try:
        if STATE_PATH and STATE_PATH.is_file():
            data = json.loads(STATE_PATH.read_text(encoding='utf-8'))
            _STATE = data if isinstance(data, dict) else {}
            legacy = _STATE.get('claude')
            if isinstance(legacy, dict):
                key = _scope.record_key('claude', legacy.get('limit_kind', ''))
                if key != 'claude':
                    _STATE.pop('claude')
                    _STATE.setdefault(key, legacy)
                    _save()
        else:
            _STATE = {}
    except Exception as e:
        _log(f"[allowance] state file unreadable, starting empty: {e}")
        _STATE = {}


def _save() -> None:
    try:
        if not STATE_PATH:
            return
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(STATE_PATH, _STATE, indent=2)
    except Exception as e:
        _log(f"[allowance] failed to persist state: {e}")


# ─────────────────────────────────────────────────────────────────────────
# Recording / querying — the two things a dispatch call site needs.
# ─────────────────────────────────────────────────────────────────────────


def record_exhaustion(vendor: str, *, limit_kind: str = '',
                       resets_at: Optional[str] = None,
                       resets_at_display: str = '',
                       raw_ref: str = '', verified: bool = True) -> None:
    """Record vendor as exhausted. `resets_at` is an ISO8601 string when the
    vendor gave a machine-parseable time (Claude's epoch `resetsAt`); None
    when only human text exists (Codex's "Sep 24th, 2026 7:58 AM") or no
    reset time was given at all (Gemini/Qwen's plain error text).
    `resets_at_display` is what a human should read; it is always populated,
    falling back to "reset time unknown" at read time if empty.
    """
    vendor = (vendor or '').strip().lower()
    if not vendor:
        return
    with _lock:
        key = _scope.record_key(vendor, limit_kind)
        _STATE[key] = {
            'limit_kind': limit_kind or 'unknown',
            'resets_at': resets_at,
            'resets_at_display': resets_at_display,
            'raw_ref': (raw_ref or '')[:2000],
            'verified': bool(verified),
            'recorded_at': _now_iso(),
        }
        _save()


def note_credit_balance(vendor: str, recorded_at: str, balance: float) -> None:
    """Keep the bought credits seen right after a refusal with its record
    (mc/codex_key_billing.py compares later balances to it). A newer refusal is
    a new record and starts without one."""
    vendor = (vendor or '').strip().lower()
    with _lock:
        entry = _STATE.get(vendor)
        if entry is not None and entry.get('recorded_at') == recorded_at:
            entry['credit_balance'] = float(balance)
            _save()


def clear_exhaustion(vendor: str, *, include_models: bool = False) -> None:
    """Called on the next successful run for a vendor (VENDOR_AGNOSTIC_PROGRAM
    §4: "cleared at resets_at or on the next successful run")."""
    vendor = (vendor or '').strip().lower()
    with _lock:
        keys = [key for key in _STATE if key == vendor or
                (include_models and key.startswith(vendor + '/'))]
        if keys:
            for key in keys:
                del _STATE[key]
            _save()


# Last probe attempt per vendor (monotonic seconds). Bounds how often a stream
# of refused dispatches can spawn a probe subprocess; in-memory on purpose — a
# restart re-probing once is harmless.
_PROBE_MIN_INTERVAL_S = 30.0
_LAST_PROBE: Dict[str, float] = {}


def heal(vendor: str, probe: Callable[[], Optional[bool]]) -> bool:
    """Re-check a standing exhaustion record against the vendor itself.

    `probe` is the vendor's token-free allowance read (AgentRuntime
    .probe_allowance). Clears the record and returns True ONLY when the probe
    answers exactly True. False, None, an exception or a throttled call all
    leave the record standing — a genuinely exhausted vendor keeps refusing,
    and "could not tell" is never read as recovery. Throttled per vendor so
    a burst of refused dispatches costs one probe, not one each.
    """
    vendor = (vendor or '').strip().lower()
    if not vendor or get(vendor) is None:
        return False
    now = time.monotonic()
    with _lock:
        last = _LAST_PROBE.get(vendor)
        if last is not None and now - last < _PROBE_MIN_INTERVAL_S:
            return False
        _LAST_PROBE[vendor] = now
    try:
        usable = probe()
    except Exception as e:
        _log(f"[allowance] {vendor} probe raised: {e}", flush=True)
        _record_probe_attempt(vendor)
        return False
    _record_probe_attempt(vendor)
    if usable is True:
        _log(f"[allowance] {vendor} probe reports usable; clearing stale "
             f"exhaustion record", flush=True)
        clear_exhaustion(vendor)
        return True
    return False


def _record_probe_attempt(vendor: str) -> None:
    """Stamp `last_probed_at` on the standing record (MC-964 Step D) — wall
    clock, persisted, so a refusal can name when it was last re-checked, not
    just when it was first recorded. `_LAST_PROBE` above is monotonic and
    in-memory only (throttle math); this is the human-facing counterpart.
    Runs whether the probe cleared the record or not; a no-op if the record
    was cleared out from under it (nothing left to stamp).
    """
    with _lock:
        entry = _STATE.get(vendor)
        if entry is not None:
            entry['last_probed_at'] = _now_iso()
            _save()


def _is_expired(entry: dict) -> bool:
    resets_at = entry.get('resets_at')
    if not resets_at:
        return False  # unknown reset time never auto-clears; needs a success
    try:
        dt = datetime.fromisoformat(str(resets_at).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            # Best-effort for a reset time parsed from vendor prose with no
            # timezone (Codex): compare naive-to-naive. Worst case this clears
            # a little early or late — the same tolerance the codebase already
            # accepts elsewhere (agent_routes.py's _QUOTA_BLOCK_WINDOW_HOURS
            # slack for exactly this kind of uncertainty).
            return datetime.now() >= dt
        return datetime.now(timezone.utc) >= dt
    except Exception:
        return False


def get(vendor: str) -> Optional[dict]:
    """The vendor's current exhaustion record, or None if not exhausted (or
    its reset time has passed — auto-cleared here on read)."""
    vendor = (vendor or '').strip().lower()
    with _lock:
        entry = _STATE.get(vendor)
        if not entry:
            return None
        if _is_expired(entry):
            del _STATE[vendor]
            _save()
            return None
        _mark_unverified_if_stale(vendor, entry)
        return dict(entry)


def _mark_unverified_if_stale(vendor: str, entry: dict) -> None:
    """MC-964 T4: a no-reset-time record past its TTL becomes 'unverified'
    (see mc/allowance_unverified.py). Caller holds `_lock`. Lazy, like the
    expiry check above — no timer, the next read performs the transition."""
    if _unverified.is_unverified(entry):
        return
    if _unverified.is_stale_unreset(entry, _unverified.ttl_hours()):
        entry['status'] = 'unverified'
        entry['unverified_at'] = _now_iso()
        _save()
        _log(f"[allowance] {vendor} exhaustion record is "
             f"{_unverified.age_label(entry)} old with no reset time; marked "
             f"unverified, one trial run allowed", flush=True)


def has_model_records(vendor: str) -> bool:
    with _lock:
        keys = [k for k in _STATE if k.startswith(vendor + '/')]
    return any(get(k) is not None for k in keys)


def claim_trial(vendor: str) -> bool:
    """Grant the ONE trial run an unverified record allows (MC-964 T4).

    True means the caller may dispatch despite the standing record; the grant
    is stamped on the record under the lock, so concurrent dispatches cannot
    both win it. False for a vendor with no record, a record that is not
    (yet) unverified, or one whose trial is already in flight. Only the
    dispatch gate calls this: readers that merely display or rank vendors use
    get()/is_exhausted(), which never consume a trial."""
    vendor = (vendor or '').strip().lower()
    if get(vendor) is None:  # also performs the lazy unverified transition
        return False
    with _lock:
        entry = _STATE.get(vendor)
        if (not entry or not _unverified.is_unverified(entry)
                or _unverified.trial_active(entry)):
            return False
        entry['trial_started_at'] = _now_iso()
        _save()
    _log(f"[allowance] {vendor} unverified record: trial run granted", flush=True)
    return True


def blocking_key(vendor: str, model: str = '') -> str:
    """Use shared exhaustion first, then the selected model's own allowance."""
    scoped = _scope.model_key(vendor, model)
    if scoped != vendor and get(vendor) is None:
        return scoped
    return vendor


def is_exhausted(vendor: str, model: str = '') -> bool:
    return get(blocking_key(vendor, model)) is not None


def all_states() -> Dict[str, dict]:
    """Every currently-exhausted vendor's record, expiry-checked. For the
    Floor/bench/chooser to paint every figure in one pass without one
    `get()` call per card."""
    with _lock:
        vendors = [key for key in _STATE if not key.startswith('claude/')]
    out = {}
    for v in vendors:
        entry = get(v)
        if entry:
            out[v] = entry
    return out


def format_resets_at(entry: dict) -> str:
    display = entry.get('resets_at_display')
    if display:
        return display
    resets_at = entry.get('resets_at')
    if not resets_at:
        return 'reset time unknown'
    try:
        dt = datetime.fromisoformat(str(resets_at).replace('Z', '+00:00'))
        return _format_dt(dt)
    except Exception:
        return str(resets_at)


def resets_clause(entry: dict) -> str:
    """'resets <time>' when a reset time is known, else 'reset time unknown'.

    The callers used to write f"resets {format_resets_at(entry)}", and
    format_resets_at's own fallback is 'reset time unknown' -- so every
    exhaustion without a vendor-supplied reset read "resets reset time
    unknown" (gemini live pass 2026-09-19, STOPPED-usage-limit.md)."""
    if not (entry.get('resets_at_display') or entry.get('resets_at')):
        return 'reset time unknown'
    return f"resets {format_resets_at(entry)}"


def _format_dt(dt: datetime) -> str:
    # Portable "Sep 24, 2026 7:58 AM" — %-d/%-I are glibc-only and %#d/%#I
    # are Windows-only; building it by hand works on both.
    hour12 = ((dt.hour - 1) % 12) + 1
    ampm = 'AM' if dt.hour < 12 else 'PM'
    return f"{dt.strftime('%b')} {dt.day}, {dt.year} {hour12}:{dt.minute:02d} {ampm}"


def _age_display(iso_ts: str) -> str:
    """'3h ago' / '2d ago' style age, for a refusal to name how stale its own
    evidence is (MC-964 Step D.2) without dumping a raw timestamp."""
    try:
        dt = datetime.fromisoformat(str(iso_ts).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - dt
    except Exception:
        return ''
    secs = delta.total_seconds()
    if secs < 0:
        return ''
    if secs < 3600:
        return f'{max(1, int(secs // 60))}m ago'
    if secs < 86400:
        return f'{int(secs // 3600)}h ago'
    return f'{int(secs // 86400)}d ago'


def _absolute_display(iso_ts: str) -> str:
    try:
        dt = datetime.fromisoformat(str(iso_ts).replace('Z', '+00:00'))
        return _format_dt(dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))
    except Exception:
        return ''


def record_age_clause(entry: dict) -> str:
    """'record Nh/d old, last probed <date>' (MC-964 Step D.2: the refusal
    names both the record's age and the date it was last re-checked, so a
    human reading it can tell a stale record from a recently-confirmed one
    without opening the state file). '' pieces omitted rather than guessed.
    `entry` is a dict as returned by `get()`."""
    recorded = _age_display(entry.get('recorded_at') or '')
    probed = _absolute_display(entry.get('last_probed_at') or '')
    parts = []
    if recorded:
        parts.append(f'record {recorded}')
    if probed:
        parts.append(f'last probed {probed}')
    return ', '.join(parts)


def refusal_message(vendor: str) -> str:
    """'' if the vendor is usable; otherwise the user-facing refusal, naming
    the vendor, the limit and the reset time (VENDOR_AGNOSTIC_PROGRAM §4
    item 3). Never suggests a fallback — there is none. Also names the
    record's own age and, if it's ever been re-probed, when — MC-964 Step D.2:
    the incident this closes was a 5-day-old record refusing silently with no
    way to tell it was stale without reading the JSON file by hand."""
    entry = get(vendor)
    if not entry:
        return ''
    limit = entry.get('limit_kind') or ''
    if vendor.startswith('claude/'):
        vendor = vendor.split('/', 1)[1].title()
        limit = 'weekly limit'
    if limit in ('', 'unknown'):
        # `record_exhaustion` stores 'unknown' for an unclassified limit;
        # "(unknown)" told the user nothing and read like a missing field.
        limit = 'usage limit'
    age = record_age_clause(entry)
    suffix = f' ({age})' if age else ''
    if _unverified.is_unverified(entry):
        # Reached only while the one trial run is in flight (the gate lets the
        # first dispatch through) or from a reader that is not the gate.
        return (f"{vendor} allowance record is unverified ({limit}, no reset "
                f"time, record {_unverified.age_label(entry)} old) — one "
                f"trial run is in progress and clears or renews it; retry "
                f"once it reports")
    return (f"{vendor} is out of allowance ({limit}), "
            f"{resets_clause(entry)} — no fallback to another vendor{suffix}")


def display_text(vendor: str, model: str = '') -> str:
    """Short form for a Floor/bench/chooser badge: 'Out of allowance, resets
    <time>'."""
    entry = get(blocking_key(vendor, model))
    if not entry:
        return ''
    if _unverified.is_unverified(entry):
        return (f"Allowance unverified (record "
                f"{_unverified.age_label(entry)} old, no reset time)")
    return f"Out of allowance, {resets_clause(entry)}"


# ─────────────────────────────────────────────────────────────────────────
# Detection — one real-evidence parser per vendor, dispatched by `detect()`.
# ─────────────────────────────────────────────────────────────────────────

_CODEX_RESET_RE = re.compile(
    r'try again at ([A-Za-z]{3,9}\.? \d{1,2}(?:st|nd|rd|th)?,? \d{4}'
    r'(?:,? \d{1,2}:\d{2} ?[AaPp][Mm])?)')
_ORDINAL_RE = re.compile(r'(\d+)(st|nd|rd|th)\b')


def _parse_codex_reset_text(message: str) -> Optional[datetime]:
    m = _CODEX_RESET_RE.search(message or '')
    if not m:
        return None
    text = _ORDINAL_RE.sub(r'\1', m.group(1)).replace(',', '')
    for fmt in ('%b %d %Y %I:%M %p', '%B %d %Y %I:%M %p',
                '%b %d %Y', '%B %d %Y'):
        try:
            # Codex's format_retry_timestamp converts UTC to chrono::Local
            # before rendering this wall-clock string (protocol/src/error.rs).
            # Let the host resolve the offset at the RESET date, including DST;
            # attaching today's fixed offset or assuming UTC shifts the wait.
            local = datetime.strptime(text, fmt)
            # Later occurrence in a fall-back overlap; forward across a spring
            # gap. fold has reversed meanings in gaps, so choose by UTC time.
            return max(local.replace(fold=fold).astimezone(timezone.utc)
                       for fold in (0, 1))
        except ValueError:
            continue
    return None


def detect_from_claude_rate_limit_event(msg: dict) -> Optional[dict]:
    """Claude's `rate_limit_event` (mc/agent_runtime.py `parse_event`,
    mc/blueprints/system_routes.py `_capture_system_init`). Field SHAPE is
    real, live-captured on this box (`data/system_status.json`,
    2026-09-18T06:26 — `rate_limit_info: {status: "allowed", resetsAt:
    1789714800 (unix epoch seconds, NOT the ISO string the old test fixture
    in tests/test_claude_runtime.py assumed), rateLimitType: "five_hour",
    overageStatus: "rejected", ...}`). No EXHAUSTED sample was captured live
    on this box (Ron's 2026-09-17 outage left no rate_limit_event in
    ~/.claude/projects/*/*.jsonl — that transcript format only persists
    conversation turns, not the stream-json control channel MC reads over
    stdout). `status == 'rejected'` as the exhausted value is Anthropic's
    documented enum for this field, not itself a live-captured exhausted
    sample — `verified=False` reflects that gap honestly.
    """
    if msg.get('type') != 'rate_limit_event':
        return None
    info = msg.get('rate_limit_info') or {}
    status = info.get('status')
    if status not in ('rejected', 'exceeded'):
        return None
    resets_at = None
    raw_resets = info.get('resetsAt')
    if raw_resets is not None:
        try:
            resets_at = datetime.fromtimestamp(
                float(raw_resets), tz=timezone.utc).isoformat()
        except Exception:
            resets_at = None
    return {
        'limit_kind': info.get('rateLimitType') or 'unknown',
        'resets_at': resets_at,
        'resets_at_display': '',
        'raw_ref': json.dumps(info)[:2000],
        'verified': False,
    }


_CODEX_USAGE_LIMIT_TEXT = "You've hit your usage limit"


def detect_from_codex_message(msg: dict) -> Optional[dict]:
    """Codex's `usage_limit_exceeded`. Real, live-captured (2026-09-18,
    ~/.codex/sessions/2026/09/17/rollout-2026-09-17T22-19-23-01a0b2f4-*.jsonl,
    ordinal 82):

      {"type":"event_msg","payload":{"type":"task_complete", ...,
       "error":{"message":"You've hit your usage limit. Visit
       https://chatgpt.com/codex/settings/usage to purchase more credits or
       try again at Sep 24th, 2026 7:58 AM.",
       "codex_error_info":"usage_limit_exceeded"}}}

    That is the rollout file's own event schema (`event_msg`/`task_complete`)
    — a different wire shape from `codex exec --json`'s translated
    `item.completed`/`turn.completed` protocol that CodexRuntime.parse_event
    otherwise handles. Both shapes are checked here since it is unconfirmed
    (without spending Codex allowance to find out) whether a session-level
    failure like this one is translated the same way `exec --json` translates
    turn/item events, or passed through in Codex's native shape — this
    function accepts either without guessing which.
    """
    error = None
    if msg.get('type') == 'event_msg':
        payload = msg.get('payload') or {}
        error = payload.get('error')
    if error is None and msg.get('type') in ('error', 'turn.failed'):
        error = msg.get('error')
        # `codex exec --json` stream shape, live-captured 2026-09-18 from a real
        # launch while out of allowance (Dave, config-parse check):
        #   {"type":"error","message":"You've hit your usage limit. ... try again at Sep 24th, 2026 7:58 AM."}
        #   {"type":"turn.failed","error":{"message":"You've hit your usage limit. ..."}}
        # Neither carries codex_error_info, and `error` carries the message at
        # the top level, so the rollout-only check below missed the live path.
        if error is None and isinstance(msg.get('message'), str):
            error = {'message': msg['message']}
    if not isinstance(error, dict):
        return None
    if error.get('codex_error_info') != 'usage_limit_exceeded':
        if _CODEX_USAGE_LIMIT_TEXT not in (error.get('message') or ''):
            return None
    message = error.get('message') or ''
    reset_dt = _parse_codex_reset_text(message)
    reset_match = _CODEX_RESET_RE.search(message)
    return {
        'limit_kind': 'usage_limit',
        'resets_at': reset_dt.isoformat() if reset_dt else None,
        'resets_at_display': reset_match.group(1) if reset_match else '',
        'raw_ref': message[:2000],
        'verified': True,
    }


def _generic_text_exhaustion(text: str) -> Optional[dict]:
    """Gemini/Qwen: neither CLI's error envelope carries a structured
    exhaustion field or reset time (checked: GeminiRuntime.parse_event's
    `result`+`status=='error'` branch and QwenRuntime.parse_event's
    `result`+`is_error` branch both surface only a free-text `message`).
    No real captured exhaustion sample exists on this box for either vendor
    (Ron has not hit a Gemini/Qwen limit that left a log here) — this is
    built from the documented error text shape only
    (`_TEXT_HINTS`, already used by agent_routes.py's own quota-log scraper)
    and is explicitly `verified=False`. Reset time is always unknown: neither
    vendor's plain-text error names one.
    """
    t = (text or '').lower()
    if not (any(h in t for h in _TEXT_HINTS if h != '429') or _TEXT_429_RE.search(t)):
        return None
    return {
        'limit_kind': 'unknown',
        'resets_at': None,
        'resets_at_display': '',
        'raw_ref': (text or '')[:2000],
        'verified': False,
    }


def detect(provider: str, msg: dict) -> Optional[dict]:
    """Dispatch to the right vendor parser. `msg` is the parsed JSON dict
    from that vendor's own stream — never a re-derived or invented shape."""
    provider = (provider or '').lower()
    if provider == 'claude':
        return detect_from_claude_rate_limit_event(msg)
    if provider == 'codex':
        return detect_from_codex_message(msg)
    if provider == 'gemini':
        if msg.get('type') == 'result' and msg.get('status') == 'error':
            err = msg.get('error') or {}
            text = err.get('message') or msg.get('message') or ''
            return _generic_text_exhaustion(text)
        return None
    if provider == 'qwen':
        if msg.get('type') == 'result' and msg.get('is_error'):
            err = msg.get('error') or {}
            text = err.get('message') or msg.get('result') or ''
            return _generic_text_exhaustion(text)
        return None
    return None


def observe_claude_windows(msg: dict) -> None:
    """Apply the rejected window and any explicit per-family recovery signals."""
    info = msg.get('rate_limit_info') or {}
    kind = info.get('rateLimitType', '')
    top_status = info.get('status')
    top_key = _scope.record_key('claude', kind)
    if top_status in ('allowed', 'allowed_warning'):
        if top_status == 'allowed':
            clear_exhaustion('claude')
        if top_key != 'claude':
            clear_exhaustion(top_key)
    else:
        observe('claude', msg)

    windows = info.get('unifiedWindows')
    if not isinstance(windows, dict):
        return
    for name, window in windows.items():
        if name == kind or not isinstance(window, dict):
            continue
        key = _scope.record_key('claude', name)
        status = window.get('status')
        if key != 'claude' and status in ('allowed', 'allowed_warning'):
            clear_exhaustion(key)
        if top_status not in ('rejected', 'exceeded') or status != 'rejected':
            continue
        # A rejected family can coincide with a rejected shared window. Keep
        # both records, but never replace a primary shared reset with a hint.
        shared_under_family = top_key != 'claude' and name in ('five_hour', 'seven_day')
        if key != 'claude' or shared_under_family:
            observe('claude', {'type': 'rate_limit_event',
                               'rate_limit_info': dict(window, rateLimitType=name)})


def observe(provider: str, msg: dict) -> Optional[dict]:
    """Convenience: detect() + record_exhaustion() in one call, for the
    stream/oneshot reader call sites. Returns the recorded entry, or None if
    `msg` showed no exhaustion."""
    hit = detect(provider, msg)
    if hit:
        record_exhaustion(provider, **hit)
    return hit
