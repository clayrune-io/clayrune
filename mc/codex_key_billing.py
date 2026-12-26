"""Which account a Codex run bills, and how a key-billed one is started.

docs/CODEX_KEY_BILLING_SPEC.md sections 1, 4 and 7. Every Codex turn is its own
process, so `spawn_turn` decides again for each one:

  weekly quota not proven out   the subscription, argv and env untouched
  proven out, gate passes       the OpenAI API key, metered (codex_key_meter)
  proven out, gate refuses      KeyRefused, naming the cause; nothing starts

`decide` is the proof, `codex_key_budget.reserve` is the gate. The key's value
stays inside this server: Codex gets a token that only works at this run's lane
of mc/codex_key_relay.py, because Codex passes its environment on to the user's
hooks and `notify` program. The key is never put in an environment, argv, a
session record, a file or a log, and a key-billed child's output is scrubbed of
it (OpenAI's error text could repeat it) before anyone reads it.

Wording rule for chat lines and errors here: say "weekly allowance", never
"quota", "usage limit" or "rate limit". agent_routes and explain_exit_error
read those words in a chat log as proof that the SUBSCRIPTION is out.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from mc import allowance_state as _allowance
from mc import codex_key_budget as budget
from mc import codex_key_meter as meter
from mc import codex_key_prices as prices
from mc import codex_key_relay as relay
from mc.core import _log

KEY_ENV = 'CODEX_API_KEY'
READING_MAX_AGE_S = 300.0
PROBE_RETRY_S = 30.0
# A 5-hour window cannot reset later than this after it was reported.
SHORT_WINDOW = timedelta(hours=5)
WEEK_MINUTES = 7 * 24 * 60
SETTLE_WAIT_S = 15.0
_UNLIMITED = 1e15          # credits, kept in a JSON file
_SOME = 1e-6
ONESHOT_TIMEOUT_S = 180

# Measured against codex-cli 0.180.0 with a fake local API (2026-12-25):
#   service_tier alone does not undo a resumed thread's saved priority tier;
#     features.fast_mode=false does.
#   agents.enabled=false would be saved in the thread and leave sub-agents off
#     on the subscription afterwards; a cap of one thread is not saved, and
#     refuses both spawning and re-tasking a sub-agent.
_PINS = (
    'service_tier="default"',
    'features.fast_mode=false',
    'web_search="disabled"',
    'features.multi_agent=false',
    'features.multi_agent_v2.max_concurrent_threads_per_session=1',
    'features.image_generation=false',
    'features.memories=false',
)


class KeyRefused(ValueError):
    """The weekly allowance is out and this run may not use the key either."""

    def __init__(self, refusal: budget.Refusal, resets_at: Any = None) -> None:
        self.code = refusal.code
        when = f' until {budget.show_time(resets_at)}' if resets_at else ''
        super().__init__(f'The Codex weekly allowance is used up{when}, and this run could not '
                         f'use the OpenAI API key: {refusal.message}.')


class Decision(NamedTuple):
    kind: str                       # 'subscription' or 'key'
    resets_at: Optional[datetime]   # the weekly reset, when kind is 'key'


SUBSCRIPTION = Decision('subscription', None)


# ── the live reading ─────────────────────────────────────────────────────────

_lock = threading.Lock()
_reading: Optional[Tuple[datetime, Dict[str, Any]]] = None
_probe_failed_at: Optional[float] = None


def note_reading(snapshot: Any) -> None:
    """Keep the newest live answer from CodexRuntime.read_rate_limits."""
    global _reading
    if isinstance(snapshot, dict):
        with _lock:
            _reading = (budget.now(), snapshot)


def forget_readings() -> None:
    global _reading, _probe_failed_at
    with _lock:
        _reading = _probe_failed_at = None


def _fresh_reading(newer_than: Optional[datetime]) -> Optional[Dict[str, Any]]:
    with _lock:
        held = _reading
    if held is None:
        return None
    at, snapshot = held
    age = (budget.now() - at).total_seconds()
    if not 0 <= age <= READING_MAX_AGE_S or (newer_than is not None and at < newer_than):
        return None
    return snapshot


def _read_live() -> Optional[Dict[str, Any]]:
    """Ask Codex's own account service: no turn, no tokens. Only ever called
    while a refusal record stands, never for an ordinary start."""
    global _probe_failed_at
    with _lock:
        if _probe_failed_at is not None and time.monotonic() - _probe_failed_at < PROBE_RETRY_S:
            return None
    try:
        from mc.agent_runtime import get_runtime
        snapshot = getattr(get_runtime('codex'), 'read_rate_limits')()
    except Exception as e:
        _log(f'[codex-key] live quota reading failed: {type(e).__name__}', flush=True)
        snapshot = None
    if isinstance(snapshot, dict):
        note_reading(snapshot)
        return snapshot
    with _lock:
        _probe_failed_at = time.monotonic()
    return None


def _moment(value: Any) -> Optional[datetime]:
    """A vendor time: epoch seconds, or ISO text (no zone = this machine's)."""
    try:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, timezone.utc)
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def weekly_out(snapshot: Mapping[str, Any]) -> Optional[datetime]:
    """The weekly window's reset time when that window is at 100% or is named
    as the limit reached, else None. The window is known by its duration."""
    limits = snapshot.get('rate_limits')
    if not isinstance(limits, dict):
        return None
    named = str(limits.get('rate_limit_reached_type') or '').lower()
    for slot in ('primary', 'secondary'):
        win = limits.get(slot)
        if not isinstance(win, dict):
            continue
        minutes, used = win.get('window_minutes'), win.get('used_percent')
        if (isinstance(minutes, bool) or not isinstance(minutes, (int, float))
                or abs(minutes - WEEK_MINUTES) > 60):
            continue
        full = (not isinstance(used, bool) and isinstance(used, (int, float)) and used >= 100)
        if full or named == slot or 'weekly' in named:
            reset = _moment(win.get('resets_at'))
            if reset is not None and reset > budget.now():
                return reset
    return None


