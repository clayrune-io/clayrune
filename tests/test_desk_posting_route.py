"""`mc/desk_posting_route.py` (FIRE_AND_FORGET_PLAN unit 1): how posts get out of
one account and what still blocks them, for each mode, each blocker and a service
the Desk has never seen.

The publish, consent, website and browser-check answers are the real functions;
only the vault listing, the OAuth status and the saved browser verdict are stood in,
so nothing here opens a credential or touches the network.
"""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import desk_accounts as _accounts  # noqa: E402
from mc import desk_posting_route as _posting  # noqa: E402
from mc.desk_connect import browser_check as _browser  # noqa: E402


class _World:
    def __init__(self):
        self.entries = {}
        self.oauth = {'state': 'connected', 'reason': None}
        self.locked = False
        self.browser = 'verified'
        self.opened = []
        self.opened_by_status = []

    def signed_in(self, name='oauth.x', unattended=True):
        self.entries[name] = {'name': name, 'allow_unattended': unattended}


@pytest.fixture
def world(monkeypatch):
    w = _World()
    monkeypatch.setattr(_accounts.secrets_store, 'list_secrets', lambda *a, **k: list(w.entries.values()))
    monkeypatch.setattr(_accounts.secrets_store, 'is_readable', lambda n: w.opened.append(n) or True)
    monkeypatch.setattr(_accounts.secrets_store, 'is_locked', lambda: w.locked)

    def oauth_status(service, account_id=None, *, open_entry=True):
        w.opened_by_status.append(open_entry)
        return dict(w.oauth)

    monkeypatch.setattr(_accounts._oauth, 'status', oauth_status)
    monkeypatch.setattr(_browser, 'account_status', lambda service, name: {'status': {'state': w.browser}})
    return w


def acct(platform, capability='direct', **over):
    return {'id': f'acct_{platform}', 'platform': platform, 'identity': '@me', 'label': platform,
            'capability': capability, **over}


def policy(read=False, post=False, media=False, route='x-oauth', kind='account'):
    ops = {'read': read, 'post': post}
    scopes = []
    if post:
        scopes.append({'operation': 'post', 'purpose': 'publish', 'capability': 'post', 'route_id': route,
                       'account_kind': kind})
    if media:
        scopes.append({'operation': 'post', 'purpose': 'publish', 'capability': 'media', 'route_id': route,
                       'account_kind': kind})
    return {**ops, 'scopes': scopes}


def codes(route):
    return [b['code'] for b in route['blockers']]


def test_x_signed_in_goes_out_by_itself(world):
    world.signed_in()
    assert _posting.route_for(acct('x')) == {'mode': 'automatic', 'blockers': []}
    assert world.opened == [] and world.opened_by_status == [False], 'the route opens no credential'


@pytest.mark.parametrize('state', ['needs_signin', 'not_connected', 'key_unreadable'])
def test_x_missing_or_expired_sign_in(world, state):
    world.oauth = {'state': state, 'reason': 'x'}
    route = _posting.route_for(acct('x'))
    assert route['mode'] == 'automatic' and codes(route) == ['signin']
    assert route['blockers'][0]['fix'] == 'signin'


def test_locked_vault(world):
    world.oauth = {'state': 'vault_locked', 'reason': 'locked'}
    route = _posting.route_for(acct('x'))
    assert codes(route) == ['vault_locked'] and route['blockers'][0]['fix'] == 'unlock'


def test_attended_only_sign_in(world):
    world.signed_in(unattended=False)
    route = _posting.route_for(acct('x'))
    assert route['mode'] == 'automatic' and codes(route) == ['attended_only']


def _with_policy(monkeypatch, decisions):
    from mc.desk_connect import permission_policy
    monkeypatch.setattr(permission_policy, 'decision',
                        lambda rec, op, *, capability, **kw: decisions.get(capability))


def test_post_not_allowed(world, monkeypatch):
    world.signed_in()
    _with_policy(monkeypatch, {'post': False, 'media': False})
    route = _posting.route_for(acct('x'))
    assert codes(route) == ['post_permission'] and route['blockers'][0]['fix'] == 'permissions'


def test_pictures_and_video_not_allowed(world, monkeypatch):
    world.signed_in()
    _with_policy(monkeypatch, {'post': True, 'media': False})
    route = _posting.route_for(acct('x'))
    assert codes(route) == ['media_permission'] and route['blockers'][0]['fix'] == 'permissions'


