"""Per-child, sticky API billing for unattended Claude sessions (phase 2).

The key only enters the returned environment. Durable session fields contain
the billing choice and a bounded reason, never vault values or CLI errors.
"""
from __future__ import annotations

import math
import re
from typing import Any

from mc import api_credits_budget as budget
from mc import api_credits_offload as offload
from mc import api_credits_transport as transport
from mc.core import _log

FIELDS = ('billing', 'billing_reason', 'billing_preference', 'billing_oauth')
# Ron, 2026-12-09: the credit is for scheduled runs and background oneshots. A
# session an agent dispatched stays on the subscription until the last
# `dispatch_window_days` of the credit cycle, when it may spend what is left.
SCHEDULED = frozenset({'schedule', 'steward', 'night_review', 'night-review'})
DISPATCHED = frozenset({'dispatch', 'workflow', 'hivemind_orchestrator', 'hivemind_worker'})


def snapshot(session: dict) -> dict:
    return {k: session[k] for k in FIELDS if k in session}


def dispatch_window_open(settings: dict) -> bool:
    """True when the cycle has `dispatch_window_days` or fewer days left."""
    window = settings.get('dispatch_window_days', 7)
    if not window:
        return False
    return budget.cycle_days_left(budget._now(), settings['reset_day']) <= window


def _kind(provider: Any, trigger_type: Any, spawned_by: Any, notify_session: Any) -> str:
    """'scheduled', 'dispatch', or '' (attended, non-Claude, or unclassified)."""
    if (provider or 'claude') != 'claude' or trigger_type == 'manual':
        return ''
    if trigger_type in SCHEDULED:
        return 'scheduled'
    if trigger_type in DISPATCHED or spawned_by or notify_session:
        return 'dispatch'
    return ''


def _eligible_parts(provider: Any, trigger_type: Any, spawned_by: Any,
                    notify_session: Any, settings: dict | None = None,
                    billing: str = '') -> bool:
    """The one eligibility rule: eligible() and would_bill_credits() share it.

    A session already on credits keeps its choice (decision 3, sticky), so the
    window is only asked of one that has not started on credits yet.
    """
    kind = _kind(provider, trigger_type, spawned_by, notify_session)
    if kind == 'dispatch' and billing != 'credits':
        return dispatch_window_open(settings if settings is not None else budget.load_settings())
    return bool(kind)


def eligible(session: dict, settings: dict | None = None) -> bool:
    return _eligible_parts(session.get('provider'), session.get('trigger_type'),
                           session.get('_spawned_by'), session.get('_notify_session'),
                           settings, session.get('billing') or '')


def would_bill_credits(trigger_type: Any, spawned_by: Any, notify_session: Any,
                       model: str = '', *, billing: str = '',
                       billing_preference: str = 'auto') -> bool:
    """Would env_for_session put a Claude session with these facts on credits?

    Pre-spawn mirror of env_for_session's decision, read-only (no vault read,
    no session mutation). Used by the allowance gate so a dispatch that would
    bill the API key is not refused for an exhausted subscription. `billing`
    / `billing_preference` carry an existing session's sticky choice: a
    session already on subscription, or scheduled subscription-only, stays on
    the subscription and is still refused. Any failure answers False (the
    refusal stands), never a guess.
    """
    try:
        settings = budget.load_settings()
        if not _eligible_parts('claude', trigger_type, spawned_by, notify_session, settings, billing):
            return False
        if billing == 'subscription' or (billing_preference or 'auto') != 'auto':
            return False
        ok, _reason = budget.can_spend(offload.resolve_model(model or '', settings), settings)
        if not ok:
            return False
        if billing != 'credits' and _below_session_reserve(settings):
            return False
        return True
    except Exception as exc:
        _log(f'[api-credits-session] would_bill_credits failed: {type(exc).__name__}', flush=True)
        return False


def _below_session_reserve(settings: dict) -> bool:
    stop = settings['budget_usd'] * settings['stop_pct'] / 100
    return stop - budget.spent_this_cycle(settings) < settings['session_reserve_usd']


def _subscription(session: dict, reason: str) -> None:
    if session.get('billing') == 'credits':
        session['billing_oauth'] = True
    session.update(billing='subscription', billing_reason=reason)


def _gate(session: dict, settings: dict) -> tuple[bool, str]:
    model = offload.resolve_model(session.get('model') or session.get('agent_model') or '', settings)
    return budget.can_spend(model, settings)