def _credit_balance(snapshot: Mapping[str, Any]) -> float:
    """Bought ChatGPT credits left, as a number that can be compared. An entry
    that says there are some but not how many counts as the least amount."""
    credits = (snapshot.get('rate_limits') or {}).get('credits')
    if not isinstance(credits, dict):
        return 0.0
    if credits.get('unlimited'):
        return _UNLIMITED
    try:
        balance = float(credits.get('balance') or 0)
    except (TypeError, ValueError):
        balance = 0.0
    balance = min(balance, _UNLIMITED) if balance > 0 else 0.0      # NaN is 0 too
    return balance or (_SOME if credits.get('has_credits') else 0.0)


def _has_credits(snapshot: Mapping[str, Any]) -> bool:
    return _credit_balance(snapshot) > 0


def _credits_were_bought(rec: Mapping[str, Any], snapshot: Mapping[str, Any]) -> bool:
    """More credits than when the subscription refused. The first reading after
    a refusal is kept with it; only a HIGHER balance later is a purchase, so an
    old balance that Codex would not use is not tried again at every message."""
    balance, seen = _credit_balance(snapshot), rec.get('credit_balance')
    if isinstance(seen, bool) or not isinstance(seen, (int, float)):
        _allowance.note_credit_balance('codex', str(rec.get('recorded_at') or ''), balance)
        return False
    return balance > seen


def _record_proof(rec: Mapping[str, Any]) -> Optional[datetime]:
    if rec.get('status') == 'unverified' or rec.get('verified') is False:
        return None
    reset, made = _moment(rec.get('resets_at')), _moment(rec.get('recorded_at'))
    if reset is None or made is None or reset <= budget.now() or reset - made <= SHORT_WINDOW:
        return None
    return reset


def proven_out() -> Optional[datetime]:
    """The weekly reset time when the weekly allowance is PROVEN used up, else
    None. A live answer that says usage is allowed also clears the record, and so
    does one that shows credits bought since the refusal."""
    from mc.allowance_probe import ordinary_usage_allowed_from
    rec = _allowance.get('codex')
    snapshot = _fresh_reading(_moment(rec.get('recorded_at')) if rec else None)
    if snapshot is None and rec:
        snapshot = _read_live()
    if snapshot is None:
        return _record_proof(rec) if rec else None
    if ordinary_usage_allowed_from(snapshot) is True:
        if rec:
            _allowance.clear_exhaustion('codex')
        return None
    if rec and _credits_were_bought(rec, snapshot):
        _allowance.clear_exhaustion('codex')
        return None         # the subscription is tried again; a refusal is a new record
    if not rec and _has_credits(snapshot):
        return None         # bought ChatGPT credits may still carry the run
    return weekly_out(snapshot)


def server_has_key(env: Optional[Mapping[str, str]] = None) -> bool:
    """An install that already runs Codex on an API key is left alone."""
    return bool(os.environ.get(KEY_ENV) or (env or {}).get(KEY_ENV))


def decide(env: Optional[Mapping[str, str]] = None) -> Decision:
    """Which account the next Codex run bills. Spends nothing, reserves nothing."""
    if server_has_key(env) or not budget.wired():
        return SUBSCRIPTION
    try:
        if not budget.load_settings()['enabled']:
            return SUBSCRIPTION
    except budget.Unreadable:
        pass                # reserve() refuses on the same file, naming it
    reset = proven_out()
    return Decision('key', reset) if reset is not None else SUBSCRIPTION


# ── the vault ────────────────────────────────────────────────────────────────

def _secret_version(name: str) -> Optional[str]:
    """The entry's `updated_at`, or None when there is no such entry."""
    from mc import secrets_store
    for row in secrets_store.list_secrets():
        if row.get('name') == name:
            return str(row.get('updated_at') or '')
    return None


def _secret_value(name: str, project_id: str, unattended: bool) -> str:
    from mc import secrets_store
    return secrets_store.get_secret_value(name, consumer='codex-key-billing',
                                          project_id=project_id or None, unattended=unattended)


def _secret_opens(name: str) -> bool:
    from mc import secrets_store
    return secrets_store.is_readable(name)


