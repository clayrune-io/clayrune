"""U2: every Desk agent action, its refusals and its Undo (`mc/desk_agent_act/`)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from mc import desk, desk_pieces as pieces
from mc.desk_agent_act import base, journal, registry, runner, undo
from tests.test_desk_campaign_chat import CID, _piece, env  # noqa: F401


def _iso(days: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def _stored(pid):
    with desk._store_lock:
        return desk._read_store()['pieces'][pid]


def _ctx(*piece_ids, library=(), place=None):
    payload = {'pieces': [{'id': p} for p in piece_ids], 'accounts': [{'id': 'ch-x'}, {'id': 'ch-blog'}],
               'campaigns': [{'id': CID}], 'library': [{'path': p} for p in library]}
    return base.Ctx.from_payload('alpha', place or {'surface': 'home'}, payload)


def _go(ctx, *acts):
    rec = runner.run(list(acts), ctx)
    return rec['items'] if rec else []


def _undo(ctx, item, items=None):
    """The verb's own inverse, or (with the turn's receipts) the whole undo."""
    if items is None:
        registry.get(item['verb']).undo(ctx, item)
    else:
        undo.run(ctx, items, item['id'])


def _approve(pid, vid):
    """What a person's approval leaves behind, written straight into the store."""
    with desk._store_lock:
        store = desk._read_store()
        ver = next(v for v in store['pieces'][pid]['versions'] if v['id'] == vid)
        ver['state'] = 'approved'
        desk._write_store(store)


@pytest.fixture
def post(env):  # noqa: F811
    _piece('Launch', piece_id='p1', body='old text')
    pieces.add_version('p1', 'ch-x', version_id='v1')
    return 'p1'


# -- text, title, time, state ---------------------------------------------------------

def test_set_text_on_the_post_and_on_one_version_then_undo(post):
    ctx = _ctx('p1')
    shared, own = _go(ctx, {'verb': 'set_text', 'piece_id': 'p1', 'value': 'new shared'},
                      {'verb': 'set_text', 'piece_id': 'p1', 'version_id': 'v1', 'value': 'own text'})
    assert shared['status'] == own['status'] == 'applied'
    assert shared['before'] == {'text': 'old text'} and shared['after'] == {'text': 'new shared'}
    assert _stored('p1')['body'] == 'new shared' and _stored('p1')['versions'][0]['body'] == 'own text'
    _undo(ctx, own)
    _undo(ctx, shared)
    assert _stored('p1')['body'] == 'old text' and _stored('p1')['versions'][0]['body'] == ''


def test_undo_says_409_when_the_text_changed_since(post):
    ctx = _ctx('p1')
    [item] = _go(ctx, {'verb': 'set_text', 'piece_id': 'p1', 'value': 'by the agent'})
    pieces.update_piece('p1', {'body': 'by the person'}, person=True)
    with pytest.raises(pieces.PieceError) as e:
        _undo(ctx, item)
    assert e.value.status == 409 and _stored('p1')['body'] == 'by the person'


@pytest.mark.parametrize('act', [
    {'verb': 'set_text', 'value': 'x'}, {'verb': 'set_title', 'value': 'x'},
    {'verb': 'set_time', 'at': _iso(2)}, {'verb': 'set_state', 'version_id': 'v1', 'state': 'planned'},
    {'verb': 'attach_account', 'account_id': 'ch-x'}])
def test_an_approved_post_is_refused_and_left_alone(post, act):
    _approve('p1', 'v1')
    before = _stored('p1')
    [item] = _go(_ctx('p1'), {'piece_id': 'p1', **act})
    assert item['status'] == 'failed' and 'approved or scheduled' in item['note']
    assert _stored('p1') == before


def test_a_sent_post_is_refused(post):
    with desk._store_lock:
        store = desk._read_store()
        store['pieces']['p1']['versions'][0]['state'] = 'submitted'
        desk._write_store(store)
    [item] = _go(_ctx('p1'), {'verb': 'set_title', 'piece_id': 'p1', 'value': 'x'})
    assert item['status'] == 'failed' and 'sent' in item['note']


def test_the_post_open_in_the_composer_is_not_written_but_another_is(post):
    _piece('Other', piece_id='p2')
    ctx = _ctx('p1', 'p2', place={'surface': 'composer', 'piece_id': 'p1'})
    a, b, c = _go(ctx, {'verb': 'set_text', 'piece_id': 'p1', 'value': 'x'},
                  {'verb': 'set_time', 'piece_id': 'p1', 'at': _iso(1)},
                  {'verb': 'set_text', 'piece_id': 'p2', 'value': 'y'})
    assert (a['status'], b['status'], c['status']) == ('failed', 'failed', 'applied')
    assert 'open in the editor' in a['note'] and _stored('p1')['body'] == 'old text'