def _oauth_env(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items()
            if k.upper() not in ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN')}


ACCOUNT_DIALOG_ENV = 'CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG'
_SPAWN = '_api_credits_spawn_billing'    # on the session: what the last spawn's env carried
_PROC = '_api_credits_billing'           # on proc_cost: what THIS process was spawned with


def env_for_session(session: dict, env: dict[str, str]) -> dict[str, str]:
    """Choose the child env, and record what it carries for the reader to bind.

    The marker is truth by construction: 'credits' only when the key is in the
    env this very call returns.
    """
    child = _env_for_session(session, env)
    if session.get('billing_oauth'):
        # Claude Code 2.1.341 (rolling out) stops `claude -p -r` before it
        # continues a session started under another account or API key. A
        # session moved off the API key resumes its credits conversation under
        # the OAuth login on purpose. The env var, not --allow-account-switch:
        # 2.1.337 rejects that flag as an unknown option.
        child[ACCOUNT_DIALOG_ENV] = '1'
    session[_SPAWN] = 'credits' if (session.get('billing') == 'credits'
                                     and child.get('ANTHROPIC_API_KEY')) else 'subscription'
    return child


def bind_spawn(session: dict, proc_cost: dict) -> None:
    """Pin this reader's process to the billing its spawn env carried.

    Called once by each reader right after it takes its counters. A later
    respawn changes the session's field, never the env a running child already
    holds, so booking reads this, not session['billing']. An adopted process
    keeps the value its checkpointed counters already hold.
    """
    marker = session.pop(_SPAWN, None)
    if isinstance(proc_cost, dict) and _PROC not in proc_cost and marker in ('credits', 'subscription'):
        proc_cost[_PROC] = marker


def _bills_credits(session: dict, proc_cost: dict) -> bool:
    """Does the process producing this event bill the API key?"""
    spawned = proc_cost.get(_PROC) if isinstance(proc_cost, dict) else None
    return (spawned or session.get('billing')) == 'credits'


def _env_for_session(session: dict, env: dict[str, str]) -> dict[str, str]:
    """A named exception AFTER provider scoping; never mutate the input env.

    Subscription remains sticky even if a later spawn could afford credits.
    Credits can only downgrade: stop/mode/key failures use OAuth thereafter.
    """
    child = dict(env)
    if session.get('billing') == 'credits' or session.get('billing_oauth'):
        child = _oauth_env(child)
    session.pop('_api_credits_respawn_required', None)
    try:
        settings = budget.load_settings()
        if session.get('billing') == 'subscription':
            return child
        if not eligible(session, settings):
            _subscription(session, 'dispatch_outside_window' if _kind(
                session.get('provider'), session.get('trigger_type'), session.get('_spawned_by'),
                session.get('_notify_session')) == 'dispatch' else 'attended_or_non_claude')
            return child
        if session.get('billing_preference', 'auto') != 'auto':
            _subscription(session, 'schedule_subscription')
            return child
        ok, reason = _gate(session, settings)
        if not ok:
            _subscription(session, reason)
            return child
        if session.get('billing') != 'credits' and _below_session_reserve(settings):
            _subscription(session, 'insufficient_session_reserve')
            return child
        from mc import secrets_store
        try:
            key = secrets_store.get_secret_value(settings['secret_name'],
                consumer='api-credits-session', unattended=True)
        except Exception as exc:
            _subscription(session, 'vault_unavailable')
            _log(f'[api-credits-session] vault read failed: {type(exc).__name__}', flush=True)
            return child
        if not isinstance(key, str) or not key.strip():
            _subscription(session, 'vault_secret_empty')
            return child
        session.update(billing='credits', billing_reason='')
        child = _oauth_env(child)
        child['ANTHROPIC_API_KEY'] = key
        return child
    except Exception as exc:
        _subscription(session, 'billing_unavailable')
        _log(f'[api-credits-session] billing gate failed: {type(exc).__name__}', flush=True)
        return child


def needs_respawn(session: dict) -> bool:
    """A live Mode B child cannot change its auth. Check at the next turn."""
    if session.get('_api_credits_respawn_required'):
        return True
    if session.get('billing') != 'credits':
        return False
    try:
        ok, reason = _gate(session, budget.load_settings())
        if not ok:
            _subscription(session, reason)
            session['_api_credits_respawn_required'] = True
            return True
    except Exception as exc:
        _subscription(session, 'billing_unavailable')
        session['_api_credits_respawn_required'] = True
        _log(f'[api-credits-session] next-turn gate failed: {type(exc).__name__}', flush=True)
        return True
    return False


def end_idle_child_if_stopped(session: dict) -> bool:
    """Scheduler/role append paths must not send into a stopped credits child.

    Only called for an idle session, under its manager lock. Reap this owned
    child before the caller takes its normal cold-revival path.
    """
    if not needs_respawn(session):
        return False
    proc = session.get('proc')
    if proc is not None and proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=10)
    session['process_alive'] = False
    return True