def _vault_refusal(e: Exception) -> budget.Refusal:
    from mc import secrets_store as vault
    if isinstance(e, vault.VaultLocked):
        return budget.Refusal('vault_locked', 'the vault is locked. Unlock it in Settings > Secrets')
    if isinstance(e, vault.SecretNotFound):
        return budget.Refusal('key_missing', 'the chosen vault entry does not exist')
    if isinstance(e, vault.SecretDenied):
        return budget.Refusal('key_denied', 'the chosen vault entry may not be used by this run')
    return budget.Refusal('vault_unreadable', 'the chosen vault entry could not be read')


def _chosen_entry() -> 'Tuple[str, str] | budget.Refusal':
    """(vault entry name, its version), or why there is none."""
    try:
        name = budget.load_settings()['secret_name']
    except budget.Unreadable as e:
        return budget.Refusal('unreadable', f'{e}, so nothing may be spent')
    if not name:
        return budget.Refusal('key_missing', 'no vault entry is chosen for the OpenAI API key')
    try:
        version = _secret_version(name)
    except Exception as e:
        return _vault_refusal(e)
    if version is None:
        return budget.Refusal('key_missing', 'the chosen vault entry does not exist')
    return name, version


# ── the child's configuration ────────────────────────────────────────────────

def _codex_config(path: Path) -> Dict[str, Any]:
    import tomllib
    try:
        return tomllib.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}


def _config_paths(cwd: Any, env: Mapping[str, str]) -> List[Path]:
    home = Path(env.get('CODEX_HOME') or Path.home() / '.codex')
    paths = [home / 'config.toml']
    if cwd:
        here = Path(cwd).resolve()
        paths += [d / '.codex' / 'config.toml' for d in (here, *here.parents)]
    return list(dict.fromkeys(paths))


def child_config(cwd: Any, env: Mapping[str, str]) -> 'List[str] | budget.Refusal':
    """The `-c` pins for a key-billed run. Refuses a Codex setup that would send
    the key somewhere other than OpenAI, or hand it to an MCP server."""
    exclude: List[str] = []
    if env.get('OPENAI_BASE_URL'):
        return budget.Refusal('endpoint', 'Codex is set to use another server than OpenAI')
    for path in _config_paths(cwd, env):
        try:
            cfg = _codex_config(path)
        except (OSError, ValueError):
            return budget.Refusal('config', 'a Codex config.toml could not be read')
        profile = (cfg.get('profiles') or {}).get(cfg.get('profile') or '') or {}
        for part in (cfg, profile):
            if (part.get('model_provider') or 'openai') != 'openai' or part.get('openai_base_url'):
                return budget.Refusal('endpoint', 'Codex is set to use another server than OpenAI')
        if 'openai' in (cfg.get('model_providers') or {}):
            return budget.Refusal('endpoint', 'Codex is set to use another server than OpenAI')
        for server in (cfg.get('mcp_servers') or {}).values():
            if isinstance(server, dict) and KEY_ENV in json.dumps(server, default=str):
                return budget.Refusal('config', f'an MCP server in config.toml asks for {KEY_ENV}')
        own = (cfg.get('shell_environment_policy') or {}).get('exclude')
        exclude += [x for x in own if isinstance(x, str)] if isinstance(own, list) else []
    exclude = list(dict.fromkeys([KEY_ENV, *exclude]))
    out: List[str] = []
    for pin in (*_PINS, f'model_context_window={prices.KEY_CONTEXT_WINDOW}',
                f'shell_environment_policy.exclude={json.dumps(exclude)}'):
        out += ['-c', pin]
    return out


def argv_value(cmd: Sequence[Any], flag: str) -> str:
    """The value the CLI will use for `flag`: its last one."""
    found = ''
    for a, b in zip(cmd, list(cmd)[1:]):
        if a == flag:
            found = str(b)
    return found


def argv_thread(cmd: Sequence[Any]) -> str:
    """The thread id of an `exec resume <id>` command, or ''."""
    parts = [str(x) for x in cmd]
    for i, a in enumerate(parts[:-2]):
        if a == 'exec' and parts[i + 1] == 'resume':
            return parts[i + 2]
    return ''


# ── one turn ─────────────────────────────────────────────────────────────────

class Turn:
    """What the reader of one Codex process needs to know about its billing."""

    def __init__(self, model: str = '', run: Optional[meter.KeyRun] = None,
                 secrets: Sequence[str] = (), replay: bool = False) -> None:
        self.model = model
        self.run = run
        self.replay = replay        # already the one automatic second start
        self.produced = False       # any output or tool call
        self.started = False        # the thread was announced
        self.limit: Optional[Dict[str, Any]] = None
        self.failed = False         # the last error line ended the turn
        self.error_shown = False
        self._secret = [x for x in secrets if x]

    def scrub(self, text: str) -> str:
        if self._secret:
            from mc.secrets_store import redaction_forms
            forms = {f for x in self._secret for f in (x, *redaction_forms(x))}
            for form in sorted(forms, key=len, reverse=True):
                if form:
                    text = text.replace(form, '[OpenAI API key]')
        return text


