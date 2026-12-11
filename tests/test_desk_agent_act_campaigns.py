"""Phase 2: the Desk agent starts a draft campaign and fills its fields (`create_campaign`,
`set_campaign_fields`), refuses anything past a draft, and every action has an Undo."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from mc import desk, desk_campaign_v1_write as writer, desk_pieces as pieces
from mc.desk_agent_act import base, registry, runner, undo
from tests.test_desk_agent_chat import _send, _thread, rig  # noqa: F401
from tests.test_desk_campaign_chat import CID, env  # noqa: F401


def _day(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).date().isoformat()


def _ctx(*extra_campaigns):
    payload = {'campaigns': [{'id': CID}, *({'id': c} for c in extra_campaigns)],
               'accounts': [{'id': a} for a in ('ch-x', 'ch-blog', 'ch-ghost')], 'pieces': []}
    return base.Ctx.from_payload('alpha', {'surface': 'home'}, payload)


def _go(ctx, *acts):
    rec = runner.run(list(acts), ctx)
    return rec['items'] if rec else []


def _stored(cid=CID):
    with desk._store_lock:
        return desk._read_store()['campaigns'].get(cid)


def _fields(cid=CID):
    from mc.desk_agent_act import campaign_scope
    return campaign_scope.fields_of(desk.v1_campaign(_stored(cid)))


def _force(cid=CID, **changes):
    """Put the stored campaign in a state only a person's route gets it into."""
    with desk._store_lock:
        store = desk._read_store()
        store['campaigns'][cid].update(changes)
        desk._write_store(store)


# -- create_campaign ------------------------------------------------------------------------

def test_create_campaign_makes_a_draft_on_this_project_then_undo_removes_it(env):  # noqa: F811
    ctx = _ctx()
    [item] = _go(ctx, {'verb': 'create_campaign', 'title': 'Spring push', 'brief': 'Show the new restore points',
                       'accounts': ['ch-blog'], 'as': 'c'})
    assert item['status'] == 'applied', item.get('note')
    cid = item['target']['campaign_id']
    camp = _stored(cid)
    assert (camp['state'], camp['project_id'], camp['title']) == ('draft', 'alpha', 'Spring push')
    assert camp['thesis'] == 'Show the new restore points'
    assert camp['plan']['accounts'] == ['ch-blog'] and camp['plan']['cadence'] == {'per_week': None}
    assert not camp.get('approved') and not camp.get('started_at')
    assert 'c' in ctx.alias and cid in ctx.campaigns
    undo.run(ctx, [item], item['id'])
    assert _stored(cid) is None


def test_create_campaign_checks_its_title_and_accounts(env):  # noqa: F811
    ctx = _ctx()
    cases = [{'title': '   '}, {'title': 'x' * 81}, {'title': 'T', 'accounts': ['ch-nope']},
             {'title': 'T', 'accounts': ['ch-x']}, {'title': 'T', 'accounts': 'ch-x'}]
    items = _go(ctx, *({'verb': 'create_campaign', **c} for c in cases))
    assert [i['status'] for i in items] == ['failed'] * len(cases)
    assert 'not connected' in items[3]['note'] and 'only you connect' in items[3]['note']
    assert 'ch-nope' in items[2]['note']
    assert set(desk._read_store()['campaigns']) == {CID}


def test_a_created_campaign_can_be_filled_in_the_same_turn_and_undone_in_order(env):  # noqa: F811
    ctx = _ctx()
    made, fill = _go(ctx, {'verb': 'create_campaign', 'title': 'Spring push', 'as': 'c'},
                     {'verb': 'set_campaign_fields', 'campaign_id': 'c', 'per_week': 2, 'end_date': _day(30)})
    assert (made['status'], fill['status']) == ('applied', 'applied'), fill.get('note')
    items = [made, fill]
    with pytest.raises(pieces.PieceError) as e:
        undo.run(ctx, items, made['id'])
    assert e.value.status == 409 and 'later changes to this campaign' in str(e.value)
    undo.run(ctx, items, fill['id'])
    undo.run(ctx, items, made['id'])        # the stamp followed the agent's own later write and undo
    assert _stored(made['target']['campaign_id']) is None


def test_create_campaign_undo_refuses_once_it_has_posts_or_changed(env):  # noqa: F811
    ctx = _ctx()
    [made] = _go(ctx, {'verb': 'create_campaign', 'title': 'Spring push'})
    cid = made['target']['campaign_id']
    desk.update_campaign(cid, {'thesis': 'someone typed this'})
    with pytest.raises(pieces.PieceError) as e:
        undo.run(ctx, [made], made['id'])
    assert e.value.status == 409 and _stored(cid) is not None
    [again] = _go(_ctx(), {'verb': 'create_campaign', 'title': 'Second'})
    cid2 = again['target']['campaign_id']
    pieces.create_piece(cid2, 'post', 'A post', project_id='alpha')
    with pytest.raises(pieces.PieceError) as e:
        undo.run(ctx, [again], again['id'])
    assert 'posts in it' in str(e.value) and _stored(cid2) is not None


