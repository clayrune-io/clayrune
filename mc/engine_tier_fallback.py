"""Consent and candidate selection for same-provider dispatch fallback."""

from collections.abc import Callable, Mapping

from mc import allowance_state, allowance_unverified, claude_allowance_scope, engine_fallback
from mc.agent_runtime import get_runtime

CONFIG_KEY = 'tier_fallback_mode'
MODES = ('ask', 'auto', 'off')
SETTINGS_DEEP_LINK = 'providers.tier_fallback_mode'


def get_mode(config: Mapping) -> str:
    mode = config.get(CONFIG_KEY)
    return mode if isinstance(mode, str) and mode in MODES else 'ask'


def _ladder(provider: str) -> tuple[tuple[str, str], ...]:
    if provider == 'claude':
        runtime = get_runtime(provider)
        fable = next((model for model, _ in runtime.model_choices()
                      if claude_allowance_scope.model_key(provider, model) == 'claude/fable'), '')
        return (('claude/fable', fable), ('claude/opus', runtime.latest_for('best')),
                ('claude/sonnet', runtime.latest_for('balanced')))
    if provider == 'codex':
        runtime = get_runtime(provider)
        return tuple((tier, runtime.latest_for(tier)) for tier in ('best', 'balanced', 'fast'))
    return ()


def next_lower(provider: str, model: str, *, quota_blocked: Callable[[str, str], str] | None = None) -> str:
    """First known lower tier without a family, provider, or exact-model block."""
    ladder = _ladder(provider)
    if not model or not ladder:
        return ''
    if provider == 'claude':
        family = claude_allowance_scope.model_key(provider, model)
    else:
        family = get_runtime(provider).tier_family(model)
    for index, (key, head) in enumerate(ladder):
        if key == family or head == model:
            return next((candidate for _, candidate in ladder[index + 1:]
                         if candidate and candidate != model
                         and not allowance_state.is_exhausted(provider, candidate)
                         and not (quota_blocked and quota_blocked(provider, candidate))), '')
    return ''


def _automatic_hint(lower: str) -> str:
    return (f'To continue on {lower}, set Model tier fallback to Automatic '
            'in Settings › Providers › Advanced.')


def blocked_payload(refusal: str, *, provider: str, model: str, mode: str,
                    quota_blocked: Callable[[str, str], str]) -> dict[str, object]:
    """Build the final refusal after the caller's other fallback options."""
    payload = {**engine_fallback.blocked_payload(refusal), 'blocked_provider': provider}
    if mode == 'ask' and (lower := next_lower(provider, model, quota_blocked=quota_blocked)):
        payload['error'] = f"{payload['error']}\n{_automatic_hint(lower)}"
    return payload


def _tier_refusal(refusal: str, lower: str) -> dict[str, object]:
    return {**engine_fallback.blocked_payload(refusal),
            'error': f'{refusal.rstrip().rstrip(".")}.\n{_automatic_hint(lower)}',
            'settings_deep_link': SETTINGS_DEEP_LINK}


def resolve(provider: str, model: str, refusal: str, *, mode: str, attended: bool,
            quota_blocked: Callable[[str, str], str],
            confirmed_model: str = '') -> dict[str, str] | None:
    if mode == 'off' or (mode == 'ask' and not attended):
        return None
    lower = next_lower(provider, model, quota_blocked=quota_blocked)
    if not lower:
        return None
    key = allowance_state.blocking_key(provider, model)
    entry = allowance_state.get(key)
    reset = allowance_state.resets_clause(entry) if entry else 'reset time unknown'
    family = key.partition('/')[2]
    label = family.capitalize() if family else model
    if (mode == 'ask' or confirmed_model) and confirmed_model != lower:
        payload = _tier_refusal(refusal, lower)
        payload['tier_fallback'] = {'provider': provider, 'model': lower,
                                    'prompt': f'{label} limit reached ({reset}). Continue on {lower}?'}
        raise engine_fallback.EngineFallbackBlocked(payload)
    return {**engine_fallback.swap_record(from_provider=model, to_provider=lower,
                                         reason=f'{label} limit', reset_display=reset),
            'kind': 'tier', 'provider': provider}


def swap_chat_line(record: Mapping[str, str]) -> str:
    return (f"[Tier fallback: {record['from']} → {record['to']} "
            f"({record['reason']}, {record['vendor_reset']})]")


def preflight(provider: str, model: str, config: Mapping, *,
              quota_blocked: Callable[[str, str], str]) -> dict[str, str] | None:
    """Apply tier policy before an unattended caller freezes its launch model."""
    mode = get_mode(config)
    if mode == 'off' or provider not in ('claude', 'codex') or not model:
        return None
    key = allowance_state.blocking_key(provider, model)
    entry = allowance_state.get(key)
    # Leave trial admission to the existing allowance gate.
    refusal = (allowance_state.refusal_message(key)
               if entry and not allowance_unverified.is_unverified(entry) else '')
    refusal = refusal or quota_blocked(provider, model)
    if not refusal:
        return None
    # Dedicated Hivemind launches preserve their resolved provider. Their
    # preflight is the final refusal point when Ask has a lower tier to offer.
    if mode == 'ask' and (lower := next_lower(provider, model, quota_blocked=quota_blocked)):
        raise engine_fallback.EngineFallbackBlocked(_tier_refusal(refusal, lower))
    return resolve(provider, model, refusal, mode=mode, attended=False,
                   quota_blocked=quota_blocked)
