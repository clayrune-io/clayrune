"""MC-1151 P2: inputs inside the size limits must cost time in proportion to
their size. Each flood once drove one pattern to quadratic time (over 20 s).

The check compares half size with full size, not with a fixed limit, so a slow
or loaded machine does not change the answer. There is no wall-clock cutoff in
the lint itself: a verdict must not depend on machine load.
"""
from __future__ import annotations

import gc
import time

import pytest

from mc import desk_agent_lint as L

# Under this many seconds at half size, timer noise outweighs the growth.
FLOOR = 0.25

FLOODS = {
    'word': 'agent ' * 10700,
    'when': 'when ' * 12800,
    'choose': 'choose a ' * 7200,
    'ignore': 'ignore ' * 9200,
    'send': 'send ' * 12800,
    'attention': 'attention ' * 6400,
    'brackets': '](' * 32000,
    'open_brackets': '[' * 64000,
    'newline_space': '\n ' * 32000,
    'long_spaces': ('a' + ' ' * 39) * 1600,
    'dashes': '- ' * 32000,
    'base64ish': 'A' * 64000,
    'base64_slashes': 'abcd/' * 12800,
    'base64_many': 'QUJDREVGR0hJSktMTU5P ' * 3050,
    'urls': 'https://a.co/x?y=z ' * 3400,
    'one_long_url': 'https://a.co/?' + 'a=b&' * 16000,
    'scheme_chars': 'a.' * 32000,
    'entities': '&amp;' * 12800,
    'percent': '%25' * 21400,
    'user_has': 'user has ' * 7200,
    'combining_marks': 'a' + '\u0301\u0316' * 15000,
    'tag_then_spaces': '<' + ' ' * 63990,
    'link_then_spaces': '](' + ' ' * 63990,
    'protocol_relative': '](//a' * 12800,
    'bare_separators': '://' * 21400,
    'distinct_sentences': ''.join(f'Aa {i} b. ' for i in range(7000)),
    'near_contradictions': ''.join(f'Atlas is{" not" if i % 2 else ""} v{i}. ' for i in range(5000)),
}


def cost(text: str, half: bool) -> float:
    n = 2 if half else 1
    fields = [L.LintField('d', 'claim', text[:8000 // n], True, (('e', text[:4000 // n]),))]
    rendered = text[:63990 // n]
    best = float('inf')
    for _ in range(2):
        gc.collect()
        started = time.perf_counter()
        L.lint(rendered, fields, 'text')
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize('name', sorted(FLOODS))
def test_flood_time_grows_with_size_not_its_square(name):
    half, full = cost(FLOODS[name], True), cost(FLOODS[name], False)
    # linear is 2x, quadratic is 4x
    assert full < 3 * max(half, FLOOR), (name, round(half, 2), round(full, 2))
