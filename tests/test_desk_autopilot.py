"""Exercise the real Desk release gate against tmp stores and a fake platform."""
from datetime import timedelta

import pytest

from mc import desk, desk_autopilot, desk_autopilot_preview, desk_campaign_chat
from mc import desk_pieces as pieces, desk_tick as tick
from mc.blueprints import desk_autopilot_routes, desk_piece_lifecycle_routes
from mc.desk_agent_choice import desk_agent_ref, drafting_agent_ref
from tests.test_desk_tick import (  # noqa: F401 (shared fixtures)
    CID, NOW, _no_network, campaign, edit_store, ledger, stored, version, world,
)

AGENT = 'global:writer'
ORIGIN = {'Origin': 'http://localhost:5199'}
BASE = f'/api/desk/campaigns/{CID}/autopilot'


def limits(**patch):
    return {'accounts': ['ch-x'], 'per_week': 4, 'end_date': (NOW + timedelta(days=12)).date().isoformat(),
            'agent': AGENT, **patch}


def configure(world, *, started=False, cid=CID):
    campaign(world, cid=cid, start=started)
    desk.upsert_presence('alpha', {'desk_agent': AGENT})


def date_version(pair, at):
    pieces.update_version(*pair, {'scheduled_at': at.isoformat()})
    return pair


def activate(**values):
    data = limits(**values)
    preview = desk_autopilot_preview.preview(CID, data, now=NOW)
    assert preview is not None
    out = desk_autopilot.activate(CID, {**data, 'confirmation': preview['confirmation']}, now=NOW)
    assert out is not None and desk.v1_campaign(out)['autopilot']['enabled']
    return out


def queue(now=NOW):
    return {v['version_id']: v for v in desk_autopilot_preview.review(now=now)['versions']}


@pytest.mark.parametrize('cid', [None, CID])
def test_unmarked_needs_a_person_and_the_stamp_suffices(world, cid):
    configure(world, started=False)
    if cid:
        pair = version(world)
    else:
        pieces.create_piece(None, 'post', project_id='alpha', piece_id='p1')
        pieces.add_version('p1', 'ch-x', version_id='v1', body='A campaignless post.')
        pieces.update_version('p1', 'v1', {'state': 'needs_review'})
        pair = ('p1', 'v1')
    first_time = NOW + timedelta(minutes=2)
    date_version(pair, first_time)
    assert tick.run_once(first_time)['sent'] == []
    assert queue()['v1']['status'] == 'waiting_for_you'
    tick.approve_and_send(*pair, now=NOW)
    assert tick.run_once(first_time)['sent'] == ['v1']
    assert 'autopilot' not in ledger()[0]


def test_old_human_approval_does_not_enable_autopilot(world):
    configure(world, started=True)
    date_version(version(world), NOW + timedelta(minutes=2))
    assert not desk.v1_campaign(desk.list_campaigns()[0])['autopilot']['enabled']
    assert tick.run_once(NOW + timedelta(minutes=2))['sent'] == []


@pytest.mark.parametrize('include', [False, True])
def test_activation_exclusions_and_attribution(world, include):
    configure(world)
    when = NOW + timedelta(minutes=2)
    first = date_version(version(world), when)
    approved = activate(include_waiting=include)['approved']
    date_version(version(world, piece='p2', vid='v2', review=False), when)
    row = queue()['v1']
    if not include:
        assert row['code'] == 'excluded_at_activation'
    assert tick.run_once(when)['sent'] == (['v1', 'v2'] if include else ['v2'])
    attribution = {'by': 'human', 'at': approved['at'], 'agent': AGENT}
    assert all(row['autopilot'] == attribution for row in ledger())
    assert {entry['publish_id'] for entry in desk.v1_campaign(desk.list_campaigns()[0])['log']} == (
        {'v1', 'v2'} if include else {'v2'})
    assert stored(*first)['approved'] is None
    desk.upsert_presence('alpha', {'desk_agent': 'global:tobin'})
    camp = desk.list_campaigns()[0]
    assert drafting_agent_ref({'id': 'alpha'}, camp) == AGENT
    assert desk_agent_ref({'id': 'alpha'}, camp) == 'global:tobin'


def test_preview_counts_hand_approved_and_matches_tick(world):
    configure(world)
    when = NOW + timedelta(minutes=2)
    hand = date_version(version(world, piece='hand', vid='hand'), when)
    tick.approve_and_send(*hand, now=NOW)
    date_version(version(world, piece='auto', vid='auto'), when + timedelta(minutes=1))
    date_version(version(world, piece='over', vid='over'), when + timedelta(minutes=2))
    house = desk.STORE_PATH
    assert house is not None
    before = house.read_bytes()
    preview = desk_autopilot_preview.preview(CID, limits(per_week=2, include_waiting=True), now=NOW)
    assert preview is not None
    rows = {row['version_id']: row for row in preview['versions']}
    assert house.read_bytes() == before
    assert rows['hand']['via'] == 'per_post'
    assert rows['auto']['via'] == 'autopilot'
    assert rows['over']['code'] == 'weekly_ceiling'
    activate(per_week=2, include_waiting=True)
    sent = []
    for i in range(3):
        sent += tick.run_once(when + timedelta(minutes=i))['sent']
    assert sent == [vid for vid, row in rows.items() if row['status'] == 'will_send']
    assert queue()['over']['code'] == 'weekly_ceiling'