_runs_lock = threading.Lock()
_runs: Dict[str, meter.KeyRun] = {}      # session id -> its latest key run


def _wait_settled(session_id: str) -> bool:
    """Let this chat's previous key run finish its count: a new turn writes to
    the same conversation file."""
    with _runs_lock:
        run = _runs.get(session_id)
    return run is None or run.settled.wait(SETTLE_WAIT_S)


def _drain() -> None:
    """Wait for runs whose process has ended but whose count is not booked yet,
    so a message sent right after a turn is not refused over its reserve."""
    with _runs_lock:
        ended = [r for r in _runs.values() if not r.settled.is_set() and not r.running()]
    for run in ended:
        run.settled.wait(SETTLE_WAIT_S / 3)


def turn_of(proc: Any) -> Optional[Turn]:
    turn = getattr(proc, '_mc_codex_turn', None)
    return turn if isinstance(turn, Turn) else None


def key_billed(proc: Any) -> bool:
    turn = turn_of(proc)
    return turn is not None and turn.run is not None


def _attach(proc: Any, turn: Turn) -> None:
    try:
        proc._mc_codex_turn = turn
    except AttributeError:
        pass                        # a test double with slots


def _say(session: Dict[str, Any], text: str) -> None:
    from mc.core import TimestampedLines
    session.setdefault('log_lines', TimestampedLines()).append(f'[codex] {text}')


def _unattended(session: Mapping[str, Any]) -> bool:
    return session.get('trigger_type') != 'manual'


def _open_run(*, session_id: str, model: str, thread_id: str, resets_at: Any, kind: str,
              project_id: str, unattended: bool, cwd: Any, env: Mapping[str, str]
              ) -> 'Tuple[meter.KeyRun, List[str], Dict[str, str], List[str]]':
    """Every check, then the reservation, then the key. Gives the run, the argv
    pins, the child's environment and what must not be shown from its output.
    Raises KeyRefused with nothing held."""
    def refuse(r: budget.Refusal) -> KeyRefused:
        return KeyRefused(r, resets_at)

    entry = _chosen_entry()
    if isinstance(entry, budget.Refusal):
        raise refuse(entry)
    name, version = entry
    pins = child_config(cwd, env)
    if isinstance(pins, budget.Refusal):
        raise refuse(pins)
    try:
        baseline = meter.baseline_for(thread_id)
    except (meter.BadUsage, OSError):
        raise refuse(budget.Refusal('baseline', (
            'what this conversation has used so far could not be read, so its cost could not '
            'be counted. Start a new chat'))) from None
    held = budget.reserve(session_id=session_id, model=model, kind=kind, thread_id=thread_id,
                          resets_at=resets_at.isoformat() if resets_at else None,
                          secret_version=version, baseline=baseline)
    if isinstance(held, budget.Refusal):
        raise refuse(held)
    try:
        secret = _secret_value(name, project_id, unattended).strip()
        why = None if secret else budget.Refusal('key_missing', 'the chosen vault entry is empty')
    except Exception as e:
        secret, why = '', _vault_refusal(e)
    row = None
    if why is None:
        row = prices.rates(model, budget.load_settings()['prices'])
        if row is None:             # changed between the reservation and here
            why = budget.Refusal('unpriced', f'Clayrune has no API price for the model "{model}"')
    lane = None
    if why is None:
        try:
            lane = relay.open_lane(secret)
        except OSError as e:
            _log(f'[codex-key] the relay did not start: {type(e).__name__}', flush=True)
            why = budget.Refusal('relay', "Clayrune's connection to OpenAI could not be opened")
    if why is not None or row is None or lane is None:
        budget.release(held.run_id)
        raise refuse(why or budget.Refusal('unpriced', 'the model has no API price'))
    return (meter.KeyRun(run_id=held.run_id, session_id=session_id, model=model, row=row,
                         reserve_usd=held.reserve_usd, baseline=baseline, thread_id=thread_id,
                         secret_name=name, secret_version=version, cut=lane.close),
            [*pins, '-c', f'openai_base_url={json.dumps(relay.base_url())}'],
            {**relay.without_proxy(env), KEY_ENV: lane.token}, [secret, lane.token])


def _abandon(run: meter.KeyRun, error: BaseException) -> None:
    """The start raised. Free the money only if no process can exist."""
    if run.pid is not None:
        run.stop('start_failed')    # its meter settles it
        return
    run.cut_off()
    never = isinstance(error, FileNotFoundError) or getattr(error, '_mc_prechild_refusal', False)
    try:
        if never:
            budget.release(run.run_id)
        else:
            budget.settle(run.run_id, run.reserve_usd, how='reserve: the start failed')
    except (budget.Unreadable, OSError) as e:
        _log(f'[codex-key] a failed start could not be booked: {type(e).__name__}', flush=True)
    run.settled.set()


