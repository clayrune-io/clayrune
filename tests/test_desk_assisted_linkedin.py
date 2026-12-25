"""LinkedIn's fill-in route (mc/desk_assisted_linkedin.py): the composer is filled in and a person
presses Post.

Pinned:
  * Clayrune never presses "Post": refused when the route loads and again at the click, on this
    route only (Instagram's "Post" menu item still clicks);
  * a Company Page is filled in on its own admin screen, at an address built from the numeric
    page number on the account record; a profile on the feed;
  * the composer must post as this account before anything is typed or attached;
  * two readings of a control stop the run;
  * only by-hand accounts with their own browser profile get it; nothing about them is changed.

Every run here is against a fake driver. NONE of this has run against linkedin.com.
"""
from __future__ import annotations

import types

import pytest

from mc import desk as _desk
from mc import desk_accounts as _accounts
from mc import desk_assisted_instagram as ig
from mc import desk_assisted_linkedin as li
from mc import desk_assisted_post as ap
from mc import desk_assisted_youtube as yt
from mc import desk_release_stamp as _stamps
from mc.blueprints import desk_routes

BODY = 'A LinkedIn post for the MOCK run\n\nsecond paragraph'
PAGE_ID = '143770116'
PAGE_HOME = f'https://www.linkedin.com/company/{PAGE_ID}/admin/page-posts/published/'


@pytest.fixture(autouse=True)
def _fast_polls(monkeypatch):
    monkeypatch.setattr(ap, '_POLL_S', 0)
    monkeypatch.setattr(ap, 'FIND_TIMEOUT_S', 0.05)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(desk_routes, '_require_human_passcode', lambda data: None)
    uploads = tmp_path / 'uploads'
    uploads.mkdir()
    for name, size in (('a.png', 40), ('b.png', 40), ('v.mp4', 80 * 1024), ('tiny.mp4', 10),
                       ('big.png', li.IMAGE_BYTES + 1), ('clip.avi', 80 * 1024)):
        (uploads / name).write_bytes(b'0' * size)
    desk_routes.wire(load_projects_fn=lambda: [], load_project_fn=lambda pid: None,
                     store_path=tmp_path / 'desk.json', signals_path=tmp_path / 'sig.jsonl',
                     uploads_root=uploads)
    return uploads


def _page(**over):
    return {'id': 'acc-li', 'platform': 'linkedin', 'identity': 'Clayrune', 'label': 'in · Clayrune',
            'capability': 'manual', 'browser_profile': 'linked_x', 'account_kind': 'organization',
            'organization_id': PAGE_ID, **over}


def _person(**over):
    return {'id': 'acc-li', 'platform': 'linkedin', 'identity': 'Ada Lovelace', 'label': 'in · Ada Lovelace',
            'capability': 'manual', 'browser_profile': 'linked_x', 'account_kind': 'member', **over}


def _store(assets=(), *, account=None, body=BODY, state='approved'):
    account = account or _page()
    ver = {'id': 'v1', 'account_id': account['id'], 'state': state, 'body': body, 'revision': 0, 'approved': None}
    piece = {'id': 'p1', 'campaign_id': 'camp-li', 'kind': 'post', 'body': '', 'assets': list(assets),
             'versions': [ver]}
    accounts = {account['id']: account}
    ver['approved'] = _stamps.make_stamp(_stamps.shown_parts(piece, ver, accounts, fresh=True), by='human', at='now')
    s = _desk._read_store()
    s['accounts'] = accounts
    s['pieces'] = {'p1': piece}
    _desk._write_store(s)


def _asset(path, kind='image', aid=None):
    return {'id': aid or path, 'kind': kind, 'title': path, 'path': path}


class FakeLinkedIn:
    """The composer as the route sees it. `names` answers the identity reads in order (the last
    one repeats); `twice` are labels with two visible controls; `gone` labels never appear."""

    def __init__(self, names=('Clayrune',), *, signed_in=True, path=None, twice=(), gone=(), held=False,
                 boxes=1, caption_ok=True):
        self.calls, self.names = [], list(names)
        self.signed_in, self._path, self.twice, self.gone = signed_in, path, set(twice), set(gone)
        self.held, self.boxes, self.caption_ok = held, boxes, caption_ok
        self.url = ''

    def navigate(self, url): self.url = url; self.calls.append(('navigate', url))
    def wait(self, css, timeout_s): return self.signed_in or css != li.SIGNED_IN['css']
    def path(self): return self._path or '/' + self.url.split('linkedin.com/', 1)[1]
    def identity(self, css):
        self.calls.append(('identity',))
        return self.names.pop(0) if len(self.names) > 1 else self.names[0]
    def count(self, css): return self.boxes

    def locate(self, css, labels):
        if labels[0] in li._HOLDS_MEDIA:
            return {'x': 1.0, 'y': 1.0, 'label': labels[0]} if self.held else None
        if labels[0] in self.gone:
            return None
        return {'x': 1.0, 'y': 2.0, 'label': labels[0], 'count': 2 if labels[0] in self.twice else 1}

    def click_at(self, x, y): pass
    def attach(self, css, paths): self.calls.append(('attach', list(paths))); return True
    def replace_text(self, css, text): self.calls.append(('text', text)); return self.caption_ok
    def insert_text(self, css, text): raise AssertionError('the composer text is replaced, not appended')
    def present(self, css, label): self.calls.append(('present', label)); return True
    def close(self): self.calls.append(('close',))
    def signed_in_as(self, css, label): return None


