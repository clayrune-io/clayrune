"""Settings, window, ledger and reservations for key-billed Codex runs.

docs/CODEX_KEY_BILLING_SPEC.md sections 2 and 3. This module answers "may this
run spend, and set the money aside if so" as ONE step under one lock, and keeps
the count. It never sees the key, never starts a process and never reads a
rollout; mc/codex_key_billing.py and mc/codex_key_meter.py do.

Two files in `data/` (never `data/projects/`, gitignored):
  codex_key_settings.json   what a person chose
  codex_key_ledger.json     the window, its spend, the running runs, the halt

Running runs live INSIDE the ledger, so settling one (add its cost, drop its
row) is a single atomic write and doing it twice changes nothing.

Every unknown refuses. Both files are parsed strictly: a damaged file raises
`Unreadable`, no writer ever replaces it, and the gate refuses while it stands.
A ledger that is MISSING once the feature was ever turned on is treated the same
way, since an empty one would hand out a second full cap. The settings file
remembers that (`record_started`); only `restart_count`, which a person has to
ask for by itself, begins a new one.

Every dollar figure is Clayrune's own count (tokens x price), not OpenAI's bill.
"""
from __future__ import annotations

import json
import math
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple
from uuid import uuid4

from mc import codex_key_prices as prices
from mc.agent_log_file import transaction
from mc.atomic_json import read_text_with_retry, write_json_atomic
from mc.core import _log

DEFAULT_CAP_USD = 25.0
DEFAULT_MAX_RUNS = 2
MAX_CAP_USD = 10_000.0
MAX_RUNS_LIMIT = 10
ENTRIES_KEPT = 500
RECENT_SHOWN = 20
CLOSED_WINDOWS_KEPT = 8

# A weekly window ends at most seven days out; anything later is not a weekly
# reset time and cannot name a window.
MAX_WINDOW_AHEAD = timedelta(days=8)
# The vendor's reset time drifts. A "new" window ending this close after the
# stored one is the same window, so its spend is kept.
SAME_WINDOW_DRIFT = timedelta(hours=6)

_data_dir: Path = Path(__file__).resolve().parent.parent / 'data'
_wired = False      # True once the server (or a test) named the folder
_notifier: Optional[Callable[[str, str], None]] = None
_now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


class Unreadable(Exception):
    """A settings or ledger file exists but cannot be trusted. Its text names
    the file only, never its content."""


class Refusal(NamedTuple):
    code: str
    message: str


class Reservation(NamedTuple):
    run_id: str
    reserve_usd: float
    window_id: str


# ── wiring ───────────────────────────────────────────────────────────────────

def wire(data_dir) -> None:
    global _data_dir, _wired
    _data_dir, _wired = Path(data_dir), True


def wired() -> bool:
    """False in a script or test that imports the runtimes without a server:
    such a process never spends, whatever the operator's own files say."""
    return _wired


def set_notifier(fn: Optional[Callable[[str, str], None]]) -> None:
    global _notifier
    _notifier = fn


def settings_path() -> Path:
    return _data_dir / 'codex_key_settings.json'


def ledger_path() -> Path:
    return _data_dir / 'codex_key_ledger.json'


def now() -> datetime:
    return _now_fn()


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec='seconds')


def parse_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def show_time(value: Any) -> str:
    """'Dec 29, 9:00 AM' in the server's own time zone, for a chat line."""
    dt = value if isinstance(value, datetime) else parse_time(value)
    if dt is None:
        return 'an unknown time'
    local = dt.astimezone()
    return (f"{local.strftime('%b')} {local.day}, {(local.hour - 1) % 12 + 1}:"
            f"{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}")


def _amount(value: Any, hi: float = 1e9) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) and 0 <= f <= hi else None


# ── settings ─────────────────────────────────────────────────────────────────

def default_settings() -> Dict[str, Any]:
    return {'enabled': False, 'cap_usd': DEFAULT_CAP_USD, 'secret_name': '',
            'max_runs': DEFAULT_MAX_RUNS, 'prices': {}}


