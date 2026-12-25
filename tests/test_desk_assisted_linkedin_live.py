"""LinkedIn's fill-in in a real Chromium, on tools/smoke/MOCK_linkedin_compose.html.

What this pins that a fake driver cannot: the pane driver's own page scripts (who the composer
posts as, two controls with one name) and that "Post" is on screen and never pressed. It is a
hand-written stand-in: NONE of this has run against linkedin.com. Skipped without Chromium.
"""
from __future__ import annotations

import http.server
import threading
import types
from pathlib import Path

import pytest

from mc import desk_assisted_linkedin as li
from mc import desk_assisted_linkedin_pane as pane
from mc import desk_assisted_post as ap
from test_desk_assisted_post import mock_pane  # noqa: F401  (the real-Chromium fixture)

PAGE = Path(__file__).resolve().parents[1] / 'tools' / 'smoke' / 'MOCK_linkedin_compose.html'
BODY = 'A LinkedIn post for the MOCK run\n\nsecond paragraph'


@pytest.fixture
def mock_linkedin():
    html = PAGE.read_bytes()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_port}'
    srv.shutdown()


def _post(base, query='', media=()):
    route = types.SimpleNamespace(**{**vars(li), 'HOSTS': ('127.0.0.1',),
                                     'SIGNED_IN': {**li.SIGNED_IN, 'timeout_s': 5}})
    steps = tuple({**s, 'url': f'{base}/feed/{query}'} if s['op'] == 'navigate' else s for s in li.STEPS)
    if not media:
        steps = tuple(s for s in steps if s.get('when') != 'media')
    return {'route': route, 'body': BODY, 'media': list(media), 'names': ['Clayrune'], 'steps': steps,
            'handle': 'Clayrune'}


def _driver(session):
    d = pane.LinkedInDriver(session)
    d.HOST = '127.0.0.1'
    return d


def test_MOCK_live_the_composer_is_filled_in_and_post_is_never_pressed(mock_pane, mock_linkedin, tmp_path):  # noqa: F811
    br, session, _ = mock_pane
    ev = lambda js: br._cdp_evaluate(session, js, timeout=8)[1]   # noqa: E731
    files = [tmp_path / 'one.png', tmp_path / 'two.png']
    files[0].write_bytes(b'1' * 11)
    files[1].write_bytes(b'2' * 22)
    driver = _driver(session)
    try:
        out = ap.run(_post(mock_linkedin, media=[str(f) for f in files]), driver)
    finally:
        driver.close()
    assert out['ok'] and out['account_confirmed'] and out['final_button_present'] is True, out
    assert ev('window.__files') == ['one.png:11', 'two.png:22']
    typed = ev('document.getElementById("text").innerText')
    assert [line for line in typed.split('\n') if line.strip()] == [x for x in BODY.split('\n') if x]
    assert 'old draft' not in typed
    assert ev('window.__postClicks') == 0 and ev('window.__stage') == 'composer'


@pytest.mark.parametrize('query,code,says', [
    ('?as=Ada+Lovelace', 'wrong_account', 'Ada Lovelace'),
    ('?twice=1', 'step_failed', 'more than one'),
    ('?held=1', 'step_failed', 'already holds'),
])
def test_MOCK_live_stops_leave_the_text_alone(mock_pane, mock_linkedin, query, code, says):  # noqa: F811
    br, session, _ = mock_pane
    ev = lambda js: br._cdp_evaluate(session, js, timeout=8)[1]   # noqa: E731
    driver = _driver(session)
    try:
        with pytest.raises(ap.AssistedError) as e:
            ap.run(_post(mock_linkedin, query), driver)
    finally:
        driver.close()
    assert e.value.code == code and says in str(e.value), e.value
    assert ev('document.getElementById("text").innerText.trim()') == 'old draft'
    assert ev('window.__postClicks') == 0
