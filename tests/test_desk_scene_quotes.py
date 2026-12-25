"""Storyboard scenes are priced a few at a time, in order (mc/desk_scene_quotes.py)."""
from __future__ import annotations

import threading
import time

import pytest

from mc.desk_scene_quotes import MAX_AT_ONCE, price_all


def test_results_keep_order_and_overlap_is_capped():
    lock, live, peak = threading.Lock(), [0], [0]

    def price(n):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.02 if n % 2 else 0.05)
        with lock:
            live[0] -= 1
        return n * 10

    assert price_all(range(11), price) == [n * 10 for n in range(11)]
    assert 1 < peak[0] <= MAX_AT_ONCE


def test_the_first_failing_scene_in_order_is_the_one_raised():
    def price(n):
        if n == 1:
            time.sleep(0.05)
            raise RuntimeError('scene 1')
        if n == 2:
            raise RuntimeError('scene 2')     # fails sooner, but comes later in the storyboard
        return n

    with pytest.raises(RuntimeError, match='scene 1'):
        price_all(range(4), price)


def test_a_refusal_the_caller_collects_does_not_stop_the_others():
    def price(n):
        if n == 1:
            raise ValueError('no')
        return n

    out = price_all(range(3), price, passes=(ValueError,))
    assert out[0] == 0 and isinstance(out[1], ValueError) and out[2] == 2


def test_nothing_to_price():
    assert price_all([], lambda n: n) == []


def test_a_failing_first_scene_makes_no_more_calls():
    asked = []

    def price(n):
        asked.append(n)
        raise RuntimeError('no price')

    with pytest.raises(RuntimeError):
        price_all(range(11), price)
    assert asked == [0]
