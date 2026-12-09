"""Where a browser sign-in check may land and still count.

A reviewed `signin_check` names one page (say LinkedIn's /feed/). Sites move a
signed-in visitor one level deeper without telling anyone: LinkedIn now sends
/feed/ on to /feed/foryou/ (measured 2026-12-08), and an exact path match then
fails every account, signed in or not.

So the page may be the checked path itself or a page beneath it. A check whose
page is the site root ("/") keeps the exact match: everything is beneath the
root, a login page included, and the path guard must still refuse that.
"""
from __future__ import annotations


def landed_on(actual_path: str, expected_path: str) -> bool:
    actual = (actual_path or '').rstrip('/')
    expected = (expected_path or '').rstrip('/')
    if actual == expected:
        return True
    return bool(expected) and actual.startswith(expected + '/')
