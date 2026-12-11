"""U1: what the Desk agent can read of a project, on every surface (`mc/desk_agent_context.py`)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from mc import desk, desk_agent_context as ctx, desk_pieces
from tests.test_desk_agent_chat import HOME, _send, rig  # noqa: F401
from tests.test_desk_campaign_chat import CID, _piece, env  # noqa: F401


def _iso(days: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def _store() -> dict:
    with desk._store_lock:
        return desk._read_store(strict=True)


def test_home_payload_lists_loose_and_campaign_pieces_with_dates_accounts_and_now(rig):  # noqa: F811
    client, calls, _, _ = rig
    camp_post = _piece('Campaign post', piece_id='post-camp')
    desk_pieces.add_version('post-camp', 'ch-x', version_id='v-camp')
    desk_pieces.update_version('post-camp', 'v-camp', {'scheduled_at': _iso(3)})
    loose = desk_pieces.create_piece(None, 'post', 'Loose post', project_id='alpha', planned_at=_iso(5))
    assert _send(client, 'what is coming up?').status_code == 200
    sent = json.loads(calls[-1]['stdin_text'])
    by_id = {p['id']: p for p in sent['pieces']}
    assert {'post-camp', loose['id']} <= set(by_id)
    assert by_id[loose['id']]['campaign_id'] is None and by_id[loose['id']]['planned_at']
    ver = by_id['post-camp']['versions'][0]
    assert ver['id'] == 'v-camp' and ver['channel_id'] == 'ch-x' and ver['scheduled_at']
    assert 'ch-x' in [a['id'] for a in sent['accounts']]
    assert sent['now'] and sent['now_local'] and 'timezone' in sent
    assert [c['id'] for c in sent['campaigns']] == [CID]
    assert sent['totals']['truncated'] is False and sent['totals']['pieces'] == 2


def test_campaign_turn_also_sees_loose_posts_and_totals(env):  # noqa: F811
    client, calls, answer = env
    from tests.test_desk_campaign_chat import _reply, _say, _sent
    _piece('In campaign', piece_id='post-in')
    loose = desk_pieces.create_piece(None, 'post', 'Loose', project_id='alpha')
    answer['text'] = _reply('ok')
    assert _say(client, 'hello').status_code == 200
    sent = _sent(calls)
    assert {p['id'] for p in sent['pieces']} == {'post-in', loose['id']}
    assert sent['pieces'][0]['id'] == 'post-in'          # the open campaign's pieces rank first
    assert sent['totals']['pieces'] == 2 and sent['now_local']


def test_size_stays_under_budget_at_500_pieces_and_says_it_was_cut(rig):  # noqa: F811
    rig  # fixture side effects: campaign, accounts, project
    with desk._store_lock:
        store = desk._read_store(strict=True)
        for i in range(500):
            store['pieces'][f'bulk-{i}'] = {
                'id': f'bulk-{i}', 'campaign_id': None, 'project_id': 'alpha', 'kind': 'post',
                'title': f'Post number {i} ' + 'x' * 100, 'body': 'b' * 400, 'assets': [], 'claims': [],
                'draft_status': None, 'created_at': _iso(-i), 'updated_at': _iso(-i),
                'versions': [{'id': f'bv-{i}', 'account_id': 'ch-x', 'state': 'drafting', 'body': 'v' * 400,
                              'scheduled_at': _iso(i + 1)}]}
        desk._write_store(store)
    out = ctx.build(_store(), 'alpha')
    assert len(json.dumps(out).encode()) <= ctx.BUDGET_BYTES
    assert out['totals']['truncated'] is True and out['totals']['pieces'] == 500
    assert 0 < out['totals']['pieces_shown'] < 500 == out['totals']['pieces']
    assert len(out['pieces']) == out['totals']['pieces_shown']


def test_needs_attention_and_upcoming_rank_first_and_focus_is_never_dropped(rig):  # noqa: F811
    rig
    with desk._store_lock:
        store = desk._read_store(strict=True)
        for i, state in enumerate(['drafting', 'failed', 'drafting']):
            store['pieces'][f'r-{i}'] = {
                'id': f'r-{i}', 'campaign_id': None, 'project_id': 'alpha', 'kind': 'post', 'title': f'R{i}',
                'body': '', 'assets': [], 'claims': [], 'draft_status': None,
                'created_at': _iso(-1), 'updated_at': _iso(-1 - i),
                'versions': [{'id': f'rv-{i}', 'account_id': 'ch-x', 'state': state,
                              'scheduled_at': _iso(2) if i == 2 else None, 'body': 't'}]}
        desk._write_store(store)
    out = ctx.build(_store(), 'alpha')
    assert [p['id'] for p in out['pieces']] == ['r-1', 'r-2', 'r-0']          # failed, then upcoming, then the rest
    out = ctx.build(_store(), 'alpha', focus_id='r-0', budget=300)
    assert out['pieces'][0]['id'] == 'r-0' and out['pieces'][0]['selected'] is True


def test_focused_piece_carries_full_text_the_rest_an_excerpt(rig):  # noqa: F811
    rig
    long = 'w' * 1000
    a = desk_pieces.create_piece(None, 'post', 'A', project_id='alpha', body=long)
    b = desk_pieces.create_piece(None, 'post', 'B', project_id='alpha', body=long)
    out = ctx.build(_store(), 'alpha', focus_id=a['id'])
    rows = {p['id']: p for p in out['pieces']}
    assert len(rows[a['id']]['body']) == 1000 and len(rows[b['id']]['body']) == ctx.BODY_EXCERPT


def test_nothing_from_outside_the_desk_store_is_in_the_payload(rig):  # noqa: F811
    rig
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store['engagement'] = {'e1': {'id': 'e1', 'text': 'INBOX-MARKER please reply'}}
        store['signals'] = [{'id': 's1', 'title': 'SIGNAL-MARKER'}]
        desk._write_store(store)
    text = json.dumps(ctx.build(_store(), 'alpha'))
    assert 'INBOX-MARKER' not in text and 'SIGNAL-MARKER' not in text


def test_an_archived_post_open_on_screen_is_still_shown(rig):  # noqa: F811
    rig
    p = desk_pieces.create_piece(None, 'post', 'Archived one', project_id='alpha')
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store['pieces'][p['id']]['archive'] = {'at': _iso(-1), 'versions': {}}
        desk._write_store(store)
    assert p['id'] not in [r['id'] for r in ctx.build(_store(), 'alpha')['pieces']]
    assert ctx.build(_store(), 'alpha', focus_id=p['id'])['pieces'][0]['id'] == p['id']


def test_other_projects_pieces_are_not_listed(rig):  # noqa: F811
    rig
    mine = desk_pieces.create_piece(None, 'post', 'Mine', project_id='alpha')
    other = desk_pieces.create_piece(None, 'post', 'Theirs', project_id='beta')
    ids = [p['id'] for p in ctx.build(_store(), 'alpha')['pieces']]
    assert mine['id'] in ids and other['id'] not in ids


@pytest.mark.parametrize('surface', ['home', 'calendar', 'connections', 'library'])
def test_every_campaignless_surface_gets_the_same_sections(rig, surface):  # noqa: F811
    client, calls, _, _ = rig
    assert _send(client, 'hi', place={'surface': surface}).status_code == 200
    sent = json.loads(calls[-1]['stdin_text'])
    assert {'now', 'now_local', 'accounts', 'campaigns', 'pieces', 'totals', 'conversation', 'message'} <= set(sent)


def test_library_lists_newest_files_and_never_waits_on_the_store_lock(rig):  # noqa: F811
    """The context is built while the Desk store lock is held (a plain Lock), so reading
    the library through `desk_pieces.materials()` hung every turn; it must not."""
    import threading
    from pathlib import Path
    root = Path(desk_pieces.UPLOADS_ROOT)
    shelf = root.joinpath(*desk_pieces.LIBRARY_ROOT, 'image', 'Uploads')
    shelf.mkdir(parents=True)
    (shelf / 'cat.png').write_bytes(b'x')
    skip = root.joinpath(*desk_pieces.LIBRARY_ROOT, 'image', desk_pieces.STORYBOARD_FOLDER)
    skip.mkdir(parents=True)
    (skip / 'scene.png').write_bytes(b'x')
    out: dict = {}

    def run():
        with desk._store_lock:
            out['ctx'] = ctx.build(desk._read_store(strict=True), 'alpha')

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive(), 'build() hung under the store lock'
    paths = [f['path'] for f in out['ctx']['library']]
    assert any(p.endswith('Uploads/cat.png') for p in paths)
    assert not any('scene.png' in p for p in paths)
    assert out['ctx']['library'][0]['kind'] == 'image'