def _clicks(monkeypatch):
    """The labels actually clicked, in order: the engine's own `locate` results at `click_at`."""
    clicked = []
    seen = {}
    real_locate, real_click = FakeLinkedIn.locate, FakeLinkedIn.click_at

    def locate(self, css, labels):
        hit = real_locate(self, css, labels)
        if hit:
            seen['label'] = hit['label']
        return hit

    def click_at(self, x, y):
        clicked.append(seen['label'])
        real_click(self, x, y)
    monkeypatch.setattr(FakeLinkedIn, 'locate', locate)
    monkeypatch.setattr(FakeLinkedIn, 'click_at', click_at)
    return clicked


def _run(driver):
    return ap.run(ap.approved_post('p1', 'v1'), driver)


def _refused(driver=None):
    with pytest.raises(ap.AssistedError) as e:
        post = ap.approved_post('p1', 'v1')
        if driver is not None:
            ap.run(post, driver)
    return e.value


def _nothing_typed(d):
    return not [c for c in d.calls if c[0] in ('text', 'attach')]


# ── Clayrune never presses Post ──────────────────────────────────────────────

@pytest.mark.parametrize('step', [
    {'op': 'click', 'css': 'b', 'label': 'Post'},
    {'op': 'click', 'css': 'b', 'label': ' post '},
    {'op': 'click', 'css': 'b', 'label': 'Next', 'aliases': ('Post',)},
    {'op': 'click', 'css': 'b', 'label': 'Next', 'dismiss': ('Post',)},
])
def test_clayrune_never_presses_post_a_route_that_would_does_not_load(step):
    bad = types.SimpleNamespace(**{**vars(li), 'STEPS': li.STEPS + (step,)})
    with pytest.raises(ValueError, match='final-submit'):
        ap.validate_route(bad)
    bad = types.SimpleNamespace(**{**vars(li), 'VARIANTS': (li.PAGE_STEPS + (step,),)})
    with pytest.raises(ValueError, match='final-submit'):
        ap.validate_route(bad)


@pytest.mark.parametrize('step,offer', [
    ({'op': 'click', 'css': 'b', 'label': 'Post'}, None),
    ({'op': 'click', 'css': 'b', 'label': 'Next', 'aliases': ('Post',)}, None),
    ({'op': 'click', 'css': 'b', 'label': 'Next'}, 'Post'),        # the page offers Post where Next was asked
])
def test_clayrune_never_presses_post_the_click_is_refused_at_run_time(step, offer):
    d = FakeLinkedIn()
    d.locate = lambda css, labels: {'x': 1.0, 'y': 2.0, 'label': offer or labels[0]}
    d.click_at = lambda x, y: pytest.fail('clicked')
    with pytest.raises(ap.AssistedError) as e:
        ap._click(d, step, li)
    assert e.value.code == 'final_submit_refused' and e.value.status == 403


def test_post_without_route_only_is_an_unknown_final_word_and_instagrams_post_still_loads():
    bad = types.SimpleNamespace(**{**vars(li), 'FINAL_SUBMIT': {'css': 'b', 'label': 'Post'}})
    with pytest.raises(ValueError, match='not in FINAL_SUBMIT_LABELS'):
        ap.validate_route(bad)
    assert not ap.is_final_submit('Post')
    for route in (ig, yt, li):
        ap.validate_route(route)
    assert 'Post' in [s.get('label') for s in ig.STEPS]


# ── page and profile ────────────────────────────────────────────────────────

def test_a_company_page_is_filled_in_on_its_own_admin_screen(env, monkeypatch):
    clicked = _clicks(monkeypatch)
    _store([_asset('a.png'), _asset('b.png')])
    post = ap.approved_post('p1', 'v1')
    assert post['home'] == PAGE_HOME and post['profile'] == 'linked_x'
    d = FakeLinkedIn()
    out = ap.run(post, d)
    assert d.calls[0] == ('navigate', PAGE_HOME)
    assert clicked == ['Start a post', 'Add media', 'Next']
    assert ('attach', post['media']) in d.calls and ('text', BODY) in d.calls
    assert out['ok'] and out['account_confirmed'] and out['final_button_present']
    assert 'Press Post yourself' in out['message'] and 'could not read' not in out['message']