def check_settings(raw: Any) -> str:
    """'' when every field present is valid, else what is wrong."""
    if not isinstance(raw, dict):
        return 'the settings must be an object'
    unknown = set(raw) - set(default_settings())
    if unknown:
        return f"unknown setting: {', '.join(sorted(map(str, unknown)))}"
    if 'enabled' in raw and not isinstance(raw['enabled'], bool):
        return 'enabled must be true or false'
    if 'cap_usd' in raw and _amount(raw['cap_usd'], MAX_CAP_USD) is None:
        return f'cap_usd must be a number from 0 to {MAX_CAP_USD:.0f}'
    if 'secret_name' in raw and not isinstance(raw['secret_name'], str):
        return 'secret_name must be the name of a vault entry'
    if 'max_runs' in raw and (type(raw['max_runs']) is not int
                              or not 1 <= raw['max_runs'] <= MAX_RUNS_LIMIT):
        return f'max_runs must be a whole number from 1 to {MAX_RUNS_LIMIT}'
    if 'prices' in raw:
        table = raw['prices']
        if not isinstance(table, dict) or any(
                not isinstance(m, str) or not m or prices.clean_row(r) is None
                for m, r in table.items()):
            return ('prices must map a model id to positive input, cached, write '
                    'and output rates in dollars per million tokens')
    return ''


def _load_stored() -> Tuple[Dict[str, Any], bool]:
    """(the settings over the defaults, whether a spend record was ever
    started). Raises Unreadable."""
    try:
        raw = json.loads(read_text_with_retry(settings_path()))
    except FileNotFoundError:
        return default_settings(), False
    except (OSError, ValueError) as e:
        raise Unreadable('the Codex API key settings file could not be read') from e
    started = raw.pop('record_started', False) if isinstance(raw, dict) else False
    if check_settings(raw):
        raise Unreadable('the Codex API key settings file has a value that is not valid')
    return {**default_settings(), **raw}, bool(started or raw.get('enabled'))


def load_settings() -> Dict[str, Any]:
    """The stored settings over the defaults. Raises Unreadable."""
    return _load_stored()[0]


def _store_settings(settings: Dict[str, Any], started: bool) -> None:
    write_json_atomic(settings_path(), {**settings, 'record_started': started}, indent=2)


def record_missing() -> bool:
    """The spend record is gone although there was one, or that is unknown."""
    if ledger_path().exists():
        return False
    try:
        return _load_stored()[1]
    except Unreadable:
        return True


def passcode_reasons(current: Optional[Dict[str, Any]], new: Dict[str, Any]) -> List[str]:
    """Which parts of a change can lead to more spending. Empty = no passcode.
    `current` None means the stored settings cannot be read: always ask."""
    if current is None:
        return ['the stored settings cannot be read']
    out = []
    if new['enabled'] and not current['enabled']:
        out.append('turning this on')
    if new['cap_usd'] > current['cap_usd']:
        out.append('raising the cap')
    if new['max_runs'] > current['max_runs']:
        out.append('allowing more runs at once')
    if new['secret_name'] != current['secret_name']:
        out.append('changing the vault entry')
    if new['prices'] != current['prices']:
        out.append('changing prices')
    return out


def save_settings(new: Dict[str, Any], *, confirmed: bool) -> Dict[str, Any]:
    """Store settings. `confirmed` = a person entered the passcode; without it a
    change that `passcode_reasons` names raises PermissionError, so no caller
    can skip the check by going around the route.

    Only the first enable ever starts the spend record. A record that is missing
    after that stays missing here, whatever is saved: see `restart_count`."""
    problem = check_settings(new)
    if problem:
        raise ValueError(problem)
    with transaction(ledger_path()):
        current: Optional[Dict[str, Any]]
        try:
            current, started = _load_stored()
        except Unreadable:
            current, started = None, True
        merged = {**(current or default_settings()), **new}
        if not confirmed and passcode_reasons(current, merged):
            raise PermissionError('this change needs the dashboard passcode')
        _data_dir.mkdir(parents=True, exist_ok=True)
        if ledger_path().exists():
            started = True
        elif confirmed and merged['enabled'] and not started:
            _write_ledger(_empty_ledger())
            started = True
        if confirmed:
            led = _read_ledger_or_none()
            if led is not None and led.pop('halt', None) is not None:
                _write_ledger(led)
        _store_settings(merged, started)
        return merged


