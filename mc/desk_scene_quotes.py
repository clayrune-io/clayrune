"""Price a storyboard's scenes a few at a time instead of one after another.

One Higgsfield quote takes about two seconds, so 11 scenes in a row held the
request open for 22 s or more and a phone lost the connection before the answer
came back (2026-12-24). Quotes are free and independent of each other. The
results keep storyboard order, and the first failing scene in that order decides
the outcome, exactly as pricing them in a row did. The first scene goes alone:
when the vendor is answering with something that is not a price, one call finds
that out and no more are made.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Iterable

MAX_AT_ONCE = 4


def price_all(items: Iterable[Any], price: Callable[[Any], Any], *,
              passes: tuple[type[BaseException], ...] = ()) -> list[Any]:
    """`price(item)` for every item, in order. An exception listed in `passes`
    is returned in that item's place (the caller lists it with the others); any
    other exception is raised, and quotes not yet started are dropped."""
    work = list(items)

    def one(item: Any) -> Any:
        try:
            return price(item)
        except passes as e:
            return e

    first = [one(i) for i in work[:1]]
    rest = work[1:]
    if len(rest) < 2:
        return first + [one(i) for i in rest]
    pool = ThreadPoolExecutor(max_workers=min(MAX_AT_ONCE, len(rest)), thread_name_prefix='desk-quote')
    try:
        return first + [f.result() for f in [pool.submit(one, i) for i in rest]]
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