def test_create_campaign_undo_refuses_after_the_person_started_it(env):  # noqa: F811
    ctx = _ctx()
    [made] = _go(ctx, {'verb': 'create_campaign', 'title': 'Spring push'})
    cid = made['target']['campaign_id']
    _force(cid, state='running', started_at='2026-12-10T00:00:00+00:00')
    with pytest.raises(pieces.PieceError) as e:
        undo.run(ctx, [made], made['id'])
    assert 'past the draft stage' in str(e.value) and _stored(cid) is not None


# -- set_campaign_fields --------------------------------------------------------------------

def test_set_every_field_then_undo_puts_each_back(env):  # noqa: F811
    ctx = _ctx()
    before = _fields()
    plan_before = _stored()['plan']
    [item] = _go(ctx, {'verb': 'set_campaign_fields', 'campaign_id': CID, 'title': 'Restore, again',
                       'brief': 'A new brief', 'per_week': 5, 'min_gap_h': 12, 'end_date': _day(20),
                       'accounts': ['ch-blog']})
    assert item['status'] == 'applied', item.get('note')
    now = _fields()
    assert now == {'title': 'Restore, again', 'brief': 'A new brief', 'per_week': 5, 'min_gap_h': 12,
                   'end_date': _day(20), 'accounts': ['ch-blog']}
    assert item['before'] == before and item['after'] == now
    camp = _stored()
    assert camp['title'] == 'Restore, again' and camp['thesis'] == 'A new brief'
    assert camp['plan']['end']['post_cap'] == 9, 'the rest of the plan is kept'
    undo.run(ctx, [item], item['id'])
    assert _fields() == before
    assert _stored()['plan']['end']['post_cap'] == 9
    # An empty limit comes back as null, as the Limits card writes it; every other part of the plan is as it was.
    live = _stored()['plan']
    plan_after = {**live, **{k: {a: b for a, b in live[k].items() if b is not None} for k in ('cadence', 'end')}}
    assert plan_after == plan_before


def test_only_the_named_fields_change_and_null_clears_a_limit(env):  # noqa: F811
    ctx = _ctx()
    before = _fields()
    [item] = _go(ctx, {'verb': 'set_campaign_fields', 'campaign_id': CID, 'per_week': None})
    assert item['status'] == 'applied' and set(item['after']) == {'per_week'}
    assert _fields() == {**before, 'per_week': None}
    undo.run(ctx, [item], item['id'])
    assert _fields()['per_week'] == 3


@pytest.mark.parametrize('args, why', [
    ({}, 'at least one field'),
    ({'budget': 50, 'how': {'budget': {'source': 'own', 'amount': 50}}, 'state': 'running'}, 'at least one field'),
    ({'per_week': 31}, 'whole number from 1 to 30'), ({'per_week': 2.5}, 'whole number'), ({'per_week': True}, 'whole number'),
    ({'min_gap_h': 73}, 'from 0 to 72'), ({'end_date': '2020-01-01'}, 'in the past'),
    ({'end_date': 'next friday'}, 'YYYY-MM-DD'), ({'title': ''}, 'title must be'), ({'title': 'x' * 201}, 'title must be'),
    ({'brief': 5}, 'must be text'), ({'accounts': ['ch-ghost']}, 'not on this Desk'),
    ({'accounts': ['ch-unseen']}, 'not one of the accounts you were shown'), ({'accounts': 'ch-x'}, 'list of account ids'),
    ({'title': 'Restore'}, 'nothing changed')])
def test_a_bad_field_is_refused_and_nothing_is_written(env, args, why):  # noqa: F811
    stored = _stored()
    [item] = _go(_ctx(), {'verb': 'set_campaign_fields', 'campaign_id': CID, **args})
    assert item['status'] == 'failed' and why in item['note'], item.get('note')
    assert _stored() == stored


def test_an_unconnected_account_is_refused(env):  # noqa: F811
    [item] = _go(_ctx(), {'verb': 'set_campaign_fields', 'campaign_id': CID, 'accounts': ['ch-blog', 'ch-x']})
    assert item['status'] == 'failed' and 'not connected' in item['note']
    assert _fields()['accounts'] == ['ch-x']


@pytest.mark.parametrize('force', [
    {'state': 'running', 'started_at': '2026-12-01T00:00:00+00:00'}, {'state': 'paused'}, {'state': 'done'},
    {'state': 'dropped'}, {'approved': {'at': '2026-12-01T00:00:00+00:00', 'by': 'human'}}])
def test_a_campaign_past_draft_is_the_persons_and_stays_untouched(env, force):  # noqa: F811
    _force(**force)
    stored = _stored()
    items = _go(_ctx(), {'verb': 'set_campaign_fields', 'campaign_id': CID, 'title': 'Mine now', 'per_week': 9})
    assert items[0]['status'] == 'failed' and 'yours, not mine' in items[0]['note'], items[0]
    assert _stored() == stored


def test_a_proposed_campaign_may_be_filled(env):  # noqa: F811
    _force(state='proposed')
    [item] = _go(_ctx(), {'verb': 'set_campaign_fields', 'campaign_id': CID, 'per_week': 4})
    assert item['status'] == 'applied' and _stored()['state'] == 'proposed'