def test_set_title_then_undo(post):
    ctx = _ctx('p1')
    [item] = _go(ctx, {'verb': 'set_title', 'piece_id': 'p1', 'value': 'Renamed'})
    assert _stored('p1')['title'] == 'Renamed'
    _undo(ctx, item)
    assert _stored('p1')['title'] == 'Launch'


def test_set_time_future_only_for_the_post_and_a_version_then_undo(post):
    ctx = _ctx('p1')
    at = _iso(2)
    planned, sent_at, past = _go(ctx, {'verb': 'set_time', 'piece_id': 'p1', 'at': at},
                                 {'verb': 'set_time', 'piece_id': 'p1', 'version_id': 'v1', 'at': at},
                                 {'verb': 'set_time', 'piece_id': 'p1', 'at': _iso(-1)})
    assert past['status'] == 'failed' and 'past' in past['note']
    assert _stored('p1')['planned_at'] == at and _stored('p1')['versions'][0]['scheduled_at'] == at
    _undo(ctx, sent_at)
    _undo(ctx, planned)
    assert not _stored('p1').get('planned_at') and not _stored('p1')['versions'][0]['scheduled_at']


def test_a_time_without_an_offset_is_refused(post):
    [item] = _go(_ctx('p1'), {'verb': 'set_time', 'piece_id': 'p1', 'at': '2099-01-01T09:00:00'})
    assert item['status'] == 'failed' and 'offset' in item['note']


def test_set_state_moves_only_between_draft_and_planned(post):
    ctx = _ctx('p1')
    ok, review, skipped = _go(ctx, {'verb': 'set_state', 'piece_id': 'p1', 'version_id': 'v1', 'state': 'planned'},
                              {'verb': 'set_state', 'piece_id': 'p1', 'version_id': 'v1', 'state': 'needs_review'},
                              {'verb': 'set_state', 'piece_id': 'p1', 'version_id': 'v1', 'state': 'skipped'})
    assert ok['status'] == 'applied' and review['status'] == skipped['status'] == 'failed'
    assert _stored('p1')['versions'][0]['state'] == 'planned' and not _stored('p1').get('draft_status')
    _undo(ctx, ok)
    assert _stored('p1')['versions'][0]['state'] == 'drafting'


def test_a_version_already_in_review_is_not_moved(post):
    with desk._store_lock:
        store = desk._read_store()
        store['pieces']['p1']['versions'][0]['state'] = 'needs_review'
        desk._write_store(store)
    [item] = _go(_ctx('p1'), {'verb': 'set_state', 'piece_id': 'p1', 'version_id': 'v1', 'state': 'drafting'})
    assert item['status'] == 'failed' and _stored('p1')['versions'][0]['state'] == 'needs_review'


# -- making things ---------------------------------------------------------------------

def test_create_piece_loose_and_in_a_campaign_then_undo(env):  # noqa: F811
    ctx = _ctx()
    loose, in_camp = _go(ctx, {'verb': 'create_piece', 'kind': 'post', 'title': 'Loose one', 'as': 'n1'},
                         {'verb': 'create_piece', 'kind': 'post', 'title': 'Camp one', 'campaign_id': CID,
                          'body': 'hello', 'planned_at': _iso(3)})
    a, b = loose['target']['piece_id'], in_camp['target']['piece_id']
    assert _stored(a)['campaign_id'] is None and _stored(a)['project_id'] == 'alpha'
    assert _stored(b)['campaign_id'] == CID and _stored(b)['body'] == 'hello' and _stored(b)['planned_at']
    assert ctx.alias['n1'] == a and a in ctx.pieces
    _undo(ctx, loose)
    _undo(ctx, in_camp)
    with desk._store_lock:
        assert a not in desk._read_store()['pieces'] and b not in desk._read_store()['pieces']


def test_a_piece_made_this_turn_can_be_filled_in_by_name(env):  # noqa: F811
    ctx = _ctx()
    made, acct, text = _go(ctx, {'verb': 'create_piece', 'kind': 'post', 'title': 'Friday', 'campaign_id': CID, 'as': 'fri'},
                           {'verb': 'attach_account', 'piece_id': 'fri', 'account_id': 'ch-x', 'as': 'fri-x'},
                           {'verb': 'set_text', 'piece_id': 'fri', 'version_id': 'fri-x', 'value': 'Hi Friday'})
    assert [i['status'] for i in (made, acct, text)] == ['applied'] * 3
    ver = _stored(made['target']['piece_id'])['versions'][0]
    assert ver['account_id'] == 'ch-x' and ver['body'] == 'Hi Friday'


