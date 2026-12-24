"""A :has() rule whose subject matches every element restyles the whole page.

`.a:has(.b) > *` or `.a:has(.b) > :not(.c)` makes Chromium recalculate style
for every element after any DOM change. Two such rules cost about 26 ms per
change with six project windows open and made typing lag (2026-12-24). Name a
class, id, tag or attribute in the last compound instead.
"""
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "static"


def _subject(selector):
    """The last compound of a selector, splitting only outside parentheses."""
    depth, start = 0, 0
    selector = selector.strip()
    for i, ch in enumerate(selector):
        depth += (ch == "(") - (ch == ")")
        if depth == 0 and (ch.isspace() or ch in ">+~"):
            start = i + 1
    return selector[start:]


def _split_commas(selector):
    parts, depth, cur = [], 0, ""
    for ch in selector:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return parts + [cur]


def broad_has_selectors(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bad = []
    for prelude in re.findall(r"([^{};]+)\{", css):
        if prelude.strip().startswith("@"):
            continue
        for sel in _split_commas(prelude):
            if ":has(" not in sel:
                continue
            # Only a leading `*` or `:not(...)` names nothing; `:is(.a, .b)` does.
            if re.match(r"\*|:not\(|::", _subject(sel)):
                bad.append(" ".join(sel.split()))
    return bad


@pytest.mark.parametrize("css,count", [
    (".a:has(.b) > * { x: y }", 1),
    (".a:has(#b) > :not(.c) { x: y }", 1),
    ("body:has(.b) .c *::before { x: y }", 1),
    ("@media (min-width: 1px) { .a:has(.b) > * { x: y } }", 1),
    (".a:has(.b) > .c { x: y }", 0),
    (".a:has(> .b, > .c) { x: y }", 0),
    ("body:has(.b) :is(.c, .d:has(> .e)) { x: y }", 0),
    (".a > * { x: y }", 0),
])
def test_detector(css, count):
    assert len(broad_has_selectors(css)) == count


def test_no_has_rule_matches_every_element():
    bad = [f"{f.relative_to(STATIC)}: {s}"
           for f in sorted(STATIC.rglob("*.css"))
           for s in broad_has_selectors(f.read_text(encoding="utf-8"))]
    assert not bad, "give the last part of these selectors a class:\n" + "\n".join(bad)