def test_a_personal_profile_is_filled_in_on_the_feed_with_text_only(env, monkeypatch):
    clicked = _clicks(monkeypatch)
    _store(account=_person())
    d = FakeLinkedIn(names=['Ada  Lovelace'])
    out = _run(d)
    assert d.calls[0] == ('navigate', li.FEED_URL)
    assert clicked == ['Start a post'] and not [c for c in d.calls if c[0] == 'attach']
    assert out['media'] == 0 and out['account_confirmed']


def test_a_video_is_attached(env):
    _store([_asset('v.mp4', 'video')])
    d = FakeLinkedIn()
    out = _run(d)
    assert out['media'] == 1 and [c for c in d.calls if c[0] == 'attach']


def test_a_page_number_on_a_record_with_no_saved_kind_is_a_page(env):
    _store(account=_page(account_kind=None))
    assert ap.approved_post('p1', 'v1')['home'] == PAGE_HOME


@pytest.mark.parametrize('account', [
    _page(organization_id='143770116/../../feed'),
    _page(organization_id='abc'),
    _page(organization_id='1' * 21),
    _page(organization_id=''),
    _person(organization_id=PAGE_ID),
    _person(account_kind=None),
])
def test_a_record_that_does_not_say_who_to_post_as_is_refused_before_the_browser(env, account):
    _store(account=account)
    assert _refused().code == 'account_incomplete'


def test_a_derived_address_off_linkedin_is_refused(env, monkeypatch):
    monkeypatch.setattr(li, 'PAGE_STEPS', ({'op': 'navigate', 'url': 'https://evil.example/{organization_id}',
                                            'within': li.PAGE_AREA}, *li.PAGE_STEPS[1:]))
    _store()
    e = _refused()
    assert e.code == 'account_incomplete' and 'outside the network' in str(e)


def test_a_page_screen_that_sends_the_pane_elsewhere_stops(env):
    _store([_asset('a.png')])
    d = FakeLinkedIn(path=f'/company/{PAGE_ID}/')            # not an admin of the page
    e = _refused(d)
    assert e.code == 'step_failed' and e.extra['op'] == 'navigate' and _nothing_typed(d)


# ── who it posts as ─────────────────────────────────────────────────────────

@pytest.mark.parametrize('account,shown', [
    (_page(), 'Ada Lovelace'),             # a page post from a personal profile
    (_person(), 'Clayrune'),               # and the reverse
    (_page(), 'Clayrune Labs'),
])
def test_another_identity_stops_before_anything_is_typed_or_attached(env, account, shown):
    _store([_asset('a.png')], account=account)
    d = FakeLinkedIn(names=[shown])
    e = _refused(d)
    assert e.code == 'wrong_account' and shown in str(e) and 'Nothing was filled in' in str(e)
    assert _nothing_typed(d)


def test_an_identity_that_changes_after_the_files_stops_before_the_text(env):
    _store([_asset('a.png')])
    d = FakeLinkedIn(names=['Clayrune', 'Ada Lovelace'])
    e = _refused(d)
    assert e.code == 'wrong_account' and 'no text was typed' in str(e)
    assert not [c for c in d.calls if c[0] == 'text']


def test_the_name_may_be_the_accounts_label(env):
    _store(account=_page(identity='clayrune-io', label='in · Clayrune'))
    assert _run(FakeLinkedIn(names=['CLAYRUNE']))['account_confirmed']


@pytest.mark.parametrize('names', [[None], ['  '], ['Clayrune', None]])
def test_an_identity_that_cannot_be_read_is_said_so(env, names):
    _store([_asset('a.png')])
    out = _run(FakeLinkedIn(names=names))
    assert out['ok'] and out['account_confirmed'] is False
    assert 'could not read which name this will post as' in out['message']


# ── stops ───────────────────────────────────────────────────────────────────

def test_signed_out_stops_before_any_click(env, monkeypatch):
    clicked = _clicks(monkeypatch)
    _store([_asset('a.png')])
    d = FakeLinkedIn(signed_in=False, path='/authwall')
    assert _refused(d).code == 'sign_in_needed'
    assert clicked == [] and _nothing_typed(d)


