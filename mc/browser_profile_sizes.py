"""Saved-profile disk sizes, measured off the request path.

`GET /api/browser/profiles` walked every saved profile before answering: 56-68s
on a box with 31 of them (2026-12-07), and the browser pane's profile menu waits
on that list. Sizes are display-only, so the list returns what is already known
and one background thread measures the missing or old ones.
"""
import threading
import time

TTL_SECONDS = 600

_lock = threading.Lock()
_sizes = {}          # path -> (measured_at, bytes)
_measuring = False


def cached_sizes(paths, measure):
    """{path: bytes, or None if not measured yet}. Never blocks on `measure`."""
    global _measuring
    now = time.monotonic()
    with _lock:
        known = {p: _sizes[p][1] if p in _sizes else None for p in paths}
        due = [p for p in paths
               if p not in _sizes or now - _sizes[p][0] > TTL_SECONDS]
        if due and not _measuring:
            _measuring = True
            threading.Thread(target=_measure_all, args=(due, measure),
                             name='browser-profile-sizes', daemon=True).start()
    return known


def forget(path):
    """Drop a deleted profile, so a new one under its name starts unmeasured."""
    with _lock:
        _sizes.pop(path, None)


def _measure_all(paths, measure):
    global _measuring
    try:
        for path in paths:
            try:
                size = measure(path)
            except Exception as e:
                print(f'[browser] could not size profile {path}: {e}', flush=True)
                continue
            with _lock:
                _sizes[path] = (time.monotonic(), size)
    finally:
        with _lock:
            _measuring = False
