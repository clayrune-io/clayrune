"""Apply the current dashboard viewer's size and device mode to a pane."""
from __future__ import annotations

import threading
import time

DESKTOP_VIEW = (1280, 800)
# Long enough for a person to check a filled-in post and press the final button. A switch to the
# mobile layout reloads the page, which would throw the post away.
HOLD_S = 30 * 60


def hold_desktop(session, seconds=HOLD_S):
    """Keep this pane's page at desktop size whatever size the viewer reports."""
    if time.monotonic() >= session.get('desktop_hold_until', 0):
        session['held_request'] = (session.get('view') or DESKTOP_VIEW, session.get('device_mode') == 'mobile')
    session['desktop_hold_until'] = time.monotonic() + seconds
    apply_view(session, DESKTOP_VIEW, False, reload=False, record=False)


def release_desktop(session):
    """End the hold and apply the last size the viewer asked for."""
    session.pop('desktop_hold_until', None)
    asked = session.pop('held_request', None)
    if asked:
        apply_view(session, *asked)


def apply_view(session, view, mobile=None, *, put=None, reload=True, record=True):
    # Serialise the whole transition, not only the real-window fit. A phone
    # resize must not interleave its metrics with a desktop takeover.
    from mc.blueprints import browser_routes as br

    with session.setdefault('viewer_mode_lock', threading.Lock()):
        if time.monotonic() < session.get('desktop_hold_until', 0):
            if record:
                session['held_request'] = (view, session.get('device_mode') == 'mobile' if mobile is None
                                           else bool(mobile))
            view, mobile = DESKTOP_VIEW, False
        session['view'] = view
        session['screencast_params'] = br._screencast_params_for(session.get('dpr', 1), view)
        is_mobile = bool(mobile) if mobile is not None else session.get('device_mode') == 'mobile'
        previous = session.get('device_mode')
        session['mobile'] = is_mobile
        if previous != ('mobile' if is_mobile else 'desktop'):
            # MC-1083: a pane that turned desktop left no trace of what turned
            # it. Name the transition and the report that asked for it.
            br._log(f"[browser] {session.get('session_id')} device mode {previous} -> "
                    f"{'mobile' if is_mobile else 'desktop'} (viewport {view}, "
                    f"reported mobile={mobile})", flush=True)
        if put is None:
            put = session['cmd_queue'].put
        for cmd in br._device_mode_commands(session, is_mobile, view):
            put(cmd)
        if is_mobile:
            # Below Chromium's window floor, use only matching mobile metrics.
            if previous == 'desktop':
                put(('Page.reload', {}))
            if session.get('status') == 'running' and not session.get('screencast_paused'):
                put(('Page.stopScreencast', {}))
                put(('Page.startScreencast', session['screencast_params']))
        else:
            # Queuing the clear is insufficient: fitting uses another CDP
            # connection and may measure before the reader drains that queue.
            if previous == 'mobile':
                br._fit_and_rearm(session, reset_device=True)
                if reload:
                    put(('Page.reload', {}))
            else:
                br._fit_and_rearm(session)
