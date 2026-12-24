"""Social approvals queue (project_routes.py) — Phase 1.

Store shape mirrors the backlog: a `social_queue` list on the project dict,
persisted through the same load_project/save_project pair (per CLAUDE.md's
DATA_DIR rule, this is a field on the project record, NOT a second sidecar
file — the plan this ships from called for a standalone
`data/social_queue.json`, which would have needed a new
EXCLUDED_SIDECAR_SUFFIXES entry for no benefit over reusing the existing
pattern).

Phase 1 stops at "approved" — there is no /post route and nothing here makes
an outbound network call. The one piece of real logic is the attribution
guard: approve() must refuse an `originated: true` draft whose body is
missing the exact line AGENT_RULES.md requires, and must allow it once the
line is present. Fixture mirrors tests/test_backlog_links.py.
"""
import sys
import threading
import types
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

ATTRIBUTION_LINE = 'Written by me - Edited by Claude'


HUMAN = {'Origin': 'http://localhost:5199'}  # a person at the dashboard; an agent's curl sends none


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import server  # noqa: F401  (registers the blueprint on first import)
    from mc.blueprints import local_auth as la
    from mc.blueprints import project_routes as pr

    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    data_dir = tmp_path / 'projects'
    data_dir.mkdir()
    uploads = tmp_path / 'uploads'
    uploads.mkdir()
    monkeypatch.setattr(pr, 'DATA_DIR', data_dir)
    monkeypatch.setattr(pr, '_DATA_ROOT', tmp_path)
    monkeypatch.setattr(pr, 'UPLOADS_DIR', uploads)
    monkeypatch.setattr(pr, 'PROJECTS_BASE', tmp_path)
    monkeypatch.setattr(pr, 'get_manager',
                        lambda pid: types.SimpleNamespace(lock=threading.Lock()))

    server.app.config['TESTING'] = True
    c = server.app.test_client()
    c.data_dir = data_dir
    return c


def _make_project(client, pid='proj1'):
    (client.data_dir / f'{pid}.json').write_text('{"id": "%s", "name": "Proj 1"}' % pid,
                                                   encoding='utf-8')


def _release(client, item_id):
    listed = next(i for i in client.get('/api/project/proj1/social/queue').get_json() if i['id'] == item_id)
    return client.post(f'/api/project/proj1/social/queue/{item_id}/approve',
                       json={'digest': listed['release_digest']}, headers=HUMAN)


def test_queue_starts_empty(client):
    _make_project(client)
    res = client.get('/api/project/proj1/social/queue')
    assert res.status_code == 200
    assert res.get_json() == []


def test_post_creates_pending_draft(client):
    _make_project(client)
    res = client.post('/api/project/proj1/social/queue', json={
        'platform': 'discord', 'body': 'hello world', 'originated': True,
    })
    assert res.status_code == 200
    item = res.get_json()['item']
    assert item['status'] == 'pending'
    assert item['platform'] == 'discord'
    assert item['originated'] is True
    assert item['id']

    listing = client.get('/api/project/proj1/social/queue').get_json()
    assert len(listing) == 1
    assert listing[0]['id'] == item['id']


def test_post_requires_body(client):
    _make_project(client)
    res = client.post('/api/project/proj1/social/queue', json={'platform': 'discord'})
    assert res.status_code == 400


def test_patch_edits_body(client):
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'discord', 'body': 'draft one'}).get_json()['item']
    res = client.patch(f"/api/project/proj1/social/queue/{item['id']}", json={'body': 'draft two'})
    assert res.status_code == 200
    assert res.get_json()['item']['body'] == 'draft two'


def test_new_draft_starts_unedited(client):
    """The Queue's soft-lock (UI brief §3) reads this — Release must dim until
    the human has actually touched the body at least once."""
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'x', 'body': 'draft one'}).get_json()['item']
    assert item['edited'] is False
    assert item['edit_count'] == 0
    assert item['edited_lines'] == 0