def restart_count(*, confirmed: bool) -> Tuple[str, str]:
    """Begin a new spend record in place of a missing or damaged one, with
    nothing spent in it. Returns (what to tell the person, the name the damaged
    file was kept under or ''). Raises PermissionError without the passcode and
    ValueError when the record is fine: this is a repair, not a way to refill
    the cap. Raises OSError, changing nothing, when the file cannot be opened,
    which says nothing about what is in it."""
    if not confirmed:
        raise PermissionError('this action needs the dashboard passcode')
    kept = ''
    with transaction(ledger_path()):
        path = ledger_path()
        if path.exists():
            try:
                _read_ledger()
            except Unreadable as e:
                if isinstance(e.__cause__, OSError):
                    raise e.__cause__
            else:
                raise ValueError('the spend record is in order, so there is nothing to repair')
            stamp = now().astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            aside = path.with_name(f'{path.stem}.damaged-{stamp}-{uuid4().hex[:6]}.json')
            path.rename(aside)
            kept = aside.name
        elif not record_missing():
            raise ValueError('no spend record was started yet, so there is nothing to repair')
        _write_ledger(_empty_ledger())
        try:
            settings = load_settings()
            _store_settings(settings, True)
            cap = f"${float(settings['cap_usd']):.2f}"
        except Unreadable:                  # the next confirmed save puts that right
            cap = 'the full cap'
    text = ('The count starts again at $0.00. What Codex already spent on the OpenAI API key this '
            f'week is no longer counted, so up to {cap} more can be spent before the weekly '
            'allowance is back.')
    if kept:
        text += f' The damaged record was kept as {kept}.'
    _log(f"[codex-key] spend record restarted by hand, old one: {kept or 'missing'}", flush=True)
    return text, kept


# ── ledger ───────────────────────────────────────────────────────────────────

def _empty_ledger() -> Dict[str, Any]:
    return {'version': 1, 'window': None, 'closed': [], 'runs': {}, 'entries': []}


def _check_window(win: Any) -> bool:
    return (isinstance(win, dict) and isinstance(win.get('id'), str) and bool(win['id'])
            and parse_time(win.get('resets_at')) is not None
            and _amount(win.get('spent_usd')) is not None
            and type(win.get('runs')) is int)


def _check_run(row: Any) -> bool:
    return (isinstance(row, dict)
            and all(isinstance(row.get(k), str) for k in ('session_id', 'model', 'window'))
            and _amount(row.get('reserve_usd')) is not None
            and _amount(row.get('live_usd')) is not None
            and (row.get('pid') is None or type(row['pid']) is int)
            and isinstance(row.get('baseline'), dict))


def _read_ledger() -> Dict[str, Any]:
    try:
        led = json.loads(read_text_with_retry(ledger_path()))
    except FileNotFoundError as e:
        raise Unreadable('the Codex API key spend record is missing') from e
    except (OSError, ValueError) as e:
        raise Unreadable('the Codex API key spend record could not be read') from e
    ok = (isinstance(led, dict) and led.get('version') == 1
          and 'window' in led and (led['window'] is None or _check_window(led['window']))
          and isinstance(led.get('closed'), list) and all(map(_check_window, led['closed']))
          and isinstance(led.get('runs'), dict) and all(map(_check_run, led['runs'].values()))
          and isinstance(led.get('entries'), list)
          and (led.get('halt') is None or isinstance(led['halt'], dict)))
    if not ok:
        raise Unreadable('the Codex API key spend record has a value that is not valid')
    return led