def test_new_account_policy_blocks_until_post_is_ticked(world):
    """The real consent code on a real new-account policy, not a stand-in."""
    from mc.desk_connect import new_account_consent
    world.signed_in()
    rec = acct('x')
    new_account_consent.initialize(rec, None)
    assert codes(_posting.route_for(rec)) == ['post_permission']


def test_several_blockers_are_all_listed(world, monkeypatch):
    world.oauth = {'state': 'needs_signin', 'reason': 'x'}
    _with_policy(monkeypatch, {'post': False})
    assert codes(_posting.route_for(acct('x'))) == ['signin', 'post_permission']


def test_website_with_complete_setup_goes_out_by_itself(world, monkeypatch):
    from mc import desk_website
    monkeypatch.setattr(desk_website, 'config', lambda acc: {})
    rec = acct('blog', account_kind='own_website')
    assert _posting.route_for(rec) == {'mode': 'automatic', 'blockers': []}


def test_website_setup_incomplete(world):
    rec = acct('blog', account_kind='own_website', identity='https://example.com', website={})
    route = _posting.route_for(rec)
    assert route['mode'] == 'automatic' and codes(route) == ['website_setup']
    assert route['blockers'][0]['fix'] is None
    assert 'site repository' in route['blockers'][0]['text']


def test_linkedin_page_posted_by_hand(world):
    rec = acct('linkedin', 'manual', account_kind='organization')
    assert _posting.route_for(rec) == {'mode': 'post_it', 'blockers': []}


def test_linkedin_page_set_to_automatic_waits_for_approval(world):
    route = _posting.route_for(acct('linkedin', account_kind='organization'))
    assert route['mode'] == 'post_it' and codes(route) == ['not_available']
    assert route['blockers'][0]['fix'] == 'post_by_hand'


def test_linkedin_personal_profile_has_no_fix(world):
    route = _posting.route_for(acct('linkedin', account_kind='member'))
    assert codes(route) == ['not_available'] and route['blockers'][0]['fix'] is None


def test_linkedin_once_approved_is_automatic_and_needs_the_page_number(world, monkeypatch):
    monkeypatch.setattr(_accounts, 'LINKEDIN_ORG_POSTING_APPROVED', True)
    world.signed_in('linkedin.oauth-token')
    assert _posting.route_for(acct('linkedin', organization_id='123'))['blockers'] == []
    assert codes(_posting.route_for(acct('linkedin'))) == ['company_page']


@pytest.mark.parametrize('platform', ['instagram', 'youtube'])
def test_assisted_needs_a_press(world, platform):
    rec = acct(platform, 'assisted', browser_profile='p')
    assert _posting.route_for(rec) == {'mode': 'post_it', 'blockers': []}


def test_assisted_sign_in_ran_out(world):
    world.browser = 'sign_in_required'
    route = _posting.route_for(acct('instagram', 'assisted', browser_profile='p'))
    assert codes(route) == ['signin'] and route['blockers'][0]['fix'] == 'browser_signin'


def test_assisted_sign_in_never_checked_is_not_a_blocker(world):
    world.browser = 'unknown'
    assert _posting.route_for(acct('youtube', 'assisted', browser_profile='p'))['blockers'] == []


@pytest.mark.parametrize('capability', ['direct', 'manual', 'assisted', None])
def test_a_service_never_seen_is_post_it(world, capability):
    rec = acct('mastodon', capability)
    if capability is None:
        del rec['capability']
    assert _posting.route_for(rec) == {'mode': 'post_it', 'blockers': []}


@pytest.mark.parametrize('rec', [acct('reddit', 'none'), acct('youtube', 'none'), acct('x', preview=True)])
def test_read_only(world, rec):
    assert _posting.route_for(rec) == {'mode': 'read_only', 'blockers': []}


def test_never_raises(world, monkeypatch):
    monkeypatch.setattr(_accounts, 'publish_state', lambda *a, **k: 1 / 0)
    route = _posting.route_for(acct('x'))
    assert route['mode'] == 'post_it' and codes(route) == ['check_failed']


def test_the_workspace_account_carries_it(world):
    world.signed_in()
    out = _accounts.v1_account(acct('x'))
    assert out['posting'] == {'mode': 'automatic', 'blockers': []}