def note_turn(session: dict, message: str) -> None:
    session['_api_credits_turn_message'] = message


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


# Usage of the turn a process is still working on, keyed by API message id. A
# `result` is the only event that books spend, so a process killed mid-turn
# (context rollover, follow-up respawn, AskUserQuestion's proc.kill()) never
# books that turn. Measured 2026-12-01/02 on one Tobin session: 12 CLI
# processes, 12 turns ended on a tool_result with no `result`, $59.58 of
# $125.75 never reached the ledger while the API billed it.
_INFLIGHT = '_api_credits_inflight'


def _caller(session: dict) -> str:
    caller = session.get('trigger_id') if session.get('trigger_type') == 'schedule' else 'dispatch'
    return f"session:{session.get('project_id', '')}:{caller or 'dispatch'}"


def note_assistant(session: dict, proc_cost: dict, msg: dict) -> None:
    """Remember one assistant message's API usage until the turn's result books it.

    Called by both readers for every `assistant` event of a process billed to
    credits. Last write per message id wins (a streamed message repeats its id
    as its usage firms up). Never raises: accounting must not break a reader.
    """
    try:
        if not isinstance(proc_cost, dict) or not _bills_credits(session, proc_cost):
            return
        message = msg.get('message') if isinstance(msg, dict) else None
        if not isinstance(message, dict) or not message.get('id'):
            return
        model = str(message.get('model') or '')
        if not model or model.startswith('<') or not isinstance(message.get('usage'), dict):
            return  # the CLI's synthetic notices carry no real API call
        proc_cost.setdefault(_INFLIGHT, {})[str(message['id'])] = {
            'model': model, 'usage': transport._usage(message['usage'])}
    except Exception as exc:
        _log(f'[api-credits-session] in-flight note failed: {type(exc).__name__}', flush=True)


def settle_unfinished(session: dict, proc_cost: dict) -> float:
    """Book the turn a process ended without a `result` for; return USD booked.

    Called once when a reader finishes, in order with its result events. What
    is left in the in-flight map is spend the CLI never reported: each message
    is priced from its own API usage at the PRICE_TABLE rate (a table-priced
    entry matched the CLI's own total_cost_usd to the cent on 27 of 27 booked
    Fable turns). Unpriced models are logged and skipped, never guessed. Never
    raises. The map is emptied first, so a second call books nothing.
    """
    try:
        rows = proc_cost.pop(_INFLIGHT, None) if isinstance(proc_cost, dict) else None
        if not rows:
            return 0.0
        by_model: dict[str, dict] = {}
        for row in rows.values():
            model, usage = row['model'], row['usage']
            cost = budget.cost_usd(model, usage)
            if cost is None:
                _log(f'[api-credits-session] unfinished turn on unpriced model {model}; not booked', flush=True)
                continue
            agg = by_model.setdefault(model, {'cost': 0.0, 'usage': dict.fromkeys(usage, 0)})
            agg['cost'] += cost
            for k, v in usage.items():
                agg['usage'][k] += v
        from mc import api_credits_pending as pending
        booked = 0.0
        for model, agg in by_model.items():
            pending.record(caller=_caller(session), model=model, usage=agg['usage'],
                           cost=agg['cost'], estimated=False)
            booked += agg['cost']
        return booked
    except Exception as exc:
        _log(f'[api-credits-session] unfinished-turn accounting failed: {type(exc).__name__}', flush=True)
        return 0.0