@pytest.mark.parametrize('kw,op', [
    ({'gone': ['Start a post']}, 'click'),
    ({'twice': ['Start a post']}, 'click'),
    ({'gone': ['Add media', 'Add a photo']}, 'click'),
    ({'twice': ['Next']}, 'click'),
    ({'held': True}, 'absent'),
    ({'caption_ok': False}, 'caption'),
])
def test_a_step_that_cannot_be_read_one_way_stops_the_run(env, kw, op):
    _store([_asset('a.png')])
    e = _refused(FakeLinkedIn(**kw))
    assert e.code == 'step_failed' and e.extra['op'] == op
    assert e.extra['steps_done'] < e.extra['steps_total']


@pytest.mark.parametrize('media,op', [([_asset('a.png')], 'attach'), ([], 'caption')])
def test_two_file_fields_or_text_boxes_stop(env, media, op):
    _store(media)
    d = FakeLinkedIn(boxes=2)
    e = _refused(d)
    assert e.code == 'step_failed' and e.extra['op'] == op and _nothing_typed(d)


def test_a_stop_points_the_pane_at_the_pages_own_screen(env):
    _store([_asset('a.png')])
    with pytest.raises(ap.AssistedError) as e:
        ap.prepare('p1', 'v1', driver_factory=lambda profile: FakeLinkedIn(gone=['Start a post']))
    assert e.value.extra['pane'] == {'profile': 'linked_x', 'url': PAGE_HOME}


def test_prepare_uses_the_linkedin_driver(env, monkeypatch):
    from mc import desk_assisted_linkedin_pane as pane
    _store()
    d = FakeLinkedIn()
    monkeypatch.setattr(pane, 'linkedin_driver_for', lambda profile: d)
    assert ap.prepare('p1', 'v1')['ok'] and d.calls[-1] == ('close',)


# ── what LinkedIn takes ─────────────────────────────────────────────────────

@pytest.mark.parametrize('assets,body,code,says', [
    ([], 'x' * 3001, 'invalid_post', '3000 characters'),
    ([_asset('a.png'), _asset('v.mp4', 'video')], BODY, 'invalid_post', 'not both'),
    ([_asset('v.mp4', 'video', 'v1'), _asset('v.mp4', 'video', 'v2')], BODY, 'invalid_post', 'one video'),
    ([_asset('a.png', aid=str(i)) for i in range(21)], BODY, 'bad_media', 'at most 20'),
    ([_asset('big.png')], BODY, 'bad_media', '5 MB'),
    ([_asset('tiny.mp4', 'video')], BODY, 'bad_media', '75 KB'),
    ([_asset('clip.avi', 'video')], BODY, 'bad_media', 'does not take'),
    ([_asset('a.png', 'document')], BODY, 'bad_media', 'cannot take'),
])
def test_what_linkedin_does_not_take_is_refused_in_plain_words(env, assets, body, code, says):
    _store(assets, body=body)
    e = _refused()
    assert e.code == code and says in str(e)


def test_exactly_3000_characters_and_20_pictures_are_taken(env):
    _store([_asset('a.png', aid=str(i)) for i in range(20)], body='x' * 3000)
    assert len(ap.approved_post('p1', 'v1')['media']) == 20


def test_instagram_and_youtube_still_need_a_file():
    assert getattr(ig, 'NEEDS_MEDIA', True) and getattr(yt, 'NEEDS_MEDIA', True)
    assert ap.capabilities(ig) == ap.capabilities(yt) == ('assisted',)


# ── which accounts get it ───────────────────────────────────────────────────

def test_a_by_hand_account_is_filled_in_without_being_changed(env):
    _store()
    before = _desk._read_store()['accounts']['acc-li']
    out = _accounts.v1_account(before)
    assert out['fill_in'] is True and out['capability'] == 'manual' and out['posting']['mode'] == 'post_it'
    assert ap.approved_post('p1', 'v1')['account_id'] == 'acc-li'
    assert _desk._read_store()['accounts']['acc-li'] == before
    assert _desk._read_store()['pieces']['p1']['versions'][0]['state'] == 'approved'


@pytest.mark.parametrize('account', [_page(capability='direct'), _page(browser_profile=None)])
def test_a_direct_account_or_one_with_no_browser_profile_is_left_as_it_was(env, account):
    assert 'fill_in' not in _accounts.v1_account(account)


@pytest.mark.parametrize('account', [_page(capability='direct'), _page(browser_profile=None)])
def test_a_direct_account_or_one_with_no_profile_is_refused(env, account):
    _store(account=account)
    assert _refused().code == 'no_route'


def test_linkedin_is_not_an_assisted_capability_platform(env):
    assert _accounts.assisted_platforms() == ('instagram', 'youtube')
    with pytest.raises(_accounts.AccountError):
        _accounts.create_account('linkedin', 'Ada', capability='assisted')
    assert _accounts.create_account('linkedin', 'Ada')['capability'] == 'direct'