def test_undoing_a_create_after_a_later_change_is_refused(env):  # noqa: F811
    ctx = _ctx()
    items = _go(ctx, {'verb': 'create_piece', 'kind': 'post', 'title': 'T', 'as': 'n'},
                {'verb': 'set_title', 'piece_id': 'n', 'value': 'T2'})
    made, titled = items
    with pytest.raises(pieces.PieceError) as e:
        _undo(ctx, made, items)
    assert e.value.status == 409 and 'later changes' in str(e.value)
    _undo(ctx, titled, items)
    _undo(ctx, made, items)                      # the piece's own stamp followed the first undo
    assert (made['status'], titled['status']) == ('undone', 'undone')
    with desk._store_lock:
        assert made['target']['piece_id'] not in desk._read_store()['pieces']


def test_a_person_editing_a_made_piece_stops_its_undo(env):  # noqa: F811
    ctx = _ctx()
    items = _go(ctx, {'verb': 'create_piece', 'kind': 'post', 'title': 'T'})
    pieces.update_piece(items[0]['target']['piece_id'], {'body': 'typed by the person'}, person=True)
    with pytest.raises(pieces.PieceError) as e:
        _undo(ctx, items[0], items)
    assert e.value.status == 409 and items[0]['status'] == 'applied'


def test_undo_twice_and_undo_of_a_failure_are_refused(post):
    items = _go(_ctx('p1'), {'verb': 'set_title', 'piece_id': 'p1', 'value': 'A'},
                {'verb': 'set_time', 'piece_id': 'p1', 'at': 'nope'})
    _undo(None, items[0], items)
    for item in (items[0], items[1]):
        with pytest.raises(pieces.PieceError) as e:
            _undo(None, item, items)
        assert e.value.status == 409
    with pytest.raises(pieces.PieceError) as e:
        undo.run(None, items, 'a99')
    assert e.value.status == 404


def test_create_piece_in_a_campaign_it_was_not_shown_is_refused(env):  # noqa: F811
    [item] = _go(_ctx(), {'verb': 'create_piece', 'kind': 'post', 'title': 'x', 'campaign_id': 'camp-other'})
    assert item['status'] == 'failed'


def test_attach_account_only_one_the_campaign_uses_then_undo(post):
    ctx = _ctx('p1')
    pieces.update_version('p1', 'v1', {'state': 'skipped'})          # free the account for the test
    outside, inside = _go(ctx, {'verb': 'attach_account', 'piece_id': 'p1', 'account_id': 'ch-blog'},
                          {'verb': 'attach_account', 'piece_id': 'p1', 'account_id': 'ch-x'})
    assert outside['status'] == 'failed' and 'does not post on that account' in outside['note']
    assert inside['status'] == 'applied' and len(_stored('p1')['versions']) == 2
    _undo(ctx, inside)
    assert len(_stored('p1')['versions']) == 1


def test_attach_account_undo_refused_once_it_has_text(post):
    pieces.update_version('p1', 'v1', {'state': 'skipped'})
    ctx = _ctx('p1')
    [item] = _go(ctx, {'verb': 'attach_account', 'piece_id': 'p1', 'account_id': 'ch-x'})
    pieces.update_version('p1', item['target']['version_id'], {'body': 'typed by the person'}, person=True)
    with pytest.raises(pieces.PieceError):
        _undo(ctx, item)
    assert len(_stored('p1')['versions']) == 2


def test_attach_media_only_from_the_library_list_then_undo(post, tmp_path):
    lib = tmp_path / 'desk' / 'library' / 'image' / 'Uploads'
    lib.mkdir(parents=True)
    (lib / 'a.png').write_bytes(b'\x89PNG\r\n')
    rel = 'desk/library/image/Uploads/a.png'
    ctx = _ctx('p1', library=[rel])
    elsewhere, ok = _go(ctx, {'verb': 'attach_media', 'piece_id': 'p1', 'path': 'desk/library/image/Uploads/other.png'},
                        {'verb': 'attach_media', 'piece_id': 'p1', 'path': rel})
    assert elsewhere['status'] == 'failed' and ok['status'] == 'applied'
    assert [a['path'] for a in _stored('p1')['assets']] == [rel]
    _undo(ctx, ok)
    assert _stored('p1')['assets'] == [] and (lib / 'a.png').exists()      # the file stays