def spawn_turn(cmd: Sequence[Any], *, session: Dict[str, Any], session_id: str, engine: str,
               cwd: Any, env: Optional[Dict[str, str]],
               deliver: Optional[Callable[[Any], None]], spawn: Callable[..., Any]) -> Any:
    """The one start of every Codex turn. Other engines, and a Codex turn that
    bills the subscription, reach `spawn` with exactly what they passed in."""
    def plain() -> Any:
        return spawn(cmd, session_id=session_id, engine=engine, cwd=cwd, env=env, deliver=deliver)

    if engine != 'codex':
        return plain()
    must_be_key = bool(session.pop('_codex_require_key', False))
    replay = bool(session.pop('_codex_replay', False))
    settled = _wait_settled(session_id)
    choice = decide(env)
    model = argv_value(cmd, '-m')
    if choice.kind != 'key':
        if must_be_key:
            raise KeyRefused(budget.Refusal('changed', 'the account to use changed meanwhile'))
        proc = plain()
        _attach(proc, Turn(model, replay=replay))
        if session.pop('_codex_on_key', None):
            _say(session, 'The Codex weekly allowance is back. This chat runs on your '
                          'subscription again.')
        return proc
    if not settled:
        raise KeyRefused(budget.Refusal(
            'busy', "this chat's previous run is still being counted. Try again in a moment"),
            choice.resets_at)
    _drain()
    base = dict(os.environ if env is None else env)
    run, pins, child_env, hidden = _open_run(
        session_id=session_id, model=model, thread_id=argv_thread(cmd),
        resets_at=choice.resets_at, kind='turn', project_id=str(session.get('project_id') or ''),
        unattended=_unattended(session), cwd=cwd, env=base)

    def begin(p: Any) -> None:
        if run.pid is None:
            run.start(p.pid, alive=lambda: p.poll() is None)

    def deliver_metered(p: Any) -> None:
        begin(p)                    # on record before the prompt is written
        if deliver is not None:
            deliver(p)

    from mc import state
    # Never under the restart shim: its out.log would hold the child's raw output.
    cfg = {**state.CONFIG, 'agent_survive_restart_enabled': False}
    try:
        proc = spawn([*cmd, *pins], session_id=session_id, engine=engine, cwd=cwd, env=child_env,
                     deliver=deliver_metered if deliver is not None else None, cfg=cfg)
        begin(proc)
    except BaseException as e:
        _abandon(run, e)
        raise
    with _runs_lock:
        _runs[session_id] = run
    _attach(proc, Turn(model, run, hidden, replay=replay))
    for flag in ('_limit_resume_exhaustion', '_allowance_exhausted'):
        session.pop(flag, None)     # the key carries this turn; nothing waits for the reset
    if not session.get('_codex_on_key'):
        session['_codex_on_key'] = True
        _say(session, f'The Codex weekly allowance is used up until '
                      f'{budget.show_time(choice.resets_at)}. This chat now runs on your OpenAI '
                      f'API key.')
    return proc


def preview(model: str = '') -> Optional[str]:
    """For the dispatch gate, before anything starts. None = this feature has no
    say (today's rules apply), '' = the run may go ahead on the key, else the
    refusal. Holds nothing: `spawn_turn` decides again."""
    choice = decide()
    if choice.kind != 'key' or choice.resets_at is None:
        return None
    entry = _chosen_entry()
    refusal = entry if isinstance(entry, budget.Refusal) else None
    if refusal is None:
        assert not isinstance(entry, budget.Refusal)
        try:
            if not _secret_opens(entry[0]):
                refusal = budget.Refusal('vault_locked', (
                    'the vault is locked or the chosen entry cannot be opened'))
        except Exception as e:
            refusal = _vault_refusal(e)
        if refusal is None:
            _drain()
            held = budget.reserve(session_id='', model=model, baseline={}, dry_run=True,
                                  resets_at=choice.resets_at.isoformat(), secret_version=entry[1])
            refusal = held if isinstance(held, budget.Refusal) else None
    return str(KeyRefused(refusal, choice.resets_at)) if refusal else ''


def gate(vendor: str, model: str = '', project: Optional[Mapping[str, Any]] = None, *,
         native_model: bool = True) -> Optional[str]:
    """`preview` for a caller that holds a vendor and a requested model: None
    for any other vendor. With `native_model` False an empty model means the
    project's or global default, which is what a new chat will start with."""
    if vendor != 'codex':
        return None
    try:
        if decide().kind != 'key':
            return None
        from mc import engine_selection, provider_preferences, state
        from mc.agent_runtime import get_runtime
        if not model and not native_model:
            model, _ = engine_selection.resolve_model('codex', state.CONFIG, project)
        return preview(provider_preferences.resolve_tracking_request(get_runtime('codex'), model))
    except Exception as e:
        # Today's rules answer; spawn_turn still decides for itself before any
        # process starts, so nothing is spent on the strength of this.
        _log(f'[codex-key] gate check failed: {type(e).__name__}', flush=True)
        return None


# ── reading the process ──────────────────────────────────────────────────────

_REJECTED = re.compile(r'\b401\b|invalid_api_key|incorrect api key', re.I)
_NO_BALANCE = re.compile(r'insufficient_quota|exceeded your current quota|quota exceeded|'
                         r'credit_balance_exhausted|billing_hard_limit|billing details', re.I)