def test_patch_with_a_real_body_change_marks_the_item_edited(client):
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'x', 'body': 'Shipped the thing. It works well.'}).get_json()['item']
    res = client.patch(f"/api/project/proj1/social/queue/{item['id']}",
                       json={'body': 'Shipped the thing.'})
    updated = res.get_json()['item']
    assert updated['edited'] is True
    assert updated['edit_count'] == 1
    assert updated['edited_lines'] >= 1

    # A second real edit accumulates rather than resetting.
    res2 = client.patch(f"/api/project/proj1/social/queue/{item['id']}",
                        json={'body': 'Shipped the thing today.'})
    updated2 = res2.get_json()['item']
    assert updated2['edit_count'] == 2


def test_patch_with_no_actual_change_does_not_mark_edited(client):
    """Saving the body back unchanged (e.g. a blur with no keystrokes) must not
    unlock Release — that would make the soft-lock meaningless."""
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'x', 'body': 'draft one'}).get_json()['item']
    res = client.patch(f"/api/project/proj1/social/queue/{item['id']}", json={'body': 'draft one'})
    assert res.get_json()['item']['edited'] is False


def test_approve_records_released_unedited_when_never_touched(client):
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue', json={
        'platform': 'x', 'body': 'Shipped the thing.', 'originated': False,
    }).get_json()['item']
    res = _release(client, item['id'])
    assert res.status_code == 200
    assert res.get_json()['item']['released_unedited'] is True


def test_approve_does_not_flag_released_unedited_after_a_real_edit(client):
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue', json={
        'platform': 'x', 'body': 'Shipped the thing.', 'originated': False,
    }).get_json()['item']
    client.patch(f"/api/project/proj1/social/queue/{item['id']}",
                json={'body': 'Shipped the thing today.'})
    res = _release(client, item['id'])
    assert res.status_code == 200
    assert res.get_json()['item']['released_unedited'] is False


def test_attribution_guard_blocks_then_allows(client):
    """The finding this ticket exists to prove: an originated draft missing the
    attribution line is refused on approve, and the SAME item is approved once
    the line is added — the guard checks the current body, not a cached copy.
    """
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue', json={
        'platform': 'linkedin', 'body': 'Shipped a new feature today.', 'originated': True,
    }).get_json()['item']

    blocked = _release(client, item['id'])
    assert blocked.status_code == 400
    assert ATTRIBUTION_LINE in blocked.get_json()['error']
    # Refusal must not have flipped the status.
    still_pending = client.get('/api/project/proj1/social/queue').get_json()[0]
    assert still_pending['status'] == 'pending'

    client.patch(f"/api/project/proj1/social/queue/{item['id']}",
                 json={'body': f"Shipped a new feature today.\n\n{ATTRIBUTION_LINE}"})

    allowed = _release(client, item['id'])
    assert allowed.status_code == 200
    assert allowed.get_json()['item']['status'] == 'approved'
    assert allowed.get_json()['item']['decided_at']


def test_attribution_guard_exempts_replies(client):
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue', json={
        'platform': 'reddit', 'body': 'Thanks for the feedback!', 'originated': False,
    }).get_json()['item']
    res = _release(client, item['id'])
    assert res.status_code == 200
    assert res.get_json()['item']['status'] == 'approved'


def test_reject_takes_note_and_pushes_back(client):
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'discord', 'body': 'draft', 'originated': False}).get_json()['item']
    res = client.post(f"/api/project/proj1/social/queue/{item['id']}/reject",
                       json={'note': 'wrong tone, try again'})
    assert res.status_code == 200
    updated = res.get_json()['item']
    assert updated['status'] == 'needs_changes'
    assert updated['note'] == 'wrong tone, try again'
    assert updated['decided_at']


