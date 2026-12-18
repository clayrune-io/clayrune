"""Desk spend accounting at the platform create boundary."""

import pytest

from mc import desk_post_ledger as _post_ledger
from mc import desk_publish as _publish
from mc import desk_spend_guard as _spend
from mc import desk_tick as _tick
from mc import desk_unresolved_holds as _holds
from tests.test_desk_publish_media import api  # noqa: F401 (fixture)
from tests.test_desk_tick import CID, NOW, campaign, go, stored, version, world  # noqa: F401 (fixture)


def test_a_crash_before_create_keeps_the_hold_through_tick_recovery(world, api, monkeypatch):
    class ProcessStopped(BaseException):
        pass

    def stop_before_create(*args, **kwargs):
        raise ProcessStopped

    campaign(world, how={'budget': {'source': 'own', 'amount': _spend.X_POST_COST}})
    piece, vid = version(world)
    with monkeypatch.context() as stopped:
        stopped.setattr(_publish, '_send_x', stop_before_create)
        with pytest.raises(ProcessStopped):
            go(world, piece, vid)
    assert stored(piece, vid)['state'] == 'sending'
    assert api.tweets == []

    _spend._reservations.clear()
    assert _tick.run_once(NOW)['recovered'] == [(vid, 'unknown_outcome')]
    assert _holds.total(CID) == _spend.X_POST_COST
    second, second_version = version(world, piece='p2', vid='v2', body='After the crash.')
    result = go(world, second, second_version)
    assert result['state'] == 'failed' and result['failure']['code'] == 'campaign_budget'
    assert api.tweets == []

    _publish.release_unresolved(vid)
    assert go(world, second, second_version)['state'] == 'submitted'
    assert len(api.tweets) == 1


@pytest.mark.parametrize('status', [201, 403])
def test_the_create_has_a_durable_hold_and_confirmed_outcomes_release_it(world, api, status):
    campaign(world, how={'budget': {'source': 'own', 'amount': _spend.X_POST_COST}})
    piece, vid = version(world)
    budgets_at_create = []

    def observe_create(route):
        if route.endswith('/2/tweets'):
            budgets_at_create.append((_holds.total(CID), _spend.campaign_budget(CID)['reserved']))

    api.on_call = observe_create
    if status == 403:
        api.fail['https://api.x.com/2/tweets'] = status
    assert go(world, piece, vid)['state'] == ('submitted' if status == 201 else 'failed')
    assert budgets_at_create == [(_spend.X_POST_COST, _spend.X_POST_COST)]
    assert _holds.get(vid) is None
    budget = _spend.campaign_budget(CID)
    assert budget['reserved'] == 0
    assert budget['spent'] == (_spend.X_POST_COST if status == 201 else 0)


def test_a_hold_write_failure_refuses_create(world, api, monkeypatch):
    campaign(world, how={'budget': {'source': 'own', 'amount': _spend.X_POST_COST}})
    piece, vid = version(world)

    def fail_write(store):
        raise OSError('hold write failed')

    monkeypatch.setattr(_publish, '_write_store', fail_write)
    result = go(world, piece, vid)
    # MC-1254: nothing was sent, so the approval is kept and it is tried again
    assert result['state'] == 'approved' and result['recovery']['kind'] == 'retry'
    assert 'hold write failed' in result['recovery']['line']
    assert api.tweets == [] and _holds.get(vid) is None
    assert _spend.campaign_budget(CID)['reserved'] == 0


@pytest.mark.parametrize('restart', [False, True], ids=['same-process', 'restarted'])
def test_a_failed_receipt_write_leaves_the_hold_until_repair(world, api, monkeypatch, restart):
    monkeypatch.setattr(_post_ledger, '_unwritten', {})
    campaign(world, how={'budget': {'source': 'own', 'amount': 0.05}})
    piece, vid = version(world)
    write = _publish._write_store

    def fail_receipt_write(store):
        if vid in store['receipts']:
            raise OSError('receipt write failed')
        write(store)

    with monkeypatch.context() as broken:
        broken.setattr(_publish, '_write_store', fail_receipt_write)
        assert go(world, piece, vid)['state'] == 'sending'
        assert len(api.tweets) == 1 and _publish.get_receipt(vid) is None
        assert _holds.total(CID) == _spend.X_POST_COST
        budget = _spend.campaign_budget(CID)
        assert budget['spent'] == _spend.X_POST_COST and budget['reserved'] == 0
        assert _tick.run_once(NOW)['recovered'] == [(vid, 'sending')]

    if restart:
        _post_ledger._unwritten.clear()
        assert _tick.run_once(NOW)['recovered'] == [(vid, 'unknown_outcome')]
        assert _holds.total(CID) == _spend.X_POST_COST
        assert _spend.campaign_budget(CID)['spent'] == 0
        return

    assert _tick.run_once(NOW)['recovered'] == [(vid, 'verified_published')]
    assert _publish.get_receipt(vid)
    assert _holds.get(vid) is None
    assert _spend.campaign_budget(CID)['spent'] == _spend.X_POST_COST