# The code is matched by its start: OpenAI names the reason after it.
_ORG_BARRED = re.compile(r'codex_byok_restricted|organization cannot be used for Codex', re.I)
_FOREIGN_THREAD = re.compile(r'invalid_encrypted_content|encrypted[ _]content', re.I)
_TRYING_AGAIN = re.compile(r'reconnecting\W*\d+/\d+', re.I)
_THROTTLED = re.compile(r'rate.?limit|\b429\b|too many requests|quota|usage.?limit|'
                        r'resource_exhausted', re.I)

_FAILURE_TEXT = {
    'org_not_allowed': "OpenAI does not let this organization's key run Codex while it is enrolled "
                       'in the monthly API credits benefit. Codex runs on the key are stopped. The '
                       "organization owner can cancel the benefit in OpenAI's billing settings, or "
                       'you can use a key from another organization. Then press Try again in '
                       'Settings > Agent Providers > Codex',
    'key_rejected': 'OpenAI rejected the API key. Codex runs on the key are stopped. Check it in '
                    'Settings > Agent Providers > Codex',
    'balance_empty': 'The OpenAI account has no API credit left. Codex runs on the key are stopped. '
                     'Add credit, then press Try again in Settings > Agent Providers > Codex',
    'foreign_thread': 'OpenAI could not continue this conversation on the API key',
}


def classify(text: str) -> str:
    for kind, pattern in (('org_not_allowed', _ORG_BARRED), ('key_rejected', _REJECTED),
                          ('balance_empty', _NO_BALANCE), ('foreign_thread', _FOREIGN_THREAD)):
        if pattern.search(text or ''):
            return kind
    return ''


def _note_failure(run: meter.KeyRun, text: str) -> None:
    """The run ENDED on `text`. Codex also prints errors it goes on to recover
    from ("Reconnecting... 1/5"); those are only `run.trouble`, and a run that
    ended on one of them may have had its next try under way."""
    kind = classify(text)
    if not kind or run.failure:
        return
    run.note_failure(kind, nothing_in_flight=not _TRYING_AGAIN.search(text))
    if kind in budget.HALT_TEXT:
        budget.halt(kind, secret_name=run.secret_name, secret_version=run.secret_version)


def observe_line(proc: Any, line: str) -> str:
    """Take note of one output line and return it safe to show. Never raises."""
    turn = turn_of(proc)
    if turn is None:
        return line
    line = turn.scrub(line)
    brace = line.find('{')
    if brace < 0:
        return line
    try:
        msg = json.loads(line[brace:])
        kind = msg.get('type') if isinstance(msg, dict) else None
        run = turn.run
        if kind == 'thread.started':
            turn.started = True
            if run is not None:
                run.note_thread(str(msg.get('thread_id') or ''))
        elif isinstance(kind, str) and kind.startswith('item.'):
            item = msg.get('item')
            # `error` items are notices the CLI prints before it does any work.
            if not (isinstance(item, dict) and item.get('type') == 'error'):
                turn.produced, turn.error_shown = True, False
                if run is not None:
                    run.note_output()
        elif kind in ('error', 'turn.failed') and run is not None:
            turn.failed = kind == 'turn.failed'
            run.trouble = line
            if turn.failed:
                _note_failure(run, line)
    except ValueError:
        pass
    except Exception as e:
        _log(f'[codex-key] reading a line failed: {type(e).__name__}', flush=True)
    return line


def observe_event(proc: Any, ev: Any) -> Any:
    """Keep a key run's errors from being read as the subscription's, and note
    when the subscription itself ran out."""
    from mc.agent_runtime import AgentEvent, EventType
    turn = turn_of(proc)
    if turn is None or ev is None:
        return ev
    if turn.run is None:
        if ev.type == EventType.ALLOWANCE_EXHAUSTED:
            turn.limit = dict(ev.payload)
        return ev
    if ev.type not in (EventType.ALLOWANCE_EXHAUSTED, EventType.ERROR, EventType.AUTH_ERROR):
        return ev
    text = str(ev.payload.get('text') or ev.payload.get('raw_ref') or '')
    if turn.failed or not (classify(text) or _THROTTLED.search(text)):
        turn.error_shown, shown = True, _key_error_text(turn, text)
    else:
        shown = 'A request to OpenAI failed'     # Codex may try again and succeed
    return AgentEvent(type=EventType.ERROR, provider=ev.provider, session_id=ev.session_id,
                      mc_session_id=ev.mc_session_id, timestamp=ev.timestamp,
                      payload={'text': shown}, raw=None)


def _key_error_text(turn: Turn, text: str) -> str:
    assert turn.run is not None
    kind = classify(text) or turn.run.failure
    if kind:
        return _FAILURE_TEXT[kind]
    if _THROTTLED.search(text):
        return 'OpenAI asked this API key to slow down. Try again in a minute'
    return turn.scrub(text) or 'The run on the OpenAI API key failed'