def test_materialize_a_waiting_suggestion_and_undo_returns_it(env):  # noqa: F811
    at = _iso(4)
    desk.set_suggestions(CID, {'what': [{'title': 'Restore demo', 'channel_id': 'ch-x', 'at': at}]})
    ctx = _ctx()
    [item] = _go(ctx, {'verb': 'materialize', 'campaign_id': CID, 'title': 'Restore demo', 'channel_id': 'ch-x', 'as': 'rd'})
    assert item['status'] == 'applied' and item['after']['created'] is True
    pid = item['target']['piece_id']
    assert _stored(pid)['title'] == 'Restore demo' and ctx.alias['rd'] == pid
    _undo(ctx, item)
    with desk._store_lock:
        assert pid not in desk._read_store()['pieces']
    [again] = _go(_ctx(), {'verb': 'materialize', 'campaign_id': CID, 'title': 'Restore demo', 'channel_id': 'ch-x'})
    assert again['status'] == 'applied'           # the suggestion was given back, not burnt


def test_materialize_of_an_already_accepted_suggestion_cannot_be_undone(env):  # noqa: F811
    desk.set_suggestions(CID, {'what': [{'title': 'Once', 'channel_id': 'ch-x', 'at': _iso(4)}]})
    ctx = _ctx()
    [first] = _go(ctx, {'verb': 'materialize', 'campaign_id': CID, 'title': 'Once'})
    [second] = _go(ctx, {'verb': 'materialize', 'campaign_id': CID, 'title': 'Once'})
    assert second['after']['created'] is False and 'already been accepted' in second['note']
    with pytest.raises(pieces.PieceError):
        _undo(ctx, second)
    assert first['status'] == 'applied'


def test_duplicate_copies_into_a_draft_and_undo_removes_it(post):
    ctx = _ctx('p1')
    [item] = _go(ctx, {'verb': 'duplicate', 'piece_id': 'p1', 'as': 'copy'})
    cid = item['target']['piece_id']
    assert cid != 'p1' and _stored(cid)['title'] == 'Launch (copy)' and ctx.alias['copy'] == cid
    assert all(v['state'] != 'approved' for v in _stored(cid)['versions'])
    _undo(ctx, item)
    with desk._store_lock:
        assert cid not in desk._read_store()['pieces'] and 'p1' in desk._read_store()['pieces']


# -- the turn's list ---------------------------------------------------------------------

def test_a_piece_the_agent_was_not_shown_is_refused(post):
    [item] = _go(_ctx(), {'verb': 'set_title', 'piece_id': 'p1', 'value': 'x'})
    assert item['status'] == 'failed' and 'not one you were shown' in item['note']
    assert _stored('p1')['title'] == 'Launch'


def test_a_piece_of_another_project_is_refused(env):  # noqa: F811
    other = pieces.create_piece(None, 'post', 'Elsewhere', project_id='beta')
    [item] = _go(_ctx(other['id']), {'verb': 'set_title', 'piece_id': other['id'], 'value': 'x'})
    assert item['status'] == 'failed' and 'not found on this project' in item['note']


def test_at_most_eight_actions_run_and_the_rest_are_counted(post):
    acts = [{'verb': 'set_title', 'piece_id': 'p1', 'value': f'T{i}'} for i in range(11)]
    rec = runner.run(acts, _ctx('p1'))
    assert len(rec['items']) == journal.MAX_ACTS == 8 and rec['not_run'] == 3
    assert _stored('p1')['title'] == 'T7'


def test_an_unknown_verb_is_named_and_not_run(post):
    rec = runner.run([{'verb': 'approve_version', 'piece_id': 'p1', 'version_id': 'v1'},
                      {'verb': 'set_title', 'piece_id': 'p1', 'value': 'Fine'}], _ctx('p1'))
    assert rec['unknown'] == ['approve_version'] and [i['verb'] for i in rec['items']] == ['set_title']
    assert _stored('p1')['versions'][0]['state'] == 'drafting'


def test_a_failed_action_does_not_stop_the_next_one(post):
    bad, good = _go(_ctx('p1'), {'verb': 'set_time', 'piece_id': 'p1', 'at': 'not a time'},
                    {'verb': 'set_title', 'piece_id': 'p1', 'value': 'Still done'})
    assert (bad['status'], good['status']) == ('failed', 'applied') and _stored('p1')['title'] == 'Still done'


def test_a_store_fault_inside_an_action_becomes_a_failed_receipt(post, monkeypatch):
    monkeypatch.setattr(pieces, 'update_piece', lambda *a, **k: (_ for _ in ()).throw(OSError('disk full')))
    [item] = _go(_ctx('p1'), {'verb': 'set_title', 'piece_id': 'p1', 'value': 'x'})
    assert item['status'] == 'failed' and item['note'] == 'it could not be applied'


def test_junk_in_the_list_is_named_not_run(post):
    rec = runner.run([None, 5, {'verb': 7}], _ctx('p1'))
    assert rec['items'] == [] and len(rec['unknown']) == 3
    assert runner.run('nonsense', _ctx('p1')) is None
