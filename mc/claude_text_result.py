"""Read the reply of a `claude -p --output-format json` text call.

The plain text format prints the answer and nothing else, so Clayrune's own
background calls (memory notes, topics, briefs) were recorded with unknown
tokens. The JSON format carries the same answer in `result` plus the usage.

Output that is not a result object is returned as the plain answer, so an
unexpected CLI version loses the token count and not the answer.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class TextResult:
    text: str
    usage: Optional[Dict[str, Any]] = None
    cost_usd: Optional[float] = None
    error: str = ''      # the CLI's own words; '' when the call succeeded


def _result_object(stdout: str) -> Optional[Dict[str, Any]]:
    lines = stdout.splitlines()
    for candidate in (stdout, lines[-1] if lines else ''):
        if not candidate.startswith('{'):
            continue
        try:
            found = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(found, dict) and found.get('type') == 'result':
            return found
    return None


def parse(stdout: Optional[str]) -> TextResult:
    raw = (stdout or '').strip()
    found = _result_object(raw)
    if found is None:
        return TextResult(text=raw)
    usage = found.get('usage')
    cost = found.get('total_cost_usd')
    text = found.get('result')
    error = ''
    if found.get('is_error') or not isinstance(text, str):
        errors = found.get('errors')
        said = text if isinstance(text, str) and text else ''
        if not said and isinstance(errors, list):
            said = ' '.join(str(e) for e in errors if e)
        error = said or str(found.get('subtype') or 'error')
    return TextResult(text=text.strip() if isinstance(text, str) else '',
                      usage=usage if isinstance(usage, dict) else None,
                      cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
                      error=error)
