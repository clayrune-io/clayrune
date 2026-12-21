"""Send a page load again when a Chromium that has just started refuses it.

On a busy computer a new Chromium answers the first `Page.navigate` with
`net::ERR_ABORTED` 0.2 to 1.3 s later. The site never sees the request and the page
does not come by itself. Measured 2026-12-21, twelve panes started at once: 5 of 72
stayed at about:blank. It is the age of the browser (1.5 s older: 0 of 16), and waiting
for the new tab's own load event does not help, so nothing here waits beforehand: the
answer is the signal, and a second load worked every time.

The same answer also means two things that must NOT be repeated: a download
(`isDownload`), and a load that another one replaced. Repeating the second would pull
the pane back from the address somebody has just typed.

`load` is for callers that wait for the answer and own their tab. The pane's reader
thread may not block, so it uses `watch` / `sent` / `answered` / `due` instead.
"""
from __future__ import annotations

from time import sleep

REPEATS = 3
PAUSE_S = 0.25
_KEY = 'first_load'
# A reload names no address of its own, so it does not replace the launch's.
_OTHER_ADDRESS = ('Page.navigate', 'Page.navigateToHistoryEntry')


def refused(result) -> bool:
    result = result or {}
    return result.get('errorText') == 'net::ERR_ABORTED' and not result.get('isDownload')


def load(navigate):
    """`navigate()` sends the load and returns Chromium's answer; so does this."""
    result = navigate()
    for _ in range(REPEATS):
        if not refused(result):
            break
        sleep(PAUSE_S)
        result = navigate()
    return result


def _document(session, sid):
    """The tab's document, or None while it still shows the blank page it began with."""
    for tab in (session.get('tabs') or {}).values():
        if tab.get('session_id') == sid:
            blank = (tab.get('url') or '').startswith('about:blank')
            return None if blank else tab.get('loader_id')
    return None


def watch(session, msg_id, queued, sid, repeats=0):
    """The pane has just sent `queued` as `msg_id`; remember it until it is answered."""
    session[_KEY] = {'id': msg_id, 'queued': queued, 'sid': sid, 'repeats': repeats,
                     'document': _document(session, sid), 'at': None}


def sent(session, method, sid):
    """Every command the pane's reader sends: a load of another address ends the watch."""
    first = session.get(_KEY)
    if first and method in _OTHER_ADDRESS and sid == first['sid']:
        del session[_KEY]


def answered(session, msg, now) -> bool:
    """True if `msg` answers the watched load."""
    first = session.get(_KEY)
    if not first or msg.get('id') is None or msg['id'] != first['id']:
        return False
    if refused(msg.get('result')) and first['repeats'] < REPEATS:
        first.update(id=None, at=now + PAUSE_S)
    else:
        del session[_KEY]
    return True


def due(session, now):
    """The refused load whose pause is over, once; None if the tab got a page meanwhile."""
    first = session.get(_KEY)
    if not first or first['at'] is None or now < first['at']:
        return None
    del session[_KEY]
    return first if _document(session, first['sid']) == first['document'] else None