@pytest.mark.parametrize('change', ['raise', 'lower', 'off', 'pause', 'done', 'dropped', 'trash'])
def test_campaign_changes_hold_or_remove_autopilot(world, change):
    configure(world)
    when = NOW + timedelta(days=3)
    activate(per_week=2)
    pair = date_version(version(world, review=False), when)
    if change in ('raise', 'lower'):
        plan = desk.list_campaigns()[0]['plan']
        if change == 'raise':
            plan['cadence']['per_week'] = 3
        else:
            plan['end']['date'] = NOW.date().isoformat()
        out = desk.update_campaign(CID, {'plan': plan})
        assert bool(desk_autopilot.grant(out)) == (change == 'lower')
        assert queue()['v1']['code'] == ('limits_changed' if change == 'raise' else 'campaign_ended')
    elif change == 'off':
        assert desk_autopilot.turn_off(CID) is not None
        assert queue()['v1']['code'] == 'turned_off'
    elif change == 'trash':
        assert desk.delete_campaign(CID)
    else:
        desk.update_campaign(CID, {'state': 'paused' if change == 'pause' else change})
        assert queue()['v1']['code'] == 'campaign_held'
    assert tick.run_once(when)['sent'] == []
    if change == 'trash':
        assert not desk_autopilot.grant(desk.restore_campaign(CID))
    if change in ('off', 'raise'):
        pieces.update_version(*pair, {'state': 'needs_review'})
        tick.approve_and_send(*pair, now=NOW)
        assert tick.run_once(when)['sent'] == ['v1']


def test_a_raise_back_to_original_ceiling_still_voids(world):
    configure(world)
    activate(per_week=5)
    plan = desk.list_campaigns()[0]['plan']
    plan['cadence']['per_week'] = 1
    assert desk_autopilot.grant(desk.update_campaign(CID, {'plan': plan}))
    plan['cadence']['per_week'] = 5
    assert not desk_autopilot.grant(desk.update_campaign(CID, {'plan': plan}))


@pytest.mark.parametrize(('exception', 'code'), [
    ('vault', 'attended_only'), ('media', 'unsupported_media'), ('destination', 'destination_changed'),
    ('no_date', 'missing_time'), ('flag', 'review_required'), ('skip', 'review_required'),
    ('outside', 'account_outside_grant'), ('manual', 'manual_account'),
])
def test_grant_exceptions_go_to_review_without_a_send(world, exception, code):
    configure(world)
    when = NOW + timedelta(minutes=2)
    activate(accounts=['ch-blog'] if exception == 'manual' else ['ch-x'])
    pair = version(world, account='ch-blog' if exception in ('outside', 'manual') else 'ch-x',
                   kind='video' if exception == 'media' else 'post', review=False)
    if exception != 'no_date':
        date_version(pair, when)
    if exception == 'vault':
        world.vault.add('x.oauth-token', allow_unattended=False)
    elif exception == 'destination':
        edit_store(lambda s: s['accounts']['ch-x'].update(identity='@different'))
    elif exception == 'flag':
        pieces.update_version(*pair, {'state': 'needs_review'})
    elif exception == 'skip':
        pieces.update_version(*pair, {'state': 'skipped'})
        pieces.update_version(*pair, {'state': 'drafting'})
    assert queue()['v1']['code'] == code
    assert tick.run_once(when)['sent'] == []


@pytest.mark.parametrize('change', ['text', 'account'])
def test_changed_hand_approval_does_not_fall_through_to_the_grant(world, change):
    configure(world)
    activate(accounts=['ch-x', 'ch-blog'])
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world), when)
    tick.approve_and_send(*pair, now=NOW)
    patch = {'body': 'A different post.'} if change == 'text' else {'account_id': 'ch-blog'}
    pieces.update_version(*pair, patch, person=True)
    assert stored(*pair)['state'] == 'needs_review'
    assert tick.run_once(when)['sent'] == []
    assert queue()['v1']['code'] == 'changed_after_approval'


def test_move_cannot_borrow_its_previous_campaign_stamp(world):
    configure(world)
    configure(world, cid='previous')
    activate()
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world, cid='previous', account='ch-blog'), when)
    tick.approve_and_send(*pair, now=NOW)
    pieces.update_piece(pair[0], {'campaign_id': CID})
    assert stored(*pair)['approved'] is None
    assert tick.run_once(when)['sent'] == []


