"""A LinkedIn Company Page can be posted BY HAND while LinkedIn's API review is pending.

Pinned:

  * an organization-kind LinkedIn account moves `direct` <-> `manual` through the capability
    PATCH, and only that pair: a personal (member) LinkedIn account, X, a blog, and an
    Instagram/YouTube account are all refused, and so is every other value on the Page;
  * the PATCH is human-only and retypes the passcode (the same gate as none <-> assisted):
    an unattended caller gets 403 for either direction, the passcode is never even asked,
    and the account is unchanged;
  * `manual` publishes as ready; back on `direct` it is NOT ready and names the pending review;
  * a manual Company Page is approved as a task for a person: neither the Approve click nor
    the background tick ever calls `desk_publish.publish`.
"""
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask import Flask

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import desk as _desk  # noqa: E402
from mc import desk_accounts as _accounts  # noqa: E402
from mc import desk_pieces as _pieces  # noqa: E402
from mc import desk_publish as _publish  # noqa: E402
from mc import desk_tick as _tick  # noqa: E402
from mc.blueprints import desk_routes  # noqa: E402
from tests.desk_legacy_account import make_legacy  # noqa: E402

PROJECTS = [{'id': 'alpha', 'name': 'Alpha'}]
CID = 'camp-a'
NOW = datetime.now(timezone.utc)


@pytest.fixture
def world(tmp_path, monkeypatch):
    caller = {'unattended': False}
    passcodes = []
    published = []
    monkeypatch.setattr(desk_routes, 'is_unattended_caller', lambda: caller['unattended'])
    monkeypatch.setattr(desk_routes, '_require_human_passcode',
                        lambda data: passcodes.append(data.get('passcode')) or None)

    def no_publish(*a, **k):
        published.append((a, k))
        raise AssertionError('a manual LinkedIn version reached desk_publish.publish')
    monkeypatch.setattr(_publish, 'publish', no_publish)
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **k: (_ for _ in ()).throw(AssertionError('network')))
    app = Flask(__name__)
    app.config['TESTING'] = True
    desk_routes.wire(load_projects_fn=lambda: PROJECTS,
                     load_project_fn=lambda pid: next((p for p in PROJECTS if p['id'] == pid), None),
                     store_path=tmp_path / 'desk.json', signals_path=tmp_path / 'sig.jsonl',
                     uploads_root=tmp_path)
    app.register_blueprint(desk_routes.bp)
    return types.SimpleNamespace(client=app.test_client(), caller=caller, passcodes=passcodes, published=published)


def _page(account_id='ch-li', kind='organization'):
    return _accounts.create_account('linkedin', f'Page {account_id}', account_id=account_id, account_kind=kind)


def _patch(w, account_id, capability):
    return w.client.patch(f'/api/desk/accounts/{account_id}', json={'capability': capability, 'passcode': '1234'})


def _cap(account_id):
    return _accounts.get_account(account_id)['capability']


# -- the allowed pair ------------------------------------------------------------------------

def test_a_company_page_moves_to_manual_and_back(world):
    acc = _page()
    assert acc['capability'] == 'direct' and acc['account_kind'] == 'organization'
    assert acc['publish']['ready'] is False and 'review pending' in acc['publish']['reason']
    assert acc['connected'] is False
    r = _patch(world, 'ch-li', 'manual')
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['capability'] == 'manual' and body['connected'] is True
    assert body['publish']['ready'] is True and body['publish']['reason'] is None
    assert world.passcodes == ['1234']
    assert _cap('ch-li') == 'manual'
    back = _patch(world, 'ch-li', 'direct')
    assert back.status_code == 200 and back.get_json()['capability'] == 'direct'
    assert back.get_json()['connected'] is False and 'review pending' in back.get_json()['publish']['reason']
    assert world.passcodes == ['1234', '1234']


# -- refused ---------------------------------------------------------------------------------

def test_a_personal_linkedin_account_cannot_be_posted_by_hand(world):
    _page('ch-me', kind='member')
    r = _patch(world, 'ch-me', 'manual')
    assert r.status_code == 400 and 'Company Page' in r.get_json()['error']
    assert _cap('ch-me') == 'direct'


@pytest.mark.parametrize('platform,start,ask', [
    ('x', 'direct', 'manual'),
    ('blog', 'manual', 'direct'),
    ('instagram', 'assisted', 'manual'),
    ('youtube', 'assisted', 'direct'),
    ('tiktok', 'none', 'manual'),
])
def test_other_platforms_cannot_use_the_pair(world, platform, start, ask):
    _accounts.create_account(platform, 'a', account_id='ch-a')
    assert _cap('ch-a') == start
    r = _patch(world, 'ch-a', ask)
    assert r.status_code == 400
    assert _cap('ch-a') == start


@pytest.mark.parametrize('ask', ['assisted', 'none', 'nope'])
def test_a_company_page_takes_no_other_capability(world, ask):
    _page()
    assert _patch(world, 'ch-li', ask).status_code == 400
    assert _cap('ch-li') == 'direct'


@pytest.mark.parametrize('ask', ['manual', 'direct'])
def test_an_unattended_caller_cannot_move_it_either_way(world, ask):
    _page()
    if ask == 'direct':
        assert _patch(world, 'ch-li', 'manual').status_code == 200      # a human moved it first
        world.passcodes.clear()
    start = _cap('ch-li')
    world.caller['unattended'] = True
    r = world.client.patch('/api/desk/accounts/ch-li', json={'capability': ask, 'passcode': '1234'})
    assert r.status_code == 403
    assert _cap('ch-li') == start and world.passcodes == []


def test_a_read_never_changes_it(world):
    _page()
    for _ in range(3):
        world.client.get('/api/desk/accounts')
    assert _cap('ch-li') == 'direct'


# -- a manual Company Page is a task, never a send --------------------------------------------

def _campaign(w, accounts):
    plan = {'brief': 'b', 'title': 'T', 'accounts': list(accounts), 'cadence': {'per_week': 5},
            'end': {'post_cap': 10}}
    r = w.client.post('/api/desk/campaigns?shape=v1', json={
        'id': CID, 'state': 'draft', 'projectId': 'alpha', 'rules': {},
        'map': {'stop': 'what', 'done': []}, 'plan': plan,
        'how': {'budget': {'source': 'own', 'amount': 5}}})
    assert r.status_code == 201, r.get_json()
    _desk.start_campaign(CID, today=NOW.date().isoformat())


def _stored(piece, vid):
    with _desk._store_lock:
        p = _desk._read_store()['pieces'][piece]
    return next(v for v in p['versions'] if v['id'] == vid)


def test_a_manual_company_page_version_is_a_task_and_is_never_published(world):
    _page()
    assert _patch(world, 'ch-li', 'manual').status_code == 200
    make_legacy('ch-li')
    _campaign(world, ['ch-li'])
    _pieces.create_piece(CID, 'post', 'A post', piece_id='p1')
    _pieces.add_version('p1', 'ch-li', body='Hello LinkedIn', version_id='v1')
    _pieces.update_version('p1', 'v1', {'state': 'needs_review'})
    _tick.approve_and_send('p1', 'v1', now=NOW)
    v = _stored('p1', 'v1')
    assert v['state'] == 'approved' and v['manual']['copy_text'] == 'Hello LinkedIn'
    assert v.get('receipt') is None
    for _ in range(3):
        out = _tick.run_once(now=NOW + timedelta(minutes=5))
        assert out['sent'] == [] and out['failed'] == [] and out['errors'] == []
    assert _stored('p1', 'v1')['state'] == 'approved'
    assert world.published == []