def reader_done(proc: Any, rc: Any, session: Mapping[str, Any]) -> None:
    """The process has ended and its output is read to the end."""
    turn = turn_of(proc)
    if turn is None or turn.run is None or rc == 0:
        return
    run = turn.run
    if not turn.started:
        # The CLI gave up before opening a conversation: it sent no request.
        run.note_failure('never_started', nothing_in_flight=True)
    elif run.trouble and not run.stopped and (
            session.get('_interrupted_pid') != getattr(proc, 'pid', None)):
        _note_failure(run, run.trouble)     # it ended by itself, on this error


# ── after the turn ───────────────────────────────────────────────────────────

_STOPPED_TEXT = {
    'cap': 'The OpenAI API key cap is reached, so this run was stopped part-way. The work so far '
           'is kept',
    'unmetered': 'This run was stopped because Clayrune could not count what it was spending on '
                 'the OpenAI API key. The work so far is kept',
    'unreadable': "This run was stopped because Clayrune's record of OpenAI API key spending could "
                  'not be used. The work so far is kept',
}


def _note(session: Dict[str, Any], text: str) -> None:
    """A chat line that is also what whoever started this run is told."""
    _say(session, text)
    session['_codex_account_note'] = f'Incomplete run. {text}'


def after_turn(runtime: Any, handle: Any, proc: Any, rc: Any, since: float) -> bool:
    """Called once by the reader that still owns the session. True = the turn
    was started again on the key, so that run's reader decides the outcome."""
    turn = turn_of(proc)
    session = handle.session_dict
    if turn is None or rc == 0 or session.get('_interrupted_pid') == getattr(proc, 'pid', -1):
        return False
    try:
        if turn.run is not None:
            return _after_key_turn(runtime, handle, turn, since)
        return _after_subscription_turn(runtime, handle, turn, since)
    except Exception as e:
        _log(f'[codex-key] after-turn step failed: {type(e).__name__}', flush=True)
        return False


def _rollout_error(runtime: Any, handle: Any, since: float) -> Optional[Dict[str, Any]]:
    from mc import codex_run_error
    return codex_run_error.read_rollout_error(codex_run_error.locate_rollout(
        runtime.transcript_path, handle.project_path, handle.session_dict), since)


def _after_key_turn(runtime: Any, handle: Any, turn: Turn, since: float) -> bool:
    run, session = turn.run, handle.session_dict
    assert run is not None
    if run.stopped:
        _note(session, _STOPPED_TEXT.get(run.stopped, _STOPPED_TEXT['unreadable']) + '.')
        return False
    err = _rollout_error(runtime, handle, since)
    text = turn.scrub(err['message']) if err else ''
    _note_failure(run, text)
    if run.failure == 'foreign_thread' and not turn.produced and not turn.replay:
        if _start_again(runtime, handle, turn, fresh=True):
            return True
    shown = _key_error_text(turn, text)
    if turn.error_shown:
        session['_codex_account_note'] = f'[codex error] {shown}.'
    else:
        _note(session, shown + '.')
    return False


def _after_subscription_turn(runtime: Any, handle: Any, turn: Turn, since: float) -> bool:
    session = handle.session_dict
    try:
        if server_has_key() or not budget.load_settings()['enabled']:
            return False
    except budget.Unreadable:
        return False
    if turn.limit is None:
        err = _rollout_error(runtime, handle, since)
        if not err or err['codex_error_info'] != 'usage_limit_exceeded':
            return False
        # The stream did not say so. Leave the recording and the chat line to
        # codex_run_error, which is the reader's own next step.
        from mc import codex_run_error
        codex_run_error.capture(session, codex_run_error.locate_rollout(
            runtime.transcript_path, handle.project_path, session), since)
        turn.limit = {'from': 'rollout'}
    choice = decide()
    if choice.kind != 'key':
        return False                # a 5-hour limit, or not provable
    if not turn.produced and not turn.replay:
        return _start_again(runtime, handle, turn, fresh=False)
    refusal = preview(turn.model)
    if refusal:
        _say(session, refusal)
        return False                # limit_resume keeps its wait for the reset
    # The key can carry the next message, so nothing should also wait for the
    # reset and continue this work a second time.
    for flag in ('_limit_resume_exhaustion', '_allowance_exhausted'):
        session.pop(flag, None)
    _note(session, 'The Codex weekly allowance ran out part-way through this turn. The work so '
                   'far is kept. The next message continues this conversation on your OpenAI API '
                   'key.')
    return False


def _start_again(runtime: Any, handle: Any, turn: Turn, *, fresh: bool) -> bool:
    """Run the same turn once more, on the key and nowhere else."""
    session = handle.session_dict
    prompt = session.get('_codex_last_prompt') or ''
    if not prompt:
        return False
    resume_id = session.get('_codex_last_resume') or ''
    if fresh:
        from mc.agent_runtime import _compose_respawn_prompt
        context = (session.get('_system_prompt') or '').strip()
        said = prompt[len(context):].lstrip('\n -') if context and prompt.startswith(context) else prompt
        prompt, resume_id = _compose_respawn_prompt(session, said), ''
        _say(session, 'OpenAI could not continue the earlier conversation on the API key, so this '
                      'turn starts a new one with the recent messages carried over.')
        try:
            from mc.blueprints.agent_routes import _carry_codex_usage
            _carry_codex_usage(session)
        except Exception as e:
            _log(f'[codex-key] token total not carried over: {type(e).__name__}', flush=True)
    session['_codex_require_key'] = session['_codex_replay'] = True
    try:
        runtime.respawn_turn(handle, turn.model, prompt, resume_id)
        return True
    except KeyRefused as e:
        _say(session, str(e))
    except Exception as e:
        _log(f'[codex-key] second start failed: {type(e).__name__}', flush=True)
        _say(session, 'This turn could not be started on the OpenAI API key.')
    finally:
        session.pop('_codex_require_key', None)
        session.pop('_codex_replay', None)
    return False


