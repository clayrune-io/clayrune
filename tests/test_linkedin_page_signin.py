"""LinkedIn Company Page account stuck on "Sign in again" (2026-12-08).

Measured on the real profile: /feed/ now lands on /feed/foryou/, and the old
evidence (`.global-nav__me`, a header /messaging/ link) matched 0 elements on a
signed-in member. Every check failed as signed_out and filed a sign-in request
the member could never clear. These tests pin the repaired check against the
shape of that real account record.
"""
import pytest

from mc import desk, desk_browser_accounts as accounts
from mc.blueprints import browser_routes
from mc.desk_connect import browser_check as b, registry, signin_landing, verification as v

# The selectors the live, signed-in page exposed (counts only, no page text kept).
SIGNED_IN = ["a[href*='/notifications/']", "a[href*='/mynetwork']"]


class Reader:
    def __init__(self, final, present):
        self.final, self.present, self.closed = final, set(present), False

    def read(self, url):
        return {'ok': True, 'final_url': self.final}

    def _evaluate(self, js, *args):
        spec = (registry.profile('linkedin') or {})['signin_check']['selectors']
        return True, {'href': self.final, 'matches': [s in self.present for s in spec]}

    def close(self):
        self.closed = True


@pytest.fixture
def store(tmp_path, monkeypatch):
    v._forget_all_for_tests()
    monkeypatch.setattr(desk, 'STORE_PATH', tmp_path / 'desk.json')
    monkeypatch.setattr(browser_routes, 'named_profile_exists', lambda _: True)
    monkeypatch.setattr(b, 'profile_stamp', lambda name: (name, 1))
    data = desk._empty_store()
    # Same shape as the stored Clayrune page account (no operator values).
    data['accounts'] = {'acct-page': {
        'id': 'acct-page', 'platform': 'linkedin', 'identity': 'Example Page', 'label': 'in · Example Page',
        'account_kind': 'organization', 'organization_id': '1000', 'browser_profile': 'page_admin',
        'read_via': 'pane'}}
    desk._write_store(data)
    yield data
    v._forget_all_for_tests()


def check():
    return b.run(b.clean({'url': 'https://www.linkedin.com', 'browser_profile': 'page_admin'}))


def test_profile_evidence_is_the_live_signed_in_navigation():
    spec = (registry.profile('linkedin') or {})['signin_check']
    assert spec == {'url': 'https://www.linkedin.com/feed/', 'selectors': SIGNED_IN}


def test_signed_in_member_redirected_to_foryou_verifies_and_clears_the_card(store, monkeypatch):
    monkeypatch.setattr(b, 'reader_for', lambda _: Reader('https://www.linkedin.com/feed/', []))
    out = check()
    assert out['state'] == 'sign_in_required' and out['needs_signin']
    assert [r['name'] for r in accounts.snapshot()['signin_requests']] == ['in · Example Page']

    reader = Reader('https://www.linkedin.com/feed/foryou/', SIGNED_IN)
    monkeypatch.setattr(b, 'reader_for', lambda _: reader)
    out = check()
    assert out['state'] == 'verified' and not out['needs_signin'] and reader.closed
    snap = accounts.snapshot()
    assert snap['signin_requests'] == []
    assert [r['needs_signin'] for r in snap['browser_accounts']] == [False]


def test_old_evidence_alone_no_longer_passes(store, monkeypatch):
    monkeypatch.setattr(b, 'reader_for', lambda _: Reader('https://www.linkedin.com/feed/foryou/',
                                                          ['.global-nav__me', "a[href*='/messaging/']"]))
    assert check()['state'] == 'sign_in_required'


@pytest.mark.parametrize('final', ['https://www.linkedin.com/login', 'https://www.linkedin.com/authwall',
                                   'https://www.linkedin.com/', 'https://www.linkedin.com/feedback/'])
def test_login_and_neighbouring_pages_never_pass_even_with_the_evidence(store, monkeypatch, final):
    monkeypatch.setattr(b, 'reader_for', lambda _: Reader(final, SIGNED_IN))
    out = check()
    assert out['state'] == 'sign_in_required' and out['needs_signin']


@pytest.mark.parametrize('actual,expected,ok', [
    ('/feed/', '/feed/', True), ('/feed', '/feed/', True), ('/feed/foryou/', '/feed/', True),
    ('/feed/following/', '/feed', True), ('/feedback/', '/feed/', False), ('/login', '/feed/', False),
    ('/', '/feed/', False),
    # A root check keeps the exact match: a login page is "beneath" the root.
    ('/', '/', True), ('', '/', True), ('/accounts/login/', '/', False),
    ('/home/x', '/home', True), ('/homepage', '/home', False),
])
def test_landing_rule(actual, expected, ok):
    assert signin_landing.landed_on(actual, expected) is ok


def test_root_check_still_refuses_a_login_page_with_matching_evidence(monkeypatch):
    v._forget_all_for_tests()
    monkeypatch.setattr(b.br, 'named_profile_exists', lambda name: True)
    monkeypatch.setattr(b, 'profile_stamp', lambda name: (name, 1))

    class Insta(Reader):
        def _evaluate(self, js, *args):
            return True, {'href': self.final, 'matches': [True, True]}
    monkeypatch.setattr(b, 'reader_for', lambda _: Insta('https://www.instagram.com/accounts/login/', []))
    import mc.desk_browser_accounts as dba
    monkeypatch.setattr(dba, 'observe', lambda *a: None)
    out = b.run(b.clean({'url': 'https://www.instagram.com', 'browser_profile': 'main'}))
    assert out['state'] == 'sign_in_required'
    v._forget_all_for_tests()
