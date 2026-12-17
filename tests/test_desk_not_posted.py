import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Thread

import pytest
from werkzeug.serving import make_server

from mc import desk, desk_pieces, desk_post_ledger, desk_publish, desk_spend_guard, desk_tick
from mc import desk_unresolved_holds as holds, unattended
from mc.blueprints import desk_not_posted_routes, desk_routes, local_auth, secrets_routes
from tests.test_desk_tick import CID, NOW, campaign, edit_store, go, stored, version, world  # noqa: F401

REASON = 'Checked the account timeline for the text and attempted send time.'


@pytest.fixture
def unresolved(world):
    world.client.application.register_blueprint(desk_not_posted_routes.bp)
    campaign(world, how={'budget': {'source': 'own', 'amount': desk_spend_guard.X_POST_COST}})
    piece, vid = version(world)
    edit_store(lambda store: store['pieces'][piece]['versions'][0].update(state='unknown_outcome'))
    with desk_publish._lock:
        holds.keep(vid, CID, desk_spend_guard.X_POST_COST, 'X post')
    url = f'/api/desk/pieces/{piece}/versions/{vid}/not-posted'
    return piece, vid, url


def test_releases_once_and_keeps_an_audit_record(world, unresolved, monkeypatch):
    piece, vid, url = unresolved
    assert world.client.post(url, json={'reason': ' '}).status_code == 400
    assert holds.get(vid)
    response = world.client.post(url, json={'reason': REASON, 'by': 'agent', 'at': 'invented'})
    assert response.status_code == 200
    record = response.json['versions'][0]['notPosted']
    assert response.json['versions'][0]['state'] == 'not_posted'
    assert record == {'piece_id': piece, 'version_id': vid, 'account_id': 'ch-x', 'campaign_id': CID,
                      'by': 'human', 'at': record['at'], 'reason': REASON,
                      'released_amount': desk_spend_guard.X_POST_COST}
    assert record['at'] != 'invented' and desk._parse_dt(record['at'])
    assert holds.get(vid) is None
    assert desk_spend_guard.campaign_budget(CID)['remaining'] == desk_spend_guard.X_POST_COST
    assert desk_publish._read_store(strict=True)['not_posted'] == {vid: record}
    assert desk.list_ledger() == []

    with monkeypatch.context() as retry:
        retry.setattr(desk_publish, '_write_store', lambda _: pytest.fail('repeat rewrote the audit'))
        retry.setattr(desk, '_write_store', lambda _: pytest.fail('repeat rewrote the version'))
        assert world.client.post(url, json={'reason': 'Another reason'}).json == response.json

    assert desk_tick.run_once(NOW)['recovered'] == []
    with pytest.raises(desk_pieces.PieceError, match='not_posted'):
        go(world, piece, vid)


def test_refuses_agent_before_any_lookup(world, unresolved, monkeypatch):
    _, vid, url = unresolved
    monkeypatch.setattr(desk_routes, 'is_unattended_caller', unattended.is_unattended_caller)
    monkeypatch.setattr(unattended, 'agent_sessions', {'agent': {'status': 'running', 'trigger_type': 'dispatch'}})
    monkeypatch.setattr(desk_routes, '_require_human_passcode', secrets_routes._require_human_passcode)
    monkeypatch.setattr(local_auth, '_local_auth_is_configured', lambda: True)
    monkeypatch.setattr(local_auth, '_local_auth_try_passcode', lambda code: bool(code))
    client = world.client
    no_origin = client.post(url, json={'reason': REASON, 'by': 'human'})
    assert no_origin.status_code == 403 and 'unattended agent' in no_origin.json['error']
    origin_only = client.post(url, json={'reason': REASON}, headers={'Origin': 'http://localhost'})
    assert origin_only.status_code == 403 and origin_only.json['error'] == 'bad_passcode'
    assert holds.get(vid)


def test_agent_curl_gets_a_refusal(world, unresolved, monkeypatch):
    curl = shutil.which('curl')
    if curl is None:
        pytest.skip('curl is unavailable')
    _, vid, url = unresolved
    monkeypatch.setattr(desk_routes, 'is_unattended_caller', unattended.is_unattended_caller)
    monkeypatch.setattr(unattended, 'agent_sessions', {'agent': {'status': 'running', 'trigger_type': 'dispatch'}})
    server = make_server('127.0.0.1', 0, world.client.application)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        result = subprocess.run(
            [curl, '-sS', '-w', '\n%{http_code}', '-H', 'Content-Type: application/json',
             '-d', '{"reason":"checked the account"}', f'http://127.0.0.1:{server.server_port}{url}'],
            capture_output=True, check=True, text=True, timeout=5,
        )
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    assert result.stdout.endswith('\n403') and 'unattended agent' in result.stdout
    assert holds.get(vid)


@pytest.mark.parametrize('source', ['piece', 'publisher', 'unwritten'])
def test_preserves_hold_when_a_publication_receipt_exists(world, unresolved, monkeypatch, source):
    piece, vid, url = unresolved
    receipt = {'item_id': vid, 'post_id': '123'}
    if source == 'piece':
        edit_store(lambda store: store['pieces'][piece]['versions'][0].update(receipt=receipt))
    elif source == 'publisher':
        receipts = desk_publish._read_store(strict=True)
        receipts['receipts'][vid] = receipt
        desk_publish._write_store(receipts)
    else:
        monkeypatch.setattr(desk_post_ledger, '_unwritten', {vid: receipt})
    response = world.client.post(url, json={'reason': REASON})
    assert response.status_code == 409 and 'publication receipt' in response.json['error']
    assert holds.get(vid)
    assert stored(piece, vid)['state'] == 'unknown_outcome'
    assert 'not_posted' not in desk_publish._read_store(strict=True)


def test_concurrent_confirmations_return_one_record(world, unresolved):
    _, vid, url = unresolved

    def confirm(reason):
        return world.client.application.test_client().post(url, json={'reason': reason})

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(confirm, ['First operator reason', 'Second operator reason'])
    assert a.status_code == b.status_code == 200
    assert a.json == b.json
    assert holds.get(vid) is None
    assert desk_publish._read_store(strict=True)['not_posted'] == {vid: a.json['versions'][0]['notPosted']}


@pytest.mark.parametrize('broken_store', ['receipt', 'piece'])
def test_writes_can_be_retried_after_interruption(world, unresolved, monkeypatch, broken_store):
    piece, vid, url = unresolved

    def fail_write(_):
        raise OSError('disk unavailable')

    with monkeypatch.context() as failed:
        failed.setattr(desk_publish if broken_store == 'receipt' else desk, '_write_store', fail_write)
        assert world.client.post(url, json={'reason': REASON}).status_code == 503
    assert stored(piece, vid)['state'] == 'unknown_outcome'
    if broken_store == 'receipt':
        assert holds.get(vid)
    else:
        assert holds.get(vid) is None
        with pytest.raises(desk_pieces.PieceError, match='already marked as not posted'):
            desk_tick.report_posted(piece, vid, url='https://x.com/clayrune/status/123')
    response = world.client.post(url, json={'reason': 'Retried'})
    assert response.status_code == 200
    assert response.json['versions'][0]['notPosted']['reason'] == ('Retried' if broken_store == 'receipt' else REASON)
    assert holds.get(vid) is None


def test_can_settle_legacy_unknown_without_a_hold(world, unresolved):
    _, vid, url = unresolved
    desk_publish.release_unresolved(vid)
    response = world.client.post(url, json={'reason': REASON})
    assert response.status_code == 200
    assert response.json['versions'][0]['notPosted']['released_amount'] == 0