# ── one-shots ────────────────────────────────────────────────────────────────

def oneshot(cmd: Sequence[Any], prompt: str, *, cwd: str,
            popen_kwargs: Optional[Dict[str, Any]] = None
            ) -> 'Optional[subprocess.CompletedProcess[str]]':
    """A key-billed text transform, or None when the subscription should run it
    as today. Raises KeyRefused, or subprocess.TimeoutExpired like `run`."""
    choice = decide()
    if choice.kind != 'key':
        return None
    run, pins, env, hidden = _open_run(
        session_id='', model=argv_value(cmd, '-m'), thread_id='', resets_at=choice.resets_at,
        kind='oneshot', project_id='', unattended=True, cwd=None, env=os.environ)
    turn = Turn(run.model, run, hidden)
    full = [*cmd, *pins]
    try:
        proc = subprocess.Popen(full, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=cwd, env=env, text=True,
                                encoding='utf-8', errors='replace', **(popen_kwargs or {}))
    except BaseException as e:
        _abandon(run, e)
        raise
    out: List[str] = []
    err: List[str] = []
    timed_out = False
    try:
        run.bind(proc.pid, alive=lambda: proc.poll() is None)

        def read_out() -> None:
            for line in proc.stdout or ():
                line = turn.scrub(line)
                out.append(line)
                if '"item.started"' in line and not run.stopped:
                    run.stop('used a tool')     # one request is all that was set aside

        def read_err() -> None:
            err.extend(turn.scrub(x) for x in proc.stderr or ())

        def write() -> None:
            try:
                if proc.stdin:
                    proc.stdin.write(prompt)
                    proc.stdin.close()
            except (OSError, ValueError) as e:
                _log(f'[codex-key] one-shot prompt not delivered: {type(e).__name__}', flush=True)

        threads = [threading.Thread(target=f, daemon=True) for f in (read_out, read_err, write)]
        for t in threads:
            t.start()
        try:
            proc.wait(timeout=ONESHOT_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            timed_out = True
            run.stop('timeout')
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _log('[codex-key] a one-shot did not stop when asked', flush=True)
        for t in threads:
            t.join(5)
    finally:
        run.cut_off()
        if proc.poll() is None:         # its reserve stays held until it is gone
            run.end_then(lambda: _settle_oneshot(run, ''.join(out), ''.join(err), proc.returncode))
        else:
            _settle_oneshot(run, ''.join(out), ''.join(err), proc.returncode)
    if timed_out:
        raise subprocess.TimeoutExpired('codex', ONESHOT_TIMEOUT_S)
    rc = proc.returncode if not run.stopped else (proc.returncode or 1)
    stderr = _FAILURE_TEXT[run.failure] if run.failure in _FAILURE_TEXT else ''.join(err)
    stdout = '' if run.failure or run.stopped else ''.join(out)
    return subprocess.CompletedProcess(['codex'], rc, stdout, stderr)


def _settle_oneshot(run: meter.KeyRun, out: str, err: str, rc: Any) -> None:
    usd, how, tokens = meter.oneshot_cost(out, run.row, run.reserve_usd)
    if rc != 0 and not tokens and not run.stopped:
        errors: List[str] = []
        for line in out.splitlines():
            if '"turn.failed"' in line or '"type":"error"' in line.replace(' ', ''):
                errors.append(line)
            elif '"item.' in line:
                errors.clear()          # it recovered from those
        _note_failure(run, errors[-1] if errors else err)
        if run.failure and run.nothing_in_flight:
            usd, how = 0.0, 'no request was accepted'
    try:
        budget.settle(run.run_id, usd, how=how, tokens=tokens)
    except (budget.Unreadable, OSError) as e:
        _log(f'[codex-key] settlement failed: {type(e).__name__}', flush=True)
    run.settled.set()


# ── start-up and status ──────────────────────────────────────────────────────

def start_up() -> None:
    """Server start, after the previous server's leftovers were ended and before
    anything can start Codex: settle or adopt what was running."""
    for run in meter.recover():
        if run.session_id:
            with _runs_lock:
                _runs[run.session_id] = run


def status() -> Dict[str, Any]:
    out = budget.status()
    applies = not server_has_key()
    out['applies'] = applies
    if not applies:
        out['state'] = 'not_applicable'
        out['reason'] = (f'{KEY_ENV} is already set on this server, so every Codex run uses that '
                         'key and this feature does nothing')
    return out
