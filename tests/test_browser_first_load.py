"""A Chromium that has just started may refuse the first load (mc/browser_first_load.py).

No browser here: the pane tests run the real reader (`_run_cdp`) against a scripted one.
"""
import base64
import json
import queue
from types import SimpleNamespace

import pytest

from mc import browser_agent_tabs, browser_hidden_read, desk_capture
from mc.blueprints import browser_routes as br

URL = 'https://site.example/'
OTHER = 'https://typed.example/'
REFUSED = {'errorText': 'net::ERR_ABORTED', 'frameId': 'f'}
DOWNLOAD = {**REFUSED, 'isDownload': True}
DEAD = {'errorText': 'net::ERR_CONNECTION_REFUSED', 'frameId': 'f'}
FINE = {'frameId': 'f', 'loaderId': 'l'}

ANSWERS = [
    pytest.param([FINE], 1, id='fine'),
    pytest.param([REFUSED, FINE], 2, id='refused-once'),
    pytest.param([REFUSED] * 9, 4, id='refused-for-good'),
    pytest.param([DOWNLOAD] * 9, 1, id='download'),
    pytest.param([DEAD] * 9, 1, id='another-error'),
]


# ── the pane ─────────────────────────────────────────────────────────────────

class Chromium:
    """Answers each navigation from `answers`; `hook(self, n)` runs before answer n."""

    def __init__(self, session, clock, answers, hook=None):
        self.session, self.clock, self.answers, self.hook = session, clock, list(answers), hook
        self.loads, self.out, self.idle = [], [], 0
        self.out.append({'method': 'Page.screencastFrame', 'params': {
            'sessionId': 1, 'data': 'x', 'metadata': {}}})

    def send(self, text):
        msg = json.loads(text)
        if msg['method'] == 'Page.navigate':
            self.loads.append((round(self.clock[0], 2), msg['params']['url']))
            n = len(self.loads)
            self.out.append(lambda: self.answer(msg['id'], n))

    def answer(self, msg_id, n):
        if self.hook:
            self.hook(self, n)
        return {'id': msg_id, 'result': self.answers[n - 1]}

    def recv(self):
        self.clock[0] += .05
        if self.out:
            item = self.out.pop(0)
            return json.dumps(item() if callable(item) else item)
        self.idle += 1
        if self.idle > 60:                      # three quiet seconds: nothing more will come
            self.session['status'] = 'stopped'
        return ''

    def settimeout(self, _timeout):
        pass

    def close(self):
        pass


def pane(monkeypatch, answers, hook=None, url=URL, queued=()):
    session = {'status': 'running', 'port': None, 'url': url, 'cmd_queue': queue.Queue()}
    for command in queued:
        session['cmd_queue'].put(command)
    clock = [100.0]
    sock = Chromium(session, clock, answers, hook)
    monkeypatch.setattr(br, '_time', SimpleNamespace(
        monotonic=lambda: clock[0], time=lambda: clock[0],
        sleep=lambda s: pytest.fail('the reader thread must not block')))
    monkeypatch.setattr(br, '_cdp_targets', lambda *a, **k: [
        {'id': 'root', 'type': 'page', 'webSocketDebuggerUrl': 'fake'}])
    monkeypatch.setattr(br, '_cdp_page_conn', lambda *a, **k: sock)
    monkeypatch.setattr(br, '_pin_root_window', lambda *a: None)
    monkeypatch.setattr(br, '_start_ua_guard', lambda *a: None)
    br._run_cdp(session)
    assert session['status'] == 'stopped', session.get('error')
    return sock


@pytest.mark.parametrize('answers, loads', ANSWERS)
def test_pane(monkeypatch, answers, loads):
    sock = pane(monkeypatch, answers)
    assert [u for _, u in sock.loads] == [URL] * loads
    times = [t for t, _ in sock.loads]
    assert all(b - a >= .25 for a, b in zip(times, times[1:]))


def test_pane_address_typed_before_the_answer_is_not_pulled_back(monkeypatch):
    """Chromium gives the replaced load the same ERR_ABORTED."""
    original = Chromium.answer

    def answer(self, msg_id, n):
        if n > 1:
            return original(self, msg_id, n)
        # The typed load goes out first, and only then does the old one answer.
        self.session['cmd_queue'].put(('Page.navigate', {'url': OTHER}))
        self.out.append({'id': msg_id, 'result': REFUSED})
        return {'method': 'Page.domContentEventFired', 'params': {}}

    monkeypatch.setattr(Chromium, 'answer', answer)
    sock = pane(monkeypatch, [None, FINE])
    assert [u for _, u in sock.loads] == [URL, OTHER]


def test_pane_address_typed_during_the_pause_is_not_pulled_back(monkeypatch):
    def hook(sock, n):
        if n == 1:
            sock.session['cmd_queue'].put(('Page.navigate', {'url': OTHER}))
    sock = pane(monkeypatch, [REFUSED, FINE], hook)
    assert [u for _, u in sock.loads] == [URL, OTHER]


def test_pane_that_got_a_page_during_the_pause_keeps_it(monkeypatch):
    def hook(sock, n):
        sock.out.append({'method': 'Page.frameNavigated', 'params': {
            'frame': {'id': 'f', 'url': OTHER, 'loaderId': 'new'}}})
    assert [u for _, u in pane(monkeypatch, [REFUSED, FINE], hook).loads] == [URL]