def test_reject_with_empty_note_is_refused_and_status_unchanged(client):
    """The bug Ron hit live on mission_control queue item 9b8bb91e: pushing
    back with note: '' tells the writer "wrong" and nothing else. The server
    must refuse it, not just the UI — and the item must not move to
    needs_changes when refused.
    """
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'discord', 'body': 'draft', 'originated': False}).get_json()['item']

    res = client.post(f"/api/project/proj1/social/queue/{item['id']}/reject", json={'note': ''})
    assert res.status_code == 400

    res_missing = client.post(f"/api/project/proj1/social/queue/{item['id']}/reject", json={})
    assert res_missing.status_code == 400

    res_whitespace = client.post(f"/api/project/proj1/social/queue/{item['id']}/reject", json={'note': '   '})
    assert res_whitespace.status_code == 400

    still_pending = client.get('/api/project/proj1/social/queue').get_json()[0]
    assert still_pending['status'] == 'pending'
    assert still_pending.get('note', '') == ''


def test_needs_changes_item_can_be_restored_to_pending(client):
    """A pushed-back draft must not become unrecoverable: PATCH status back
    to pending is the same route Ron used by hand to recover 9b8bb91e.
    """
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'discord', 'body': 'draft', 'originated': False}).get_json()['item']
    client.post(f"/api/project/proj1/social/queue/{item['id']}/reject", json={'note': 'try again'})

    res = client.patch(f"/api/project/proj1/social/queue/{item['id']}", json={'status': 'pending'})
    assert res.status_code == 200
    assert res.get_json()['item']['status'] == 'pending'

    listing = client.get('/api/project/proj1/social/queue').get_json()
    assert listing[0]['status'] == 'pending'


# ── media (visual) validation ────────────────────────────────────────────────
# The `media` field has existed since Phase 1 (project_routes.py:1265/1328) but
# nothing ever validated it, so a bad path would sit on a draft and only show
# itself as a broken image when a human finally opened it. These pin the
# write-time check against the same allowlist /api/serve-file renders from.

def test_post_refuses_a_media_path_outside_the_allowlist(client):
    _make_project(client)
    outside = client.data_dir.parent / 'outside.png'
    outside.write_bytes(b'\x89PNG')
    res = client.post('/api/project/proj1/social/queue', json={
        'platform': 'x', 'body': 'draft', 'media': [str(outside)],
    })
    assert res.status_code == 400
    assert 'media path not allowed' in res.get_json()['error']
    assert client.get('/api/project/proj1/social/queue').get_json() == []


def test_post_and_patch_round_trip_a_valid_media_path(client):
    _make_project(client)
    media_dir = client.data_dir.parent / 'data' / 'media'
    media_dir.mkdir(parents=True)
    shot = media_dir / 'shot.png'
    shot.write_bytes(b'\x89PNG')

    item = client.post('/api/project/proj1/social/queue', json={
        'platform': 'x', 'body': 'draft', 'media': [str(shot)],
    }).get_json()['item']
    assert item['media'] == [str(shot)]

    shot2 = media_dir / 'shot2.png'
    shot2.write_bytes(b'\x89PNG')
    res = client.patch(f"/api/project/proj1/social/queue/{item['id']}",
                       json={'media': [str(shot2)]})
    assert res.status_code == 200
    assert res.get_json()['item']['media'] == [str(shot2)]


def test_patch_refuses_a_media_path_outside_the_allowlist(client):
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'x', 'body': 'draft'}).get_json()['item']
    outside = client.data_dir.parent / 'outside.png'
    outside.write_bytes(b'\x89PNG')
    res = client.patch(f"/api/project/proj1/social/queue/{item['id']}",
                       json={'media': [str(outside)]})
    assert res.status_code == 400
    still = client.get('/api/project/proj1/social/queue').get_json()[0]
    assert still['media'] == []


def test_no_post_endpoint_exists(client):
    """Phase 1 scope guard: there must be nothing outbound to call."""
    _make_project(client)
    item = client.post('/api/project/proj1/social/queue',
                        json={'platform': 'discord', 'body': 'draft', 'originated': False}).get_json()['item']
    res = client.post(f"/api/project/proj1/social/queue/{item['id']}/post")
    assert res.status_code == 404
