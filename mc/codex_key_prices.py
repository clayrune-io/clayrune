"""OpenAI API prices for Codex runs billed to an API key.

Data only, plus the arithmetic on it. docs/CODEX_KEY_BILLING_SPEC.md section 12.
Source: https://developers.openai.com/api/docs/pricing, read 2026-12-25.
US dollars per million tokens, standard tier.

A model that is not listed is unpriced and its run is refused; a price is never
guessed, never borrowed from a neighbour. `overrides` (the settings' `prices`)
replaces a whole row, same four fields, and needs the passcode to change.

One request is priced at a time, because OpenAI prices the WHOLE request higher
once its input passes `LONG_CONTEXT_TOKENS`: input, cached and written tokens
double, output is 1.5 times.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional

SOURCE_URL = 'https://developers.openai.com/api/docs/pricing'
READ_ON = '2026-12-25'

LONG_CONTEXT_TOKENS = 272_000
LONG_INPUT_FACTOR = 2.0
LONG_OUTPUT_FACTOR = 1.5

# The context window pinned on every key run: the largest request that is still
# charged at the ordinary rate.
KEY_CONTEXT_WINDOW = 272_000
# Output allowed for in a reservation and in "price of one more request".
RESERVE_OUTPUT_TOKENS = 16_000
# Codex has no per-request output limit, so the worst case is the model's own.
MAX_OUTPUT_TOKENS = 128_000

RATE_FIELDS = ('input', 'cached', 'write', 'output')


def _row(inp: float, cached: float, write: float, out: float) -> Dict[str, float]:
    return {'input': inp, 'cached': cached, 'write': write, 'output': out}


PRICES: Dict[str, Dict[str, float]] = {
    'gpt-6.3-astra': _row(8.00, 0.40, 10.00, 40.00),
    'gpt-6.2-astra': _row(8.00, 0.40, 10.00, 40.00),
    'gpt-6-astra': _row(10.00, 1.00, 12.50, 50.00),
    'gpt-6.2-sol': _row(2.00, 0.10, 2.50, 10.00),
    'gpt-6.1-sol': _row(2.00, 0.10, 2.50, 10.00),
    'gpt-6-sol': _row(2.00, 0.20, 2.50, 10.00),
    'gpt-6.1-terra': _row(1.00, 0.05, 1.25, 5.00),
    'gpt-6-luna': _row(0.10, 0.01, 0.125, 0.50),
    'gpt-5.6-sol': _row(5.00, 0.50, 6.25, 30.00),
    'gpt-5.6-terra': _row(2.00, 0.20, 2.50, 12.00),
    'gpt-5.6-luna': _row(0.20, 0.02, 0.25, 1.20),
}


def clean_row(value: Any) -> Optional[Dict[str, float]]:
    """A full, positive price row, or None. Zero is refused: a free model would
    never reach any cap."""
    if not isinstance(value, Mapping) or set(value) != set(RATE_FIELDS):
        return None
    out: Dict[str, float] = {}
    for field in RATE_FIELDS:
        n = value[field]
        if isinstance(n, bool) or not isinstance(n, (int, float)):
            return None
        f = float(n)
        if not math.isfinite(f) or not 0 < f <= 10_000:
            return None
        out[field] = f
    return out


def rates(model: str, overrides: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, float]]:
    """The base price row for exactly this model id, or None = unpriced."""
    if not isinstance(model, str) or not model:
        return None
    if overrides and model in overrides:
        return clean_row(overrides[model])
    row = PRICES.get(model)
    return dict(row) if row else None


def request_usd(row: Mapping[str, float], *, input_tokens: int, cached_tokens: int,
                output_tokens: int, long_context: Optional[bool] = None) -> float:
    """Price of ONE request. `input_tokens` includes the cached part, as Codex
    reports it. Everything that was not read from the cache is charged at the
    cache-write rate: OpenAI bills written tokens at that rate and Codex reports
    `cache_write_input_tokens: 0` whether or not any were written."""
    is_long = input_tokens > LONG_CONTEXT_TOKENS if long_context is None else long_context
    in_factor = LONG_INPUT_FACTOR if is_long else 1.0
    out_factor = LONG_OUTPUT_FACTOR if is_long else 1.0
    uncached = input_tokens - cached_tokens
    return (uncached * row['write'] * in_factor
            + cached_tokens * row['cached'] * in_factor
            + output_tokens * row['output'] * out_factor) / 1_000_000


def next_request_usd(row: Mapping[str, float], last_input_tokens: int) -> float:
    """What one more request could cost: the last one's input, nothing cached."""
    return request_usd(row, input_tokens=last_input_tokens, cached_tokens=0,
                       output_tokens=RESERVE_OUTPUT_TOKENS)


def reserve_usd(row: Mapping[str, float]) -> float:
    """Dollars set aside before a run starts: one full-window request."""
    return next_request_usd(row, KEY_CONTEXT_WINDOW)


def overshoot_usd(row: Mapping[str, float]) -> float:
    """The most ONE running key run can spend past the cap.

    The meter only sees a request when it finishes. So at worst a full-window
    request writes the model's maximum output, and the request that follows it
    has already sent its input when the process is stopped."""
    return (request_usd(row, input_tokens=KEY_CONTEXT_WINDOW, cached_tokens=0,
                        output_tokens=MAX_OUTPUT_TOKENS)
            + request_usd(row, input_tokens=KEY_CONTEXT_WINDOW, cached_tokens=0,
                          output_tokens=0))


def price_list(overrides: Optional[Mapping[str, Any]] = None) -> Dict[str, Dict[str, float]]:
    """Every priced model with its rates, reserve and worst-case overshoot."""
    out: Dict[str, Dict[str, float]] = {}
    for model in sorted(set(PRICES) | set(overrides or {})):
        row = rates(model, overrides)
        if row:
            out[model] = {**row, 'reserve_usd': round(reserve_usd(row), 6),
                          'overshoot_per_run_usd': round(overshoot_usd(row), 6)}
    return out