def _read_ledger_or_none() -> Optional[Dict[str, Any]]:
    try:
        return _read_ledger()
    except Unreadable as e:
        _log(f'[codex-key] {e}', flush=True)
        return None


def _write_ledger(led: Dict[str, Any]) -> None:
    write_json_atomic(ledger_path(), led, indent=1)


@contextmanager
def _change() -> Iterator[Dict[str, Any]]:
    """Read strictly, let the caller edit, write once. An exception inside
    writes nothing; an unreadable file raises before anything is written."""
    with transaction(ledger_path()):
        led = _read_ledger()
        yield led
        _write_ledger(led)


def _window_for(led: Dict[str, Any], proof_reset: datetime, at: datetime) -> Dict[str, Any]:
    """The window this spend belongs to, opening one only when the stored reset
    time has PASSED (an early reset or a drifting value never refills the cap)."""
    win = led['window']
    if win is not None:
        stored = parse_time(win['resets_at'])
        assert stored is not None  # _check_window
        if at < stored:
            return win
        if proof_reset - stored <= SAME_WINDOW_DRIFT:
            win['resets_at'] = _iso(max(proof_reset, stored))
            return win
        led['closed'] = (led['closed'] + [win])[-CLOSED_WINDOWS_KEPT:]
    led['window'] = {'id': uuid4().hex, 'opened_at': _iso(at), 'resets_at': _iso(proof_reset),
                     'spent_usd': 0.0, 'runs': 0, 'cap_notified': False}
    return led['window']


def _live_total(led: Dict[str, Any]) -> float:
    return sum(float(r['live_usd']) for r in led['runs'].values())


def _reserve_total(led: Dict[str, Any]) -> float:
    return sum(float(r['reserve_usd']) for r in led['runs'].values())


# ── the gate ─────────────────────────────────────────────────────────────────

def reserve(*, session_id: str, model: str, resets_at: Any, secret_version: str,
            baseline: Dict[str, Any], kind: str = 'turn', thread_id: str = '',
            dry_run: bool = False) -> 'Reservation | Refusal':
    """Check everything this module can check and set the money aside, in one
    step. `secret_version` is the vault entry's `updated_at`: a halt taken
    against an older version of the key no longer applies. `dry_run` gives the
    same answer and sets nothing aside."""
    notices: List[Tuple[str, str]] = []
    answer = _reserve(session_id, model, resets_at, secret_version, baseline, kind, thread_id,
                      dry_run, notices)
    for title, body in notices:     # sending is slow, so never while the lock is held
        notify(title, body)
    return answer


