"""Reopening a named profile must not throw away the page a person is on."""
import queue

from flask import Flask
import pytest

from mc import browser_operate, caller_attribution as ca
from mc.blueprints import browser_routes as br

SIGN_IN = 'https://site.example.test/login'
SECOND_STEP = 'https://site.example.test/login/code'


@pytest.fixture
def reopen(monkeypatch):
    pane = {'session_id': 'pane', 'profile': 'main', 'status': 'running', 'url': SIGN_IN,
            'live_url': SECOND_STEP, 'active_target_id': 'tab', 'cmd_queue': queue.Queue()}

    def launch(*args, reuse_result=None, **kwargs):
        pane['reused'] = True
        if reuse_result is not None:
            reuse_result['reused'] = True
        return pane, None

    monkeypatch.setattr(br, '_launch_browser', launch)
    monkeypatch.setattr(browser_operate, 'enabled', lambda: False)
    app = Flask(__name__)
    app.register_blueprint(br.bp)

    def call(url, status=ca.UNATTRIBUTED):
        monkeypatch.setattr(ca, 'request_attribution', lambda *a: ca.Attribution(status))
        response = app.test_client().post('/api/browser/launch', json={'profile': 'main', 'url': url},
                                          headers={'Origin': 'http://localhost'})
        assert response.status_code == 200
        return None if pane['cmd_queue'].empty() else pane['cmd_queue'].get_nowait()

    return call


def test_same_address_keeps_the_page_reached_since(reopen):
    assert reopen(SIGN_IN) is None


def test_another_address_navigates(reopen):
    assert reopen('https://other.example.test/') == ('Page.navigate', {'url': 'https://other.example.test/'})


def test_first_address_works_again_after_an_unresolved_navigation(reopen):
    assert reopen('https://other.example.test/', ca.UNAVAILABLE) is not None
    assert reopen(SIGN_IN) == ('Page.navigate', {'url': SIGN_IN})
    assert reopen(SIGN_IN) is None


def test_an_unresolved_navigation_does_not_cost_a_later_reload(reopen):
    third = 'https://third.example.test/'
    assert reopen('https://other.example.test/', ca.UNAVAILABLE) is not None
    assert reopen(third) == ('Page.navigate', {'url': third})
    assert reopen(third) is None
