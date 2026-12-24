"""MC-1105: a Desk read that finds a saved account signed out raises "Sign in again".

SYNTHETIC ONLY: the page reader is a fake; no browser, network or model is used, and
the page texts are hand-written rather than recorded from a live site.
"""
import pytest

from mc import desk
from mc import desk_browser_accounts as accounts
from mc import desk_engagement as eng
from mc import desk_engagement_signin as signin
from mc.blueprints import browser_routes

from tests.test_desk_engagement_pane import (MENTIONS_TEXT, NOW, PID, STATUS_TEXT, FakePages, _acc, _body,
                                             _post, _project)

LOGIN_URL = 'https://x.com/i/flow/login'
SIGNED_OUT = _body('Sign in to X\nPhone, email, or username', LOGIN_URL, 'Log in to X / X')
SIGNED_IN = _body(MENTIONS_TEXT)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(desk, 'STORE_PATH', tmp_path / 'desk.json')
    monkeypatch.setattr(desk, 'SIGNALS_PATH', tmp_path / 'sig.jsonl')
    monkeypatch.setattr(browser_routes, 'named_profile_exists', lambda _: True)
    _project(accounts=[_acc(browser_profile='main')])
    data = desk._read_store()
    data['accounts']['ch-x-ron'] = {'id': 'ch-x-ron', 'platform': 'x', 'identity': '@ron',
                                    'browser_profile': 'main'}
    desk._write_store(data)
    return tmp_path


def poll(page, status=None):
    """page answers the mentions address; status the post address, when there is a post."""
    pages = {eng.X_MENTIONS_URL: page}
    if status is not None:
        pages[eng.X_STATUS_URL.format(id='111')] = status
    fake = FakePages(pages)
    reader = eng.PaneXReader(PID, 'main', account=_acc(browser_profile='main'),
                             page_reader_factory=lambda _p, _n: fake, profile_exists=lambda _n: True)
    return eng.poll_project(PID, readers={'x': reader}, now=NOW)


def requests():
    return accounts.snapshot()['signin_requests']


def test_a_signed_out_read_raises_one_request_however_often_it_is_read(store):
    poll(SIGNED_OUT)
    assert [(r['service'], r['profiles']) for r in requests()] == [('x', ['main'])]
    first = desk._read_store()[accounts.REQUESTS]
    poll(SIGNED_OUT)
    poll(SIGNED_OUT)
    assert desk._read_store()[accounts.REQUESTS] == first and len(requests()) == 1


def test_a_later_passing_check_clears_it(store):
    poll(SIGNED_OUT)
    assert requests()
    accounts.observe({'check': True, 'url': 'https://x.com', 'browser_profile': 'main'}, {'state': 'verified'})
    assert not requests()


def test_the_saved_request_holds_no_page_content(store):
    poll(_body('Sign in to X\nSENTINEL-PAGE-TEXT', LOGIN_URL + '?SENTINEL-QUERY=1', 'Log in to X / X'))
    assert requests()
    assert 'SENTINEL' not in desk.STORE_PATH.read_text(encoding='utf-8')


@pytest.mark.parametrize('page', [
    {'ok': False, 'error': 'timeout', 'detail': 'the page did not load'},
    {'ok': False, 'error': 'navigation_failed', 'detail': 'blocked'},
    {'ok': False, 'error': 'domain_not_allowed', 'detail': 'not on the list'},
    _body('Something went wrong. Try reloading.', 'https://x.com/notifications/mentions'),
    _body('', 'https://x.com/notifications/mentions'),
], ids=['timeout', 'blocked', 'refused', 'error-page', 'missing-elements'])
def test_a_failure_that_is_not_signed_out_raises_nothing(store, page):
    error = poll(page)['platforms']['x'].get('error') or ''
    assert 'browser pane read failed' in error or 'did not look like' in error, error
    assert not requests()


def test_a_signed_in_read_raises_nothing(store):
    poll(SIGNED_IN)
    assert not requests()


def test_signed_out_while_reading_post_numbers_raises_it_too(store):
    _post()
    poll(SIGNED_IN, status=SIGNED_OUT)
    assert requests()


def test_post_numbers_that_load_raise_nothing(store):
    _post()
    report = poll(SIGNED_IN, status=_body(STATUS_TEXT, eng.X_STATUS_URL.format(id='111')))
    assert report['platforms']['x']['metrics_written'] and not requests()


@pytest.mark.parametrize('platform,account,via', [
    ('x', {'browser_profile': 'main'}, 'api'),          # an API refusal says nothing about the profile
    ('x', {}, 'pane'),                                  # no profile named
    ('x', None, 'pane'),
    ('some-other-site.example', {'browser_profile': 'main'}, 'pane'),
])
def test_reads_with_no_saved_browser_sign_in_raise_nothing(store, platform, account, via):
    signin.report(platform, account, via, eng.NotSignedIn('sign in'))
    assert not requests()


def test_a_request_that_cannot_be_saved_does_not_break_the_read(store, monkeypatch):
    monkeypatch.setattr(accounts, 'observe', lambda *a: (_ for _ in ()).throw(OSError('disk')))
    report = poll(SIGNED_OUT)
    assert report['platforms']['x']['state'] == 'not_connected'
    assert report['platforms']['x']['error']