def _reserve(session_id: str, model: str, resets_at: Any, secret_version: str,
             baseline: Dict[str, Any], kind: str, thread_id: str, dry_run: bool,
             notices: List[Tuple[str, str]]) -> 'Reservation | Refusal':
    try:
        with transaction(ledger_path()):
            settings = load_settings()
            if not settings['enabled']:
                return Refusal('off', 'running Codex on an OpenAI API key is turned off')
            if not settings['secret_name']:
                return Refusal('key_missing', 'no vault entry is chosen for the OpenAI API key')
            row = prices.rates(model, settings['prices'])
            if row is None:
                return Refusal('unpriced', (
                    f'Clayrune has no API price for the model "{model}"' if model else
                    'no model is chosen for this chat, so its API price is unknown')
                    + '. Pick a priced model')
            led = _read_ledger()
            halt = led.get('halt')
            if halt:
                if halt.get('secret_name') == settings['secret_name'] and (
                        not secret_version or halt.get('secret_version') == secret_version):
                    return Refusal(f"halted_{halt.get('kind') or 'unknown'}",
                                   str(halt.get('reason') or 'the OpenAI API key is halted'))
                led.pop('halt')
            at = now()
            reset = parse_time(resets_at)
            if reset is None or not at < reset <= at + MAX_WINDOW_AHEAD:
                return Refusal('window_unknown',
                               'the weekly reset time is not known, so spending cannot be capped')
            win = _window_for(led, reset, at)
            if len(led['runs']) >= settings['max_runs']:
                return Refusal('busy', (
                    f"{len(led['runs'])} Codex run{'s are' if len(led['runs']) != 1 else ' is'} "
                    f"already on the OpenAI API key (limit {settings['max_runs']})"
                    '. Try again when one finishes'))
            need = prices.reserve_usd(row)
            cap, spent = float(settings['cap_usd']), float(win['spent_usd'])
            running = _live_total(led) + _reserve_total(led)
            if cap - spent - running < need:
                return _cap_refusal(led, win, cap, spent, running, need, notices)
            if dry_run:
                return Reservation('', need, win['id'])
            run_id = uuid4().hex
            led['runs'][run_id] = {
                'session_id': session_id, 'thread_id': thread_id, 'kind': kind,
                'model': model, 'rates': row, 'window': win['id'], 'reserve_usd': need,
                'live_usd': 0.0, 'baseline': dict(baseline), 'pid': None,
                'create_time': None, 'started_at': _iso(at),
                'secret_name': settings['secret_name'], 'secret_version': secret_version}
            win['runs'] += 1
            _write_ledger(led)
            return Reservation(run_id, need, win['id'])
    except Unreadable as e:
        return Refusal('unreadable', f'{e}, so nothing may be spent')
    except OSError as e:
        _log(f'[codex-key] reservation failed: {type(e).__name__}', flush=True)
        return Refusal('unreadable', 'the Codex API key spend record could not be written, '
                                     'so nothing may be spent')


def _cap_refusal(led: Dict[str, Any], win: Dict[str, Any], cap: float, spent: float,
                 running: float, need: float, notices: List[Tuple[str, str]]) -> Refusal:
    left = f'${need:.2f} must be free to start a run'
    resets = show_time(win['resets_at'])
    if running and cap - spent >= need:
        return Refusal('cap_held', (
            f'${spent:.2f} of the ${cap:.2f} cap is spent and ${running:.2f} is held by Codex '
            f'runs in progress; {left}. Try again when one finishes'))
    first = not win.get('cap_notified')
    if first:
        win['cap_notified'] = True
        _write_ledger(led)
    message = (f'the OpenAI API key cap is reached: ${spent:.2f} of ${cap:.2f} spent, '
               f'{left}. The Codex weekly quota resets {resets}')
    if first:
        notices.append(('Codex: OpenAI API key cap reached',
                        message[0].upper() + message[1:] + '.'))
    return Refusal('cap', message)


# ── a running run ────────────────────────────────────────────────────────────

def attach(run_id: str, *, pid: Optional[int] = None, create_time: Optional[float] = None,
           thread_id: str = '', baseline: Optional[Dict[str, Any]] = None) -> bool:
    """Record what is only known after the start. False = the row is gone.
    Raises Unreadable / OSError; the caller must then stop the process."""
    with _change() as led:
        row = led['runs'].get(run_id)
        if row is None:
            return False
        if pid is not None:
            row['pid'], row['create_time'] = int(pid), create_time
        if thread_id:
            row['thread_id'] = thread_id
        if baseline is not None:
            row['baseline'] = dict(baseline)
        return True


def report_live(run_id: str, live_usd: float) -> Optional[float]:
    """Update one run's live spend. Returns cap - spent - live spend of ALL key
    runs, or None when the row is gone. Raises Unreadable / OSError."""
    with _change() as led:
        row = led['runs'].get(run_id)
        if row is None:
            return None
        row['live_usd'] = max(float(row['live_usd']), round(float(live_usd), 8))
        win = led['window']
        spent = float(win['spent_usd']) if win else 0.0
        return float(load_settings()['cap_usd']) - spent - _live_total(led)


