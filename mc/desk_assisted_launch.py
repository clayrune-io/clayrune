"""Open the account's own browser pane for an assisted post (one unit, one file).

A person pressed "Fill in on <platform>" and passed the passcode: that is the only caller
(`mc/blueprints/desk_assisted_post_routes.py`). The pane is the ordinary one, on the account's
NAMED profile through the ordinary launch code: a session already open on that profile is
adopted, so there is never a second Chromium on it, and never a throwaway.

While the fill-in runs the page is held at desktop size: the route's controls are Instagram's and
Studio's desktop ones, and a phone watching the pane would otherwise switch the page to the
mobile layout (`browser_viewer_mode.hold_desktop`).
"""
from __future__ import annotations

import time

from mc import browser_viewer_mode as viewer
from mc.blueprints import browser_routes as br
from mc.core import _log
from mc.desk_assisted_post import AssistedError

FIRST_LOAD_S = 20
_POLL_S = 0.25


def _wait_first_load(session: dict) -> None:
    """Let a new pane finish its own first load: the route reloads the page, and a reload queued
    on top of the first load would wipe the first click."""
    end = time.time() + FIRST_LOAD_S
    ok = False
    while time.time() < end:
        if session.get('status') != 'running':
            raise AssistedError(f"The browser pane closed while opening: {session.get('error') or 'unknown error'}",
                                'pane_unavailable')
        ok, value = br._cdp_evaluate(
            session, "document.readyState === 'complete' && location.protocol.startsWith('http')", timeout=5)
        if ok and value:
            return
        time.sleep(_POLL_S)
    # Not a stop: the route's own first step loads the page again.
    _log(f"[desk_assisted_launch] first load not seen in {FIRST_LOAD_S}s: evaluate={ok} "
         f"frames={session.get('frame_seq')} hold={session.get('first_paint_hold_result')}", flush=True)


def open_pane(post: dict, project_id: str) -> dict:
    """The live pane session on `post['profile']`, opening it at the platform's address if needed."""
    profile = str(post['profile']).strip().lower()
    session = br._session_using_profile(profile)
    if session is None:
        session, err = br._launch_browser(project_id, post.get('home') or post['route'].HOME, profile=profile,
                                          view=viewer.DESKTOP_VIEW)
        if err or session is None:
            raise AssistedError(f"The browser pane could not be opened: {err or 'the browser did not start'}",
                                'pane_unavailable', 502)
        _wait_first_load(session)
    viewer.hold_desktop(session)
    return session


def pane_view(session: dict) -> dict:
    """What the dashboard needs to show this pane."""
    return {'session_id': session['session_id'], 'project_id': session.get('project_id'),
            'profile': session.get('profile')}


def release(session: dict) -> None:
    """Give the page back to the viewer's own size, for a person about to sign in on a phone."""
    viewer.release_desktop(session)