def record_result(session: dict, msg: dict, proc_cost: dict) -> bool:
    """Accumulate normal telemetry, record the billed delta, request one replay.

    Called once per result by both readers. proc_cost is their per-process
    counter, including the CLI's saved resume baseline. Return true only for a
    halting billing error; the reader ends this child before replaying.
    """
    from mc import agent_runtime as runtime
    total = _number(msg.get('total_cost_usd'))
    previous = proc_cost.get('_api_credits_total')
    if previous is None:
        saved = _number(proc_cost.get('cli_saved_total'))
        carries = runtime._version_tuple(proc_cost.get('cli_version')) >= runtime.CLAUDE_RESUME_CARRIES_COST
        previous = saved if carries and saved is not None else 0.0
    delta = (total - previous if total >= previous else total) if total is not None else None
    runtime.accumulate_result_cost(session, msg, proc_cost)
    if not _bills_credits(session, proc_cost):
        return False
    try:
        if delta is not None:
            usage = transport._usage(msg.get('usage'))
            models = msg.get('modelUsage')
            reported = ','.join(sorted(models)) if isinstance(models, dict) else ''
            model = str(msg.get('model') or reported or session.get('observed_model')
                        or session.get('model') or session.get('agent_model') or '')
            from mc import api_credits_pending as pending
            pending.record(caller=_caller(session),
                          model=model, usage=usage, cost=delta, estimated=False)
            # The delta now belongs to the independent retry journal, even if
            # its ledger write failed. Never advance past an unretained delta.
            proc_cost['_api_credits_total'] = total
            # The result carries this turn's usage, so its in-flight copy is booked.
            proc_cost.pop(_INFLIGHT, None)
    except Exception as exc:
        _log(f'[api-credits-session] result accounting failed: {type(exc).__name__}', flush=True)
    try:
        if session.get('billing') != 'credits' or not msg.get('is_error'):
            return False
        # Only error envelopes count. An agent discussing billing in successful
        # output must never stop credits. Store canonical text, never raw errors.
        text = str(msg.get('result') or '') + ' ' + str(msg.get('errors') or '')
        error = msg.get('error')
        if isinstance(error, dict):
            text += ' ' + str(error.get('message') or '')
        status = msg.get('status_code') or (error.get('status') if isinstance(error, dict) else 0)
        if not isinstance(status, int):
            status = 0
        low = text.lower()
        if (re.search(r'\b(?:api error|http)\s*:?\s*401\b', low)
                or 'invalid api key' in low or 'authentication_error' in low):
            status = 401
        kind = transport._classify_http(status, text)
        if kind not in transport.HALTING_KINDS:
            return False
        reason = {transport.CREDIT_LOW: 'Credit balance too low',
                  transport.SPEND_LIMIT: 'API spend limit reached',
                  transport.AUTH: 'API key rejected (401)'}[kind]
        _subscription(session, reason)
        session['_api_credits_retry_pending'] = True
        try:
            budget.halt(reason, kind)
        except Exception as exc:
            # A ledger I/O failure must not strand the same failed turn on API
            # auth. Keep this session on OAuth even if the cycle stop failed.
            _log(f'[api-credits-session] stop persistence failed: {type(exc).__name__}', flush=True)
        return True
    except Exception as exc:
        _log(f'[api-credits-session] billing-error fallback failed: {type(exc).__name__}', flush=True)
        return False


def replay_after_exit(session: dict, proc: Any, routes: Any) -> bool:
    """Reuse the normal followup/respawn path after the failed child is reaped.

    Internal request metadata preserves spawner ownership; it is never accepted
    from JSON. A failed replay becomes an observable ordinary session error.
    """
    if session.get('proc') is not proc or not session.pop('_api_credits_retry_pending', False):
        return False
    if session.get('status') == 'stopped' or session.get('_interrupting'):
        return False
    message = session.get('_api_credits_turn_message')
    session['process_alive'] = False
    session['status'] = 'idle'
    try:
        if not message or routes._delegation_app is None:
            raise RuntimeError('missing replay context')
        app = routes._delegation_app
        with app.test_request_context(json={'session_id': session['session_id'], 'message': message,
                                           '_durable_delivery_ack': True},
                                      environ_overrides={'clayrune.api_credits_retry': True}):
            response = app.make_response(routes.agent_followup(session['project_id']))
            if response.status_code >= 400:
                raise RuntimeError(f'followup HTTP {response.status_code}')
        return True
    except Exception as exc:
        session['status'] = 'error'
        _log(f'[api-credits-session] subscription replay failed: {type(exc).__name__}', flush=True)
        session.setdefault('log_lines', []).append('[API credits: subscription replay failed]')
        return False
