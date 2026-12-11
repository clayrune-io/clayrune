"""U0a: removing an unused draft version (undo of 'attach an account')."""
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mc import desk, desk_pieces as pieces, desk_version_discard as discard
from mc.blueprints import desk_routes


@pytest.fixture
def env(tmp_path):
    uploads = tmp_path / 'uploads'; uploads.mkdir()
    desk_routes.wire(load_projects_fn=lambda: [], store_path=tmp_path / 'desk.json',
                     signals_path=tmp_path / 'signals.jsonl', uploads_root=uploads)
    desk.create_campaign('Test', 'Thesis', campaign_id='camp-a', project_id='alpha')
    desk.upsert_presence('alpha', {'accounts': [
        {'channel_id': 'ch-a', 'platform': 'blog', 'identity': 'A'},
        {'channel_id': 'ch-b', 'platform': 'blog', 'identity': 'B'}]})


def _post():
    p = pieces.create_piece('camp-a', 'post', 'Post')
    pieces.add_version(p['id'], 'ch-a', version_id='v1', body='text')
    return p['id']


def test_discard_removes_a_fresh_draft_version(env):
    pid = _post()
    out = discard.discard_version(pid, 'v1')
    assert out['versions'] == []
    assert pieces.get_stored_piece(pid)['versions'] == []


@pytest.mark.parametrize('state', ['needs_review', 'approved', 'scheduled', 'submitted', 'skipped', 'held'])
def test_discard_refuses_a_version_that_moved_on(env, state):
    pid = _post()
    with desk._store_lock:
        store = desk._read_store(); store['pieces'][pid]['versions'][0]['state'] = state; desk._write_store(store)
    with pytest.raises(pieces.PieceError) as e:
        discard.discard_version(pid, 'v1')
    assert e.value.status == 409
    assert len(pieces.get_stored_piece(pid)['versions']) == 1


def test_discard_refuses_when_account_changed(env):
    pid = _post()
    pieces.update_version(pid, 'v1', {'account_id': 'ch-b'})
    with pytest.raises(pieces.PieceError) as e:
        discard.discard_version(pid, 'v1', expect_account='ch-a')
    assert e.value.status == 409


def test_discard_refuses_an_approval_stamp_even_in_draft_state(env):
    pid = _post()
    with desk._store_lock:
        store = desk._read_store(); store['pieces'][pid]['versions'][0]['approved'] = {'by': 'human'}; desk._write_store(store)
    with pytest.raises(pieces.PieceError):
        discard.discard_version(pid, 'v1')


def test_unknown_version_is_404(env):
    pid = _post()
    with pytest.raises(pieces.PieceError) as e:
        discard.discard_version(pid, 'nope')
    assert e.value.status == 404