def release(run_id: str) -> bool:
    """Drop a reservation whose process never started. Costs nothing."""
    with _change() as led:
        row = led['runs'].get(run_id)
        if row is None:
            return False
        if row['pid'] is not None:
            raise ValueError('a run that started must be settled, not released')
        del led['runs'][run_id]
        win = led['window']
        if win and win['id'] == row['window'] and win['runs'] > 0:
            win['runs'] -= 1
        return True


def settle(run_id: str, usd: float, *, how: str,
           tokens: Optional[Dict[str, int]] = None) -> Optional[float]:
    """Book a finished run once: its cost joins the window and its row goes, in
    one write. Returns the dollars booked, or None if it was settled already.
    Never books less than the live figure the gate has been counting."""
    with _change() as led:
        row = led['runs'].pop(run_id, None)
        if row is None:
            return None
        cost = round(max(float(usd), float(row['live_usd'])), 8)
        win = next((w for w in [led['window']] + led['closed'][::-1]
                    if w and w['id'] == row['window']), led['window'])
        if win is not None:
            win['spent_usd'] = round(float(win['spent_usd']) + cost, 8)
        led['entries'] = (led['entries'] + [{
            'run_id': run_id, 'session_id': row['session_id'], 'kind': row.get('kind', 'turn'),
            'model': row['model'], 'usd': cost, 'how': how, 'tokens': tokens or {},
            'started_at': row.get('started_at', ''), 'settled_at': _iso(now()),
            'window': row['window']}])[-ENTRIES_KEPT:]
        return cost


def running() -> Dict[str, Dict[str, Any]]:
    """Every unsettled run, by run id. Raises Unreadable."""
    if not ledger_path().exists():
        return {}
    with transaction(ledger_path()):
        return dict(_read_ledger()['runs'])


def session_cost(session_id: str) -> Optional[float]:
    """Clayrune's count of what this chat has spent on the key (kept entries).
    None = the record cannot be read, which is not the same as nothing spent."""
    if not ledger_path().exists():
        return None if record_missing() else 0.0
    led = _read_ledger_or_none()
    if led is None:
        return None
    return round(sum(float(e.get('usd') or 0) for e in led['entries']
                     if e.get('session_id') == session_id)
                 + sum(float(r['live_usd']) for r in led['runs'].values()
                       if r['session_id'] == session_id), 6)


# ── halt ─────────────────────────────────────────────────────────────────────

HALT_TEXT = {
    'key_rejected': 'OpenAI rejected the API key',
    'balance_empty': 'the OpenAI account has no API credit left',
    'org_not_allowed': "OpenAI does not let this organization's key run Codex while it is enrolled "
                       'in the monthly API credits benefit. The organization owner can cancel the '
                       "benefit in OpenAI's billing settings, or you can use a key from another "
                       'organization',
}


def halt(kind: str, *, secret_name: str, secret_version: str) -> None:
    """Stop all key spending until a person acts or the vault entry changes.
    One notice per halt."""
    reason = HALT_TEXT.get(kind, 'the OpenAI API key stopped working')
    fresh = False
    try:
        with _change() as led:
            fresh = not led.get('halt')
            led['halt'] = {'kind': kind, 'reason': reason, 'at': _iso(now()),
                           'secret_name': secret_name, 'secret_version': secret_version}
    except (Unreadable, OSError) as e:
        # The gate refuses on an unreadable ledger anyway.
        _log(f'[codex-key] halt could not be recorded: {type(e).__name__}', flush=True)
    if fresh:
        notify('Codex: OpenAI API key stopped', (
            f'{reason[0].upper()}{reason[1:]}. Codex runs on the key are stopped until you fix '
            'it in Settings > Agent Providers > Codex.'))


def clear_halt() -> bool:
    """Try again. The route asks for the passcode first."""
    with _change() as led:
        return led.pop('halt', None) is not None


def claim_cap_notice() -> bool:
    """True once per window: the caller owns this window's one cap notice."""
    with _change() as led:
        win = led['window']
        if win is None or win.get('cap_notified'):
            return False
        win['cap_notified'] = True
        return True


