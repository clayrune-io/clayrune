"""Claude family limits share neither the provider gate nor each other's recovery."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from mc import allowance_state as al
from mc import provider_allowance


@pytest.fixture
def store(tmp_path, monkeypatch):
    import server
    from mc.blueprints import system_routes as system
    monkeypatch.setattr(system, '_save_system_status_to_disk', lambda: None)
    monkeypatch.setattr(system.state, '_LAST_SYSTEM_STATUS', {})
    path = tmp_path / 'allowance.json'
    al.wire(path)
    return path


def event(kind, status='rejected'):
    reset = datetime.now(timezone.utc) + timedelta(days=2)
    return {'type': 'rate_limit_event', 'rate_limit_info': {
        'status': status, 'rateLimitType': kind, 'resetsAt': int(reset.timestamp())}}


def test_fable_stream_floor_dispatch_and_provider_view(store):
    from mc.blueprints import system_routes, agent_routes
    msg = event('seven_day_overage_included')
    msg['rate_limit_info']['unifiedWindows'] = {
        'seven_day': {'utilization': 0.82, 'status': 'allowed_warning'},
        'seven_day_overage_included': {'utilization': 1, 'status': 'rejected'}}
    system_routes._capture_system_init(msg)
    for model in ('claude-fable-5-2', 'fable', 'claude-fable-5-1[1m]'):
        assert 'Fable is out of allowance' in agent_routes._allowance_refusal(
            'claude', model=model, user_initiated=True)
        assert al.display_text('claude', model)
    for model in ('sonnet', 'claude-opus-5-5', 'tier:best', 'haiku', ''):
        assert not agent_routes._allowance_refusal('claude', model=model, user_initiated=True)
        assert not al.display_text('claude', model)
    weekly = provider_allowance.build_weekly_usage({'seven_day': {'utilization': 82}}, None)
    view = provider_allowance.allowance_view('claude', weekly)
    assert view['used_percent'] == 82 and view['exhausted_record'] is None


def test_independent_windows_survive_success_and_restart(store):
    from mc.blueprints import system_routes
    capture = system_routes._capture_system_init
    capture(event('seven_day_overage_included'))
    capture(event('seven_day_opus'))
    capture(event('five_hour', 'allowed'))
    al.wire(store)
    assert al.is_exhausted('claude', 'opus') and al.is_exhausted('claude', 'fable')
    capture(event('seven_day_opus', 'allowed'))
    assert not al.is_exhausted('claude', 'opus') and al.is_exhausted('claude', 'fable')
    capture(event('seven_day'))
    assert al.is_exhausted('claude', 'sonnet') and al.is_exhausted('claude')
    capture(event('seven_day', 'allowed'))
    assert not al.is_exhausted('claude') and al.is_exhausted('claude', 'fable')
    al.clear_exhaustion('claude', include_models=True)
    assert not al.is_exhausted('claude', 'fable')


def test_existing_provider_record_reclassified_without_extending_reset(store):
    reset = datetime.now(timezone.utc) + timedelta(days=1)
    original = {'limit_kind': 'seven_day_overage_included', 'resets_at': reset.isoformat(),
                'recorded_at': datetime.now(timezone.utc).isoformat()}
    store.write_text(json.dumps({'claude': original}), encoding='utf8')
    al.wire(store)
    assert not al.get('claude') and al.get('claude/fable') == original
    assert not al.all_states() and json.loads(store.read_text()) == {'claude/fable': original}
    al.record_exhaustion('claude', limit_kind=original['limit_kind'],
                         resets_at=(reset - timedelta(days=2)).isoformat())
    assert not al.is_exhausted('claude', 'fable')


def test_event_reports_both_family_and_shared_rejection(store):
    from mc.blueprints import system_routes
    msg = event('seven_day_overage_included')
    msg['rate_limit_info']['unifiedWindows'] = {'seven_day': {
        'status': 'rejected', 'resetsAt': msg['rate_limit_info']['resetsAt']}}
    system_routes._capture_system_init(msg)
    assert al.is_exhausted('claude', 'haiku')
    recovered = event('seven_day', 'allowed')
    system_routes._capture_system_init(recovered)
    assert not al.is_exhausted('claude') and al.is_exhausted('claude', 'fable')
    recovered['rate_limit_info']['unifiedWindows'] = {
        'seven_day_overage_included': {'status': 'allowed_warning'}}
    system_routes._capture_system_init(recovered)
    assert not al.is_exhausted('claude', 'fable')


def test_allowed_overage_does_not_create_a_shared_refusal(store):
    msg = event('overage', 'allowed')
    msg['rate_limit_info'].update(isUsingOverage=True, unifiedWindows={
        'seven_day': {'status': 'rejected', 'resetsAt': msg['rate_limit_info']['resetsAt']}})
    al.observe_claude_windows(msg)
    assert not al.is_exhausted('claude')