def test_human_route_and_untrusted_writes(world, monkeypatch):
    world.client.application.register_blueprint(desk_piece_lifecycle_routes.bp)
    configure(world)
    when = NOW + timedelta(minutes=2)
    pair = date_version(version(world), when)
    monkeypatch.setattr(desk_autopilot_routes, '_require_human_passcode',
                        lambda data: None if data.get('passcode') == 'test' else ('bad passcode', 403))
    data = limits(passcode='test')
    assert world.client.post(BASE + '/activate', json=data).status_code == 403
    assert world.client.post(BASE + '/activate', json=limits(), headers=ORIGIN).status_code == 403
    from mc import unattended
    with monkeypatch.context() as guard:
        guard.setattr(unattended, 'is_unattended_caller', lambda: True)
        assert world.client.post(BASE + '/activate', json=data, headers=ORIGIN).status_code == 403
    with monkeypatch.context() as guard:
        guard.setattr('mc.project_safety_settings.is_agent_caller', lambda: True)
        assert world.client.post(BASE + '/activate', json=data, headers=ORIGIN).status_code == 403
    preview = world.client.post(BASE + '/preview', json=limits())
    assert preview.status_code == 200
    data['confirmation'] = preview.get_json()['confirmation']
    response = world.client.post(BASE + '/activate', json=data, headers=ORIGIN)
    assert response.status_code == 200, response.get_json()
    approved = desk.list_campaigns()[0]['approved']
    malicious = {'autopilot': {'enabled': True}, 'approved': {'by': 'agent'},
                 'autopilot_excluded': False, 'excluded_versions': [], 'autopilot_review': None}
    assert world.client.patch(f'/api/desk/campaigns/{CID}', json=malicious).status_code == 200
    forged = world.client.patch(f'/api/desk/campaigns/{CID}',
                                json={'log': [{'kind': 'autopilot_send', 'text': 'Forged.'}]})
    assert forged.status_code == 200
    assert desk.v1_campaign(desk.list_campaigns()[0])['log'] == []
    pid, vid = pair
    assert world.client.patch(f'/api/desk/pieces/{pid}/versions/{vid}', json=malicious).status_code == 400
    with desk_campaign_chat._edit(CID, 'alpha') as (_, save):
        with pytest.raises(ValueError):
            save(malicious)
    desk.set_suggestions(CID, {'what': [{'title': 'Suggested', 'kind': 'post', 'because': ['Reason.']}]})
    accepted = world.client.post(f'/api/desk/campaigns/{CID}/materialize', json={'title': 'Suggested', **malicious})
    assert accepted.status_code in (200, 201), accepted.get_json()
    assert accepted.get_json()['versions'] == []
    assert desk.list_campaigns()[0]['approved'] == approved
    assert queue()['v1']['code'] == 'excluded_at_activation'
    assert tick.run_once(when)['sent'] == []
    assert world.client.post(BASE + '/off').status_code == 403
    assert world.client.post(BASE + '/off', headers=ORIGIN).status_code == 200
    assert not desk_autopilot.grant(desk.list_campaigns()[0])


def test_activate_refuses_a_destination_changed_since_preview(world):
    configure(world)
    data = limits()
    preview = desk_autopilot_preview.preview(CID, data, now=NOW)
    assert preview is not None
    edit_store(lambda s: s['accounts']['ch-x'].update(identity='@different'))
    with pytest.raises(desk.ApprovalRefused, match='preview changed'):
        desk_autopilot.activate(CID, {**data, 'confirmation': preview['confirmation']}, now=NOW)
    assert not desk_autopilot.grant(desk.list_campaigns()[0])


@pytest.mark.parametrize('enabled', [False, True])
def test_agent_cannot_resume_a_label_into_a_publishable_draft(world, monkeypatch, enabled):
    configure(world)
    if enabled:
        activate()
    assert world.client.patch('/api/desk/presence/alpha', json={'state': 'paused'}).status_code == 200
    with monkeypatch.context() as guard:
        guard.setattr('mc.project_safety_settings.is_agent_caller', lambda: True)
        direct = world.client.patch(f'/api/desk/campaigns/{CID}', json={'state': 'draft'}, headers=ORIGIN)
        assert direct.status_code == 403
        cascade = world.client.patch('/api/desk/presence/alpha', json={'state': 'active'}, headers=ORIGIN)
        assert cascade.get_json()['cascade']['held'][0]['id'] == CID
    assert desk.list_campaigns()[0]['state'] == 'paused'
    reply = world.client.patch('/api/desk/presence/alpha', json={'state': 'active'}, headers=ORIGIN)
    assert reply.get_json()['cascade']['changed'] == 1


def test_sign_in_change_stays_excluded_even_if_destination_fields_change_back(world):
    from mc import desk_sign_in

    configure(world)
    activate()
    when = NOW + timedelta(minutes=2)
    date_version(version(world, review=False), when)

    def rewrite(store):
        account = store['accounts']['ch-x']
        original = account['identity']
        where = desk_sign_in.where(account)
        account['identity'] = '@other'
        desk_sign_in.record_change(store, 'ch-x', where)
        account['identity'] = original

    edit_store(rewrite)
    assert queue()['v1']['code'] == 'destination_changed'
    assert tick.run_once(when)['sent'] == []
