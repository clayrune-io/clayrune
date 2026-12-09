"""The campaign drawer as a place of the one Desk conversation (`mc/desk_agent_place_campaign.py`)."""
from __future__ import annotations

import pytest

from mc import desk, desk_accounts
from tests.test_desk_agent_chat import CID, _reply, _send, env, rig  # noqa: F401 (shared isolated Desk fixture)

DRAWER = {'surface': 'campaign', 'campaign_id': CID, 'piece_id': None, 'drawer': True}


def _where():
    with desk._store_lock:
        sugg = desk._read_store(strict=True)['campaigns'][CID].get('suggestions') or {}
    return (sugg.get('where') or {}).get('channelId')


def _recommend(channel):
    return _reply('That account fits.', {'where': [{'channel_id': channel}]})


@pytest.fixture
def two_accounts(rig):  # noqa: F811
    desk_accounts.create_account('linkedin', 'Clayrune page', account_id='ch-in')
    with desk._store_lock:
        store = desk._read_store(strict=True)
        store['campaigns'][CID]['plan']['accounts'] = ['ch-x', 'ch-in']
        desk._write_store(store)
    return rig


def test_a_drawer_turn_replaces_the_saved_account_recommendation(two_accounts):
    client, _, answer, _ = two_accounts
    for channel in ('ch-x', 'ch-in'):
        answer['text'] = _recommend(channel)
        response = _send(client, 'which account?', place=DRAWER)
        assert response.status_code == 200, response.get_json()
        assert _where() == channel
    out = response.get_json()
    assert out['campaign']['how']['suggested']['where']['channelId'] == 'ch-in'
    assert out['turns'][1]['suggested']['counts']['where'] == 1


@pytest.mark.parametrize('place', [
    {'surface': 'calendar', 'campaign_id': CID, 'piece_id': None},
    {'surface': 'campaign', 'campaign_id': CID, 'piece_id': None},  # Engagement: the same surface, no drawer
])
def test_no_other_screen_saves_one(two_accounts, place):
    client, _, answer, _ = two_accounts
    answer['text'] = _recommend('ch-in')
    assert _send(client, 'which account?', place=place).status_code == 200
    assert _where() is None


@pytest.mark.parametrize('change', [
    {'surface': 'calendar'}, {'drawer': 'yes'}, {'drawer': False},
])
def test_the_drawer_mark_is_refused_anywhere_else(two_accounts, change):
    client, calls, answer, _ = two_accounts
    answer['text'] = _recommend('ch-in')
    response = _send(client, 'which account?', place={**DRAWER, **change})
    assert response.status_code == 400, response.get_json()
    assert calls == [] and _where() is None


def test_the_drawer_prompt_lets_the_model_return_an_account_and_no_other_screen_does(two_accounts):
    client, calls, answer, _ = two_accounts
    answer['text'] = _reply('Prose only.', None)
    assert _send(client, 'which account?', place=DRAWER).status_code == 200
    drawer = calls[-1]['prompt']
    assert '{"where": [{"channel_id"' in drawer
    assert _send(client, 'which account?', place={'surface': 'calendar', 'campaign_id': CID, 'piece_id': None}).status_code == 200
    assert '{"where"' not in calls[-1]['prompt']
