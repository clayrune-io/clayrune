"""Who receives a page's "Copy" (mc/browser_pane_clipboard.py, MC-1280).

The browser half (hooking the page, the isolated world) is covered against a
real Chromium by tools/smoke/browser-pane-clipboard.mjs.
"""
from __future__ import annotations

import queue

import pytest
from flask import Flask

from mc import browser_pane_clipboard as clip
from mc import caller_attribution as ca
from mc.blueprints import browser_clipboard_routes as routes
from mc.blueprints import browser_routes as br
from mc.state import browser_sessions


def _session(**extra):
    session = {'session_id': 's1', 'status': 'running', 'active_target_id': 'T1',
               'root_target_id': 'T1', 'tabs': {'T1': {'session_id': None}},
               'cmd_queue': queue.Queue()}
    session.update(extra)
    return session


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now


@pytest.fixture()
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(clip, 'time', c)
    return c


@pytest.fixture()
def page_copy(monkeypatch):
    """Stand in for the page: `writes` is [(seconds, text)] it has copied."""
    writes: list[tuple[float, str]] = []

    def take(page, since_ms, until_ms):
        for item in reversed(writes):
            if since_ms <= item[0] * 1000 < until_ms:
                writes.remove(item)
                return item[1]
        return None

    monkeypatch.setattr(clip, '_take_from_page', take)
    return writes


def _click(session, **data):
    base = {'type': 'mouse', 'button': 'left'}
    clip.note_input(session, {**base, 'action': 'mousePressed', **data}, trusted=True)
    return clip.note_input(session, {**base, 'action': 'mouseReleased', **data}, trusted=True)


def test_click_and_tap_mint_a_token(clock):
    session = _session()
    assert _click(session)['clip']
    assert clip.note_input(session, {'type': 'mouse', 'action': 'click'}, trusted=True)['clip']


@pytest.mark.parametrize('data', [
    {'type': 'mouse', 'action': 'mouseMoved'},
    {'type': 'mouse', 'action': 'mouseReleased'},            # no press before it
    {'type': 'wheel'}, {'type': 'key', 'key': 'Enter'}, {'type': 'text', 'text': 'x'},
    {'type': 'navigate', 'url': 'https://example.com'},
])
def test_nothing_else_mints_one(clock, data):
    assert clip.note_input(_session(), data, trusted=True) == {}


def test_right_click_mints_none(clock):
    assert _click(_session(), button='right') == {}


def test_a_caller_that_cannot_be_told_apart_gets_none(clock):
    session = _session()
    clip.note_input(session, {'type': 'mouse', 'action': 'mousePressed'}, trusted=False)
    assert clip.note_input(session, {'type': 'mouse', 'action': 'mouseReleased'}, trusted=False) == {}


def test_the_clicks_write_is_handed_over_once(clock, page_copy):
    session = _session()
    token = _click(session)['clip']
    page_copy.append((clock.now + 0.1, 'https://example.com/p/1'))
    assert clip.collect(session, token) == {'text': 'https://example.com/p/1', 'done': True}
    page_copy.append((clock.now + 0.2, 'again'))
    assert clip.collect(session, token) == {'done': True}


def test_writes_before_the_press_or_after_the_window_are_dropped(clock, page_copy):
    session = _session()
    page_copy.append((clock.now - 1, 'written before any click'))
    token = _click(session)['clip']
    page_copy.append((clock.now + clip.WINDOW_SECONDS + 1, 'written too late'))
    assert clip.collect(session, token) == {'done': False}
    clock.now += clip.WINDOW_SECONDS + 1
    assert clip.collect(session, token) == {'done': True}
    assert [t for _, t in page_copy] == ['written before any click', 'written too late']


def test_a_second_click_ends_the_first_ones_window(clock, page_copy):
    session = _session()
    first = _click(session)['clip']
    clock.now += 1
    second = _click(session)['clip']
    page_copy.append((clock.now + 0.1, 'from the second click'))
    assert 'text' not in clip.collect(session, first)
    assert clip.collect(session, second)['text'] == 'from the second click'


