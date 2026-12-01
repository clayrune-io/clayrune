"""Map Claude Code rate-limit windows to the models they cover."""

import re

# Labels from Claude Code's rateLimitType display table. The Fable wire
# name describes the billing pool, while the CLI itself labels it "Fable limit".
_FAMILIES = {
    'seven_day_overage_included': 'fable',
    'seven_day_opus': 'opus',
    'seven_day_sonnet': 'sonnet',
}
_MODEL = re.compile(r'(?:claude-)?(fable|opus|sonnet)(?:$|[-\[])')


def record_key(provider: str, limit_kind: str) -> str:
    family = _FAMILIES.get(limit_kind) if provider == 'claude' else None
    return f'claude/{family}' if family else provider


def model_key(provider: str, model: str) -> str:
    if provider != 'claude' or not model:
        return provider
    if model.startswith('tier:'):
        from mc import engine_selection
        model = engine_selection.resolve_model(provider, {}, override=model)[0]
    match = _MODEL.match(model.lower())
    return f'claude/{match[1]}' if match else provider