def test_pane_its_own_late_blank_page_does_not_stop_the_repeat(monkeypatch):
    def hook(sock, n):
        if n == 1:
            sock.out.append({'method': 'Page.frameNavigated', 'params': {
                'frame': {'id': 'f', 'url': 'about:blank', 'loaderId': 'blank'}}})
    assert [u for _, u in pane(monkeypatch, [REFUSED, FINE], hook).loads] == [URL, URL]


def test_pane_reload_names_no_address_and_does_not_stop_the_repeat(monkeypatch):
    def hook(sock, n):
        if n == 1:
            sock.session['cmd_queue'].put(('Page.reload', {}))
    assert [u for _, u in pane(monkeypatch, [REFUSED, FINE], hook).loads] == [URL, URL]


def test_pane_opened_blank_repeats_the_address_queued_at_launch(monkeypatch):
    """Desk's sign-in pane starts at about:blank and gets its real address by the queue."""
    sock = pane(monkeypatch, [REFUSED, REFUSED, FINE], url='about:blank',
                queued=[('Page.navigate', {'url': URL})])
    assert [u for _, u in sock.loads] == ['about:blank', URL, URL]


# ── callers that wait for the answer ─────────────────────────────────────────

@pytest.fixture
def pauses(monkeypatch):
    from mc import browser_first_load
    seen = []
    monkeypatch.setattr(browser_first_load, 'sleep', seen.append)
    return seen


class Conn:
    def __init__(self, answers):
        self.answers, self.loads = list(answers), 0

    def call(self, method, params=None, timeout=None):
        if method == 'Target.createTarget':
            return {'targetId': 'tab'}
        if method == 'Page.navigate':
            assert params == {'url': URL}
            self.loads += 1
            return self.answers[self.loads - 1]
        return {}

    def close(self):
        pass


@pytest.fixture
def conn_pane(monkeypatch):
    monkeypatch.setattr(browser_hidden_read, '_Conn', lambda conn: conn)
    monkeypatch.setattr(br, '_cdp_version', lambda *a, **k: {})
    monkeypatch.setattr(br, '_cdp_transport', lambda *a, **k: object())
    pane_ = {'session_id': 'pane', 'status': 'running', 'cmd_queue': queue.Queue(), 'port': None}

    def with_answers(answers):
        conn = Conn(answers)
        monkeypatch.setattr(br, '_cdp_browser_conn', lambda *a, **k: conn)
        monkeypatch.setattr(br, '_cdp_page_conn', lambda *a, **k: conn)
        return pane_, conn
    return with_answers


@pytest.mark.parametrize('answers, loads', ANSWERS)
def test_agent_tab(conn_pane, pauses, answers, loads):
    pane_, conn = conn_pane(answers)
    tab = browser_agent_tabs.AgentTab(pane_, 'p')
    tab.open(URL)
    assert conn.loads == loads and pauses == [.25] * (loads - 1)
    assert tab.url == URL


@pytest.mark.parametrize('answers, loads', ANSWERS)
def test_background_read(conn_pane, pauses, monkeypatch, answers, loads):
    pane_, conn = conn_pane(answers)
    monkeypatch.setattr(br, 'named_profile_exists', lambda p: True)
    monkeypatch.setattr(br, '_session_using_profile', lambda p: pane_)
    monkeypatch.setattr(br, '_import_ws', lambda: object())
    assert browser_hidden_read.HiddenTabReader('p', 'main')._open(URL) is None
    assert conn.loads == loads and pauses == [.25] * (loads - 1)


@pytest.mark.parametrize('answers, loads', ANSWERS)
def test_desk_capture(pauses, monkeypatch, answers, loads):
    sent = []

    class Transport:
        def request(self, method, params=None, session_id=None, timeout=5):
            if method == 'Target.createTarget':
                return {'targetId': 'tab'}
            if method == 'Target.attachToTarget':
                return {'sessionId': 's'}
            if method == 'Page.navigate':
                sent.append(params['url'])
                return answers[len(sent) - 1]
            if method == 'Runtime.evaluate':
                return {'result': {'value': json.dumps(
                    {'ready': 'complete', 'url': URL, 'type': 'text/html'})}}
            if method == 'Page.captureScreenshot':
                return {'data': base64.b64encode(b'picture').decode()}
            return {}

        def close(self):
            pass

    proxy = SimpleNamespace(addresses=lambda *a: None, start=lambda: 1, close=lambda: None)
    monkeypatch.setattr(desk_capture, 'CaptureProxy', lambda **k: proxy)
    monkeypatch.setattr(desk_capture.browser_cdp_pipe, 'spawn', lambda *a, **k: (
        SimpleNamespace(wait=lambda timeout=None: 0), Transport()))
    monkeypatch.setattr(br, '_find_chromium', lambda: 'chromium')
    monkeypatch.setattr(br, '_register_process', lambda *a, **k: None)
    if answers[loads - 1] is FINE:
        assert desk_capture.screenshot(URL, set(), project_id='p') == b'picture'
    else:
        with pytest.raises(desk_capture.Error, match='The app could not be opened. Check its address'):
            desk_capture.screenshot(URL, set(), project_id='p')
    assert sent == [URL] * loads and pauses == [.25] * (loads - 1)