def notify_cap(spent_line: str) -> None:
    try:
        if claim_cap_notice():
            notify('Codex: OpenAI API key cap reached', spent_line)
    except (Unreadable, OSError) as e:
        _log(f'[codex-key] cap notice skipped: {type(e).__name__}', flush=True)


def notify(title: str, body: str) -> None:
    """The existing push path, never email. Best effort. It can take seconds, so
    never call it while the ledger lock is held."""
    try:
        if _notifier is not None:
            _notifier(title, body)
            return
        from mc.blueprints import push_mobile as _push
        _push._notify_push(title, body, kind='agent')
    except Exception as e:
        _log(f'[codex-key] notice failed: {e}', flush=True)


# ── status ───────────────────────────────────────────────────────────────────

def status() -> Dict[str, Any]:
    """What Settings and the usage view show. The vault entry's NAME only."""
    base: Dict[str, Any] = {
        'cost_basis': "Clayrune's own count (tokens x price), not OpenAI's bill",
        'price_source': prices.SOURCE_URL, 'prices_read_on': prices.READ_ON,
        'tier': 'standard', 'context_window': prices.KEY_CONTEXT_WINDOW,
        'window': None, 'running': [], 'recent': [], 'halt': None, 'can_restart_count': False}
    try:
        s = load_settings()
    except Unreadable as e:
        return {**base, 'state': 'unreadable', 'reason': str(e), 'settings': None,
                'models': prices.price_list(), 'worst_case_overshoot_usd': {}}
    base['settings'] = s
    base['models'] = prices.price_list(s['prices'])
    base['worst_case_overshoot_usd'] = {
        m: round(r['overshoot_per_run_usd'] * s['max_runs'], 6)
        for m, r in base['models'].items()}
    led: Optional[Dict[str, Any]] = None
    if ledger_path().exists():
        led = _read_ledger_or_none()
        if led is None:
            return {**base, 'state': 'unreadable',
                    'reason': 'the Codex API key spend record could not be read',
                    'can_restart_count': True}
    elif s['enabled']:
        return {**base, 'state': 'unreadable', 'can_restart_count': True,
                'reason': 'the Codex API key spend record is missing'}
    if led is not None:
        win = led['window']
        if win:
            live = _live_total(led)
            ended = (parse_time(win['resets_at']) or now()) <= now()
            base['window'] = {
                'opened_at': win.get('opened_at'), 'resets_at': win['resets_at'],
                'ended': ended, 'spent_usd': round(float(win['spent_usd']), 6),
                'live_usd': round(live, 6), 'held_usd': round(_reserve_total(led), 6),
                'left_usd': round(max(0.0, s['cap_usd'] - float(win['spent_usd']) - live), 6),
                'runs': win['runs']}
        base['running'] = [{
            'run_id': rid, 'session_id': r['session_id'], 'model': r['model'],
            'live_usd': r['live_usd'], 'started_at': r.get('started_at')}
            for rid, r in led['runs'].items()]
        base['recent'] = [{k: e.get(k) for k in (
            'run_id', 'session_id', 'kind', 'model', 'usd', 'how', 'started_at', 'settled_at')}
            for e in led['entries'][:-RECENT_SHOWN - 1:-1]]
        h = led.get('halt')
        if h:
            base['halt'] = {'kind': h.get('kind'), 'reason': h.get('reason'), 'at': h.get('at')}
    if not s['enabled']:
        state, reason = 'off', ''
        base['can_restart_count'] = record_missing()
    elif base['halt']:
        state, reason = 'halted', base['halt']['reason']
    elif not s['secret_name']:
        state, reason = 'needs_setup', 'no vault entry is chosen'
    elif base['window'] and not base['window']['ended'] and base['window']['left_usd'] <= 0:
        state, reason = 'cap_reached', 'the cap for this window is spent'
    else:
        state, reason = 'ready', ''
    return {**base, 'state': state, 'reason': reason}