def test_an_agent_action_ends_the_window_and_blocks_the_next(clock, page_copy):
    session = _session()
    token = _click(session)['clip']
    clock.now += 0.5
    clip.agent_acted(session)
    page_copy.append((clock.now + 0.1, 'the agent clicked Copy'))
    clock.now += 0.3
    assert clip.collect(session, token) == {'done': True}
    assert _click(session) == {}                       # agent still active
    clock.now += clip.WINDOW_SECONDS
    assert _click(session)['clip']


def test_a_token_from_elsewhere_gets_nothing(clock, page_copy):
    session = _session()
    _click(session)
    page_copy.append((clock.now + 0.1, 'secret'))
    assert clip.collect(session, 'guess') == {'done': True}


def test_the_hooks_are_installed_in_both_worlds_without_runtime_enable():
    sent = []
    clip.install(lambda m, p=None, session_id=None: sent.append((m, p, session_id)), _session(), 'S9')
    assert [m for m, _, _ in sent] == ['Page.addScriptToEvaluateOnNewDocument'] * 2
    assert [p.get('worldName') for _, p, _ in sent] == ['clayrune-pane-clipboard', None]
    assert all(s == 'S9' and p['runImmediately'] for _, p, s in sent)


def test_a_cross_site_frame_is_hooked_and_tied_to_its_tab():
    session = _session(tabs={'T1': {'session_id': None}, 'T2': {'session_id': 'S2'}})
    sent = []
    send = lambda m, p=None, session_id=None: sent.append((m, session_id))  # noqa: E731
    clip.on_attached(send, session, 'S2', {'sessionId': 'F1', 'targetInfo': {'type': 'iframe'}})
    clip.on_attached(send, session, 'F1', {'sessionId': 'F2', 'targetInfo': {'type': 'iframe'}})
    clip.on_attached(send, session, None, {'sessionId': 'W1', 'targetInfo': {'type': 'worker'}})
    assert session['clip']['frames'] == {'F1': 'T2', 'F2': 'T2'}
    assert ('Target.setAutoAttach', 'F1') in sent and not any(s == 'W1' for _, s in sent)


# ── route ────────────────────────────────────────────────────────────────────

@pytest.fixture()
def client(monkeypatch):
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    monkeypatch.setattr(ca, 'request_attribution',
                        lambda *a, **k: ca.Attribution(ca.UNATTRIBUTED, detail='test'))
    session = _session()
    browser_sessions['s1'] = session
    yield app.test_client(), session
    browser_sessions.pop('s1', None)


def _fetch(http, token, sid='s1'):
    return http.post('/api/browser/clipboard', json={'session_id': sid, 'token': token},
                     headers={'Origin': 'http://localhost'})


def test_route_returns_the_text_uncached(client, clock, page_copy):
    http, session = client
    token = _click(session)['clip']
    page_copy.append((clock.now + 0.1, 'link'))
    response = _fetch(http, token)
    assert response.get_json() == {'text': 'link', 'done': True}
    assert response.headers['Cache-Control'] == 'no-store'
    assert _fetch(http, None).get_json() == {'done': True}
    assert _fetch(http, token, sid='nope').status_code == 404


def test_route_refuses_an_agent(client, monkeypatch, clock, page_copy):
    http, session = client
    token = _click(session)['clip']
    page_copy.append((clock.now + 0.1, 'link'))
    monkeypatch.setattr(ca, 'request_attribution',
                        lambda *a, **k: ca.Attribution(ca.ATTRIBUTED, 'sess-abcdef123456', 42, 'agent'))
    response = _fetch(http, token)
    assert response.status_code == 403
    assert 'link' not in response.get_data(as_text=True)


def test_input_route_gives_the_token_to_its_caller_only(monkeypatch, clock):
    app = Flask(__name__)
    app.register_blueprint(br.bp)
    monkeypatch.setattr(ca, 'request_attribution',
                        lambda *a, **k: ca.Attribution(ca.UNATTRIBUTED, detail='test'))
    session = _session()
    browser_sessions['s1'] = session
    try:
        http = app.test_client()
        body = {'session_id': 's1', 'type': 'mouse', 'x': 5, 'y': 5, 'button': 'left'}
        down = http.post('/api/browser/input', json={**body, 'action': 'mousePressed'}).get_json()
        up = http.post('/api/browser/input', json={**body, 'action': 'mouseReleased'}).get_json()
    finally:
        browser_sessions.pop('s1', None)
    assert down == {'ok': True}
    assert up['ok'] and up['clip'] in session['clip']['grants']
