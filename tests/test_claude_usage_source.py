"""Observe Claude CLI allowance without asking the vendor for a sample."""

from datetime import datetime, timezone

import pytest

from mc import claude_usage_source as usage, provider_allowance, state


NOW = 1797550000


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(usage, '_STREAM_WINDOWS', {})
    monkeypatch.setattr(usage, '_runner_cache', ('', 0, {}))
    monkeypatch.setitem(state.CONFIG, 'claude_usage_source', 'local')
    monkeypatch.setattr(usage.time, 'time', lambda: NOW)


def test_claude_stream_reaches_allowance_view_without_io(monkeypatch):
    from mc.blueprints import system_routes

    monkeypatch.setattr(system_routes, '_save_system_status_to_disk', lambda: None)
    monkeypatch.setattr(system_routes.state, '_LAST_SYSTEM_STATUS', {})
    monkeypatch.setattr(system_routes._allowance_state, 'observe_claude_windows', lambda _: None)
    monkeypatch.setattr(usage.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('network'))
    system_routes._capture_system_init({
        'type': 'rate_limit_event',
        'rate_limit_info': {
            'rateLimitType': 'five_hour', 'status': 'allowed', 'resetsAt': NOW + 600,
            'utilization': 0,
            'unifiedWindows': {
                'seven_day': {'resetsAt': NOW + 86400, 'utilization': 0.375},
                'seven_day_overage_included': {'resetsAt': NOW + 86400, 'utilization': 0.8},
            },
        },
    })
    limits = usage.read_usage_limits()
    assert limits['five_hour']['utilization'] == 0
    assert limits['seven_day_overage_included']['utilization'] == 80
    view = provider_allowance.allowance_view('claude',
                                            provider_allowance.build_weekly_usage(limits, None))
    assert view['used_percent'] == 37.5
    assert view['source'] == 'claude_stream'
    assert view['sampled_at'] == datetime.fromtimestamp(NOW, timezone.utc).isoformat()


@pytest.mark.parametrize('invalid', [None, True, -0.1, 3, '0.5', float('nan')])
def test_status_or_invalid_utilization_never_synthesizes_a_percent(invalid):
    usage.observe_stream({'rateLimitType': 'seven_day', 'status': 'rejected',
                          'resetsAt': NOW + 100, 'utilization': invalid})
    assert usage.read_usage_limits() is None
    view = provider_allowance.allowance_view('claude', {})
    assert view['used_percent'] is None and view['sampled_at'] is None


@pytest.mark.parametrize('age, reset', [(100, 100), (901, 86400)])
def test_reset_or_stale_stream_sample_disappears(monkeypatch, age, reset):
    usage.observe_stream({'rateLimitType': 'seven_day', 'resetsAt': NOW + reset,
                          'utilization': 0.6})
    assert usage.read_usage_limits()['seven_day']['utilization'] == 60
    monkeypatch.setattr(usage.time, 'time', lambda: NOW + age)
    assert usage.read_usage_limits(refresh=True) is None


def test_runner_rejects_login_file_before_open(monkeypatch, tmp_path):
    path = tmp_path / '.credentials.json'
    monkeypatch.setattr(usage.Path, 'open', lambda *a, **k: pytest.fail('opened login file'))
    monkeypatch.setitem(state.CONFIG, 'claude_usage_source', 'runner')
    monkeypatch.setitem(state.CONFIG, 'claude_usage_runner_doc', str(path))
    assert usage.read_usage_limits() is None
