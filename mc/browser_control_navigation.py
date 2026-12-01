"""Observe top-level navigation during a guarded action on its existing CDP connection."""
from __future__ import annotations

from contextlib import contextmanager
from time import monotonic, sleep

from mc import browser_page_controls as pc


class NavigationWatch:
    def __init__(self, access: pc.PageAccess, frame_id: str):
        self.access = access
        self.frame_id = frame_id
        self.pending = None
        self.refused: str | None = None

    def event(self, method, params, send):
        if method == 'Page.frameNavigated':
            frame = params['frame']
            if frame['id'] != self.frame_id:
                return
            self.pending = None
            url = frame['url']
        elif params.get('frameId') != self.frame_id:
            return
        elif method == 'Page.frameStartedNavigating':
            self.pending = params.get('loaderId')
            url = params['url']
        elif method == 'Page.navigatedWithinDocument':
            self.pending = None
            url = params['url']
        elif method == 'Page.frameStoppedLoading':
            self.pending = None
            return
        else:
            return
        if self.refused is None and not self.access.allows(url):
            self.refused = url
            send('Page.stopLoading')

    def check(self):
        if self.refused is not None:
            self.access.check(self.refused, 'redirect_off_list')


@contextmanager
def watch(conn: pc.PageConnection, access: pc.PageAccess, page: dict):
    if not access.unattended:
        yield None
        return
    watcher = NavigationWatch(access, page['id'])
    with conn.events(watcher.event):
        pc.assert_same_document(page, access.frame(conn))
        yield watcher


def finish(conn: pc.PageConnection, access: pc.PageAccess,
           watcher: NavigationWatch | None) -> dict:
    if watcher is None:
        return access.frame(conn)
    deadline = monotonic() + 2
    while True:
        watcher.check()
        try:
            page = access.frame(conn, 'redirect_off_list')
        except pc.PageError as exc:
            if exc.status == 403 and watcher.refused is None:
                conn.call('Page.stopLoading')
            watcher.check()
            raise
        watcher.check()
        if watcher.pending is None or watcher.pending == page['loaderId']:
            return page
        if monotonic() >= deadline:
            conn.call('Page.stopLoading')
            watcher.check()
            raise pc.PageError('cdp_timeout', 'the browser navigation did not settle', 504)
        sleep(0.025)
