"""The saved-profile list must never wait on measuring profile directories."""
import threading
import time

import pytest

from mc import browser_profile_sizes as sizes


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(sizes, '_sizes', {})
    monkeypatch.setattr(sizes, '_measuring', False)


def _settle():
    deadline = time.monotonic() + 5
    while sizes._measuring and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not sizes._measuring


def test_returns_without_waiting_and_fills_in_later():
    release = threading.Event()
    calls = []

    def slow(path):
        calls.append(path)
        release.wait(5)
        return 2048

    assert sizes.cached_sizes(['a'], slow) == {'a': None}
    # A second request while measuring answers at once and starts nothing new.
    assert sizes.cached_sizes(['a'], slow) == {'a': None}
    release.set()
    _settle()
    assert calls == ['a']
    assert sizes.cached_sizes(['a'], slow) == {'a': 2048}
    assert calls == ['a']


def test_old_size_is_served_while_it_is_remeasured(monkeypatch):
    sizes.cached_sizes(['a'], lambda _p: 1)
    _settle()
    monkeypatch.setattr(sizes, 'TTL_SECONDS', -1)
    assert sizes.cached_sizes(['a'], lambda _p: 2) == {'a': 1}
    _settle()
    assert sizes._sizes['a'][1] == 2


def test_a_failed_measure_does_not_stop_the_rest():
    def measure(path):
        if path == 'bad':
            raise OSError('gone')
        return 7

    sizes.cached_sizes(['bad', 'good'], measure)
    _settle()
    assert sizes.cached_sizes(['bad', 'good'], measure)['good'] == 7
    _settle()


def test_forget_drops_a_deleted_profile():
    sizes.cached_sizes(['a'], lambda _p: 9)
    _settle()
    sizes.forget('a')
    assert sizes.cached_sizes(['a'], lambda _p: 9) == {'a': None}
    _settle()