def test_a_campaign_the_agent_was_not_shown_or_on_another_project_is_refused(env):  # noqa: F811
    [unseen] = _go(_ctx(), {'verb': 'set_campaign_fields', 'campaign_id': 'camp-zzz', 'per_week': 4})
    assert unseen['status'] == 'failed' and 'not one you were shown' in unseen['note']
    _force(project_id='beta')
    [other] = _go(_ctx(), {'verb': 'set_campaign_fields', 'campaign_id': CID, 'per_week': 4})
    assert other['status'] == 'failed' and 'not found on this project' in other['note']


def test_undo_says_409_when_a_field_changed_or_the_campaign_started_since(env):  # noqa: F811
    ctx = _ctx()
    [item] = _go(ctx, {'verb': 'set_campaign_fields', 'campaign_id': CID, 'per_week': 6, 'title': 'By the agent'})
    desk.update_campaign(CID, {'plan': {**_stored()['plan'], 'cadence': {'per_week': 7}}})
    with pytest.raises(pieces.PieceError) as e:
        undo.run(ctx, [item], item['id'])
    assert e.value.status == 409 and 'posts a week' in str(e.value) and _fields()['title'] == 'By the agent'
    desk.update_campaign(CID, {'plan': {**_stored()['plan'], 'cadence': {'per_week': 6}}})
    _force(state='running', started_at='2026-12-01T00:00:00+00:00')
    with pytest.raises(pieces.PieceError) as e:
        undo.run(ctx, [item], item['id'])
    assert 'past the draft stage' in str(e.value)


def test_the_write_is_the_agents_and_names_only_the_plan(env, monkeypatch):  # noqa: F811
    seen = []
    real = writer.patch

    def spy(campaign_id, body, load_project, *, unattended, persons_save):
        seen.append((set(body), unattended, persons_save({}, 'how'), persons_save({}, 'state')))
        return real(campaign_id, body, load_project, unattended=unattended, persons_save=persons_save)

    monkeypatch.setattr(writer, 'patch', spy)
    ctx = _ctx()
    [item] = _go(ctx, {'verb': 'set_campaign_fields', 'campaign_id': CID, 'per_week': 6})
    undo.run(ctx, [item], item['id'])
    assert seen == [({'plan'}, True, False, False), ({'plan'}, False, False, False)]


def test_a_budget_in_the_args_does_not_reach_the_campaign(env):  # noqa: F811
    stored = _stored()
    [item] = _go(_ctx(), {'verb': 'set_campaign_fields', 'campaign_id': CID, 'per_week': 4,
                          'how': {'budget': {'source': 'own', 'amount': 500}}, 'state': 'running', 'approved': True})
    assert item['status'] == 'applied'
    camp = _stored()
    assert camp['how'] == stored['how'] and camp['state'] == 'draft' and not camp.get('approved')


# -- what stays the person's ---------------------------------------------------------------

@pytest.mark.parametrize('verb', [
    'start_campaign', 'approve_campaign', 'renew_campaign', 'set_campaign_state', 'set_budget', 'set_limits',
    'raise_limit', 'raise_cadence', 'extend_campaign', 'activate_autopilot', 'delete_campaign', 'archive_campaign',
    'pause_campaign', 'resume_campaign'])
def test_no_campaign_gate_verb_exists(verb):
    assert registry.get(verb) is None and verb not in registry.VERBS
    assert verb not in registry.usage()


def test_the_campaign_verbs_are_registered_with_usage(env):  # noqa: F811
    assert {'create_campaign', 'set_campaign_fields'} <= set(registry.VERBS)
    usage = registry.usage()
    assert '"verb": "create_campaign"' in usage and '"verb": "set_campaign_fields"' in usage


# -- through the Desk conversation ---------------------------------------------------------

def test_a_typed_message_starts_a_campaign_and_fills_it_with_receipts(rig):  # noqa: F811
    client, calls, answer, _ = rig
    answer['text'] = json.dumps({'reply': 'Started it.', 'suggest': None, 'act': [
        {'verb': 'create_campaign', 'title': 'Spring push', 'accounts': ['ch-blog'], 'as': 'c'},
        {'verb': 'set_campaign_fields', 'campaign_id': 'c', 'per_week': 2}]})
    response = _send(client, 'Start a spring push on X, two a week')
    assert response.status_code == 200, response.get_json()
    items = _thread(client)[-1]['acts']['items']
    assert [(i['verb'], i['status']) for i in items] == [('create_campaign', 'applied'), ('set_campaign_fields', 'applied')]
    made = next(c for c in desk._read_store()['campaigns'].values() if c['title'] == 'Spring push')
    assert made['state'] == 'draft' and made['plan']['cadence']['per_week'] == 2 and made['plan']['accounts'] == ['ch-blog']
    system = json.dumps(calls[-1], default=str)
    assert 'create_campaign' in system and 'set_campaign_fields' in system
    assert 'start or renew a campaign' in system and 'passcode' in system
