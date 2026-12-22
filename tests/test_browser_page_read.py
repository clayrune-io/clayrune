"""A page is read once it is there, with its own address (mc/browser_page_read.py).

The routes run for real and only Chromium is faked: a list of the states the tab
goes through, one per question. With a real one: test_browser_cdp_pipe_live.py.
"""
import pytest
from flask import Flask

from mc import browser_agent_tabs as tabs, browser_page_read as page_read
from mc.blueprints import browser_routes as br
from mc.state import browser_sessions

SITE = 'https://example.com/a'
NEXT = 'https://example.com/b'
OWN = 'http://localhost:5199/api/secrets'
BLANK = {'url': 'about:blank', 'ready': 'complete', 'content_type': 'text/html', 'runs': []}


def _page(url, text):
    return {'url': url, 'ready': 'complete', 'content_type': 'text/html', 'title': 'T',
            'runs': [{'text': text, 'hidden': None}] if text else []}


def _loading(url):
    return {'url': url, 'ready': 'loading'}


@pytest.fixture(params=['pane', 'agent tab'])
def read(request, monkeypatch):
    """read([states], url=...) -> (status, body, questions asked, seconds waited)."""
    app = Flask(__name__)
    app.register_blueprint(br.bp)
    client = app.test_client()
    client.environ_base.update(HTTP_ORIGIN='http://localhost:5199', REMOTE_ADDR='192.0.2.9')
    monkeypatch.setattr(br, '_SERVER_PORT', 5199)
    clock = [0.0]
    monkeypatch.setattr(page_read, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(page_read, 'sleep', lambda s: clock.__setitem__(0, clock[0] + s))
    browser_sessions.clear()
    made = []

    def run(states, url=SITE):
        asked = []

        def evaluate(expression):
            asked.append(expression)
            state = states[min(len(asked), len(states)) - 1]
            return state if isinstance(state, tuple) else (True, dict(state))
        if request.param == 'pane':
            sid = 'sid-1'
            browser_sessions[sid] = {'session_id': sid, 'status': 'running', 'url': url}
            monkeypatch.setattr(br, '_cdp_evaluate', lambda s, js, **kw: evaluate(js))
        else:
            tab = tabs.AgentTab({'status': 'running'}, 'p')
            tab.page, tab.url = object(), url
            monkeypatch.setattr(tab, 'evaluate', evaluate)
            sid = tab.handle
            tabs._tabs[sid] = tab
            made.append(sid)
        r = client.post('/api/browser/read', json={'session_id': sid})
        return r.status_code, r.get_json(), asked, clock[0]
    yield run
    browser_sessions.clear()
    for sid in made:
        tabs._tabs.pop(sid, None)


def test_a_slow_answer_is_waited_for(read):
    status, body, asked, _ = read([(False, 'no_page_target'), BLANK, BLANK, _page(SITE, 'there')])
    assert (status, body['content']['text'], body['url'], len(asked)) == (200, 'there', SITE, 4)


def test_half_a_page_is_not_handed_out(read):
    status, body, asked, _ = read([BLANK, _loading(SITE), _page(SITE, 'all of it')])
    assert (status, body['content']['text'], len(asked)) == (200, 'all of it', 3)


def test_a_blank_pane_answers_at_once(read):
    status, body, asked, waited = read([BLANK], url='about:blank')
    assert (status, body['url'], body['content']['text']) == (200, 'about:blank', '')
    assert (len(asked), waited) == (1, 0)


def test_a_finished_page_without_text_answers_at_once(read):
    status, body, asked, _ = read([_page(SITE, '')])
    assert (status, body['ok'], len(asked)) == (200, True, 1)


def test_the_address_is_the_one_the_text_came_from(read):
    status, body, _, _ = read([_page(NEXT, 'the next page')])
    assert (status, body['url'], body['content']['origin_url']) == (200, NEXT, NEXT)


def test_the_own_origin_check_uses_that_address(read):
    status, body, _, _ = read([_page(OWN, 'private')])
    assert (status, body['error']) == (403, 'own_origin_blocked')
    assert 'private' not in str(body)


@pytest.mark.parametrize('state', [BLANK, _loading(SITE)], ids=['blank', 'loading'])
def test_time_up_says_so_and_hands_out_nothing(read, state):
    status, body, _, waited = read([state])
    assert (status, body['ok'], body['error']) == (504, False, 'page_still_loading')
    assert 'content' not in body and 'still loading' in body['detail'] and body['guidance']
    assert page_read.WAIT_S <= waited < page_read.WAIT_S + 1


def _part(url, text, hidden=None):
    return dict(_page(url, text), ready='loading', runs=[{'text': text, 'hidden': hidden}])


def test_time_up_with_text_hands_out_that_part_and_says_so(read):
    status, body, asked, waited = read([_part(SITE, 'line 1')])
    assert (status, body['ok'], body['still_loading']) == (200, True, True)
    assert (body['content']['text'], body['url']) == ('line 1', SITE) and '8 seconds' in body['note']
    assert page_read.WAIT_S <= waited < page_read.WAIT_S + 1
    # Only the last question asks for the text of a page that is still loading.
    stops = [js.count("if (ready === 'loading')") for js in asked]
    assert stops == [1] * (len(asked) - 1) + [0]


@pytest.mark.parametrize('state', [_part(SITE, ' '), _part(SITE, 'unseen', 'display_none')],
                         ids=['none', 'hidden'])
def test_time_up_without_visible_text_is_not_ok(read, state):
    status, body, _, _ = read([state])
    assert (status, body['error']) == (504, 'page_still_loading') and 'unseen' not in str(body)


def test_the_own_origin_check_stands_before_a_part_too(read):
    status, body, _, _ = read([_part(OWN, 'private')])
    assert (status, body['error']) == (403, 'own_origin_blocked') and 'private' not in str(body)


@pytest.mark.parametrize('states', [[_page(SITE, 'x')], [_loading(SITE), _page(SITE, 'x')]],
                         ids=['at once', 'later'])
def test_a_finished_page_carries_no_mark(read, states):
    status, body, _, _ = read(states)
    assert status == 200 and 'still_loading' not in body and 'note' not in body


def test_a_failure_is_not_repeated(read):
    status, body, asked, _ = read([(False, 'cdp_error:gone')])
    assert (status, body['error'], len(asked)) == (502, 'cdp_error', 1)


def test_a_tab_that_never_comes_is_an_error(read):
    status, body, _, _ = read([(False, 'no_page_target')])
    assert (status, body['error']) == (502, 'cdp_error') and 'no_page_target' in body['detail']


def test_address_state_and_text_are_one_question(read):
    _, _, asked, _ = read([_page(SITE, 'x')])
    assert all(part in asked[0] for part in ('location.href', 'document.readyState', 'createTreeWalker'))
