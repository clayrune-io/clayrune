"""Tier fallback policy through the shared dispatcher."""

from types import SimpleNamespace

import pytest

from mc import allowance_state as allowance
from mc import engine_fallback, engine_tier_fallback as tier


@pytest.fixture
def dispatch(monkeypatch, tmp_path):
    from mc.blueprints import agent_routes as routes

    project = {'id': 'p1', 'name': 'Test', 'project_path': str(tmp_path)}
    monkeypatch.setattr(allowance, '_STATE', {})
    monkeypatch.setattr(allowance, '_save', lambda: None)
    monkeypatch.setattr(allowance, '_LAST_PROBE', {})
    monkeypatch.setattr(routes, 'load_project', lambda _: project)
    monkeypatch.setattr(routes, '_model_quota_blocked', lambda *_: '')
    monkeypatch.setattr(routes, '_newer_memory_unit_exists', lambda *_: False)
    monkeypatch.setattr(routes, '_log_agent_activity', lambda *_: None)
    monkeypatch.setattr(routes, '_notify_push', lambda **_: None)
    monkeypatch.setattr(routes, '_maybe_isolate_worktree', lambda *_: ('', False))
    monkeypatch.setattr(routes, '_dispatch_clock_task', lambda _p, _id, task, _sid: task)
    monkeypatch.setitem(routes.state.CONFIG, 'engine_fallback_order', [])
    monkeypatch.setitem(routes.state.CONFIG, tier.CONFIG_KEY, 'ask')
    return routes


def test_claude_ladder_skips_exhausted_family(dispatch):
    assert tier.next_lower('claude', 'claude-fable-5-2') == 'opus'
    assert tier.next_lower('claude', 'claude-opus-5-5') == 'sonnet'
    assert tier.next_lower('claude', 'sonnet') == ''
    allowance.record_exhaustion('claude', limit_kind='seven_day_opus')
    assert tier.next_lower('claude', 'claude-fable-5-1[1m]') == 'sonnet'
    allowance.record_exhaustion('claude', limit_kind='five_hour')
    assert tier.next_lower('claude', 'fable') == ''


def test_codex_uses_runtime_heads_and_skips_unavailable_model(dispatch, monkeypatch):
    heads = {'best': 'gpt-next-astra', 'balanced': 'gpt-next-sol', 'fast': 'gpt-next-luna'}
    runtime = SimpleNamespace(
        latest_for=heads.__getitem__,
        tier_family=lambda model: {'astra': 'best', 'sol': 'balanced', 'luna': 'fast'}.get(
            model.split('-')[-1], ''),
    )
    monkeypatch.setattr(tier, 'get_runtime', lambda _: runtime)
    assert tier.next_lower('codex', 'gpt-old-astra') == 'gpt-next-sol'
    assert tier.next_lower('codex', 'gpt-next-sol') == 'gpt-next-luna'
    assert tier.next_lower('codex', 'gpt-next-luna') == ''
    assert tier.next_lower('codex', 'custom') == ''
    assert tier.next_lower('gemini', 'gemini-pro') == ''
    assert tier.next_lower('codex', 'gpt-old-astra', quota_blocked=lambda p, m: (
        'blocked' if m == 'gpt-next-sol' else '')) == 'gpt-next-luna'
    allowance.record_exhaustion('codex', limit_kind='usage_limit')
    assert tier.next_lower('codex', 'gpt-next-astra') == ''


@pytest.mark.parametrize('trigger, metadata', [
    ('manual', {}), ('schedule', {}), ('workflow', {}), ('hivemind', {}),
    ('dispatch', {}), ('manual', {'notify_session': 'spawner'}),
])
def test_ask_blocks_pinned_fable_and_only_offers_buttons_to_chat(dispatch, monkeypatch, trigger, metadata):
    allowance.record_exhaustion('claude', limit_kind='seven_day_overage_included',
                                resets_at_display='Dec 9, 2026 3:00 PM')
    if trigger == 'manual' and not metadata:
        monkeypatch.setitem(dispatch.state.CONFIG, 'engine_fallback_order', [{'provider': 'codex'}])
        monkeypatch.setattr(dispatch, '_apply_engine_fallback', lambda *_a, **_kw: pytest.fail(
            'cross-provider fallback bypassed consent'))
    monkeypatch.setattr(dispatch, '_resolve_character', lambda *_a, **_kw: (
        {'name': 'fenn', 'engine': {'provider': 'claude', 'model': 'claude-fable-5-2'}}, ''))
    with pytest.raises(engine_fallback.EngineFallbackBlocked) as exc:
        dispatch._dispatch_agent_internal('p1', 'Do the work', character='project:fenn',
                                          trigger_type=trigger, **metadata)
    payload = exc.value.payload
    if trigger == 'manual' and not metadata:
        assert payload['tier_fallback'] == {
            'provider': 'claude', 'model': 'opus',
            'prompt': 'Fable limit reached (resets Dec 9, 2026 3:00 PM). Continue on opus?',
        }
    else:
        assert 'tier_fallback' not in payload
        assert 'To continue on opus, set Model tier fallback to Automatic' in payload['error']


@pytest.mark.parametrize('block', ['allowance', 'model-quota'])
def test_unattended_ask_walks_the_configured_vendors_before_refusing(dispatch, monkeypatch, block):
    model = 'claude-fable-5-2'
    if block == 'allowance':
        allowance.record_exhaustion('claude', limit_kind='seven_day_overage_included')
    else:
        monkeypatch.setattr(dispatch, '_model_quota_blocked', lambda _provider, selected: (
            'model quota exceeded' if selected == model else ''))
    monkeypatch.setitem(dispatch.state.CONFIG, 'engine_fallback_order', [{'provider': 'codex'}])
    monkeypatch.setattr(dispatch, '_provider_available_for_fallback', lambda _provider: True)
    launches = []
    monkeypatch.setattr(dispatch, '_dispatch_via_runtime', lambda *_a, **kw: launches.append(kw) or 'sid')
    kwargs = dict(provider_override='claude', model_override=model, trigger_type='schedule')
    assert dispatch._dispatch_agent_internal('p1', 'Do the work', **kwargs) == 'sid'
    call, = launches
    assert call['provider_name'] == call['engine_fallback']['to'] == 'codex'
    assert 'To continue on opus' not in call['engine_fallback']['reason']

    monkeypatch.setattr(dispatch, '_provider_available_for_fallback', lambda _provider: False)
    with pytest.raises(engine_fallback.EngineFallbackBlocked, match='To continue on opus') as exc:
        dispatch._dispatch_agent_internal('p1', 'Do the work', **kwargs)
    assert 'tier_fallback' not in exc.value.payload


@pytest.mark.parametrize('mode, expected_provider', [('auto', 'codex'), ('off', 'gemini')])
def test_auto_falls_back_before_cross_vendor_and_off_keeps_cross_vendor(
        dispatch, monkeypatch, mode, expected_provider):
    runtime = tier.get_runtime('codex')
    requested, lower = runtime.latest_for('balanced'), runtime.latest_for('fast')
    monkeypatch.setitem(dispatch.state.CONFIG, tier.CONFIG_KEY, mode)
    monkeypatch.setitem(dispatch.state.CONFIG, 'engine_fallback_order', [{'provider': 'gemini'}])
    monkeypatch.setattr(dispatch, '_provider_available_for_fallback', lambda _: True)
    monkeypatch.setattr(dispatch, '_model_quota_blocked', lambda provider, model: (
        'model quota exceeded' if provider == 'codex' and model == requested else ''))
    activity, notifications, launches = [], [], []
    monkeypatch.setattr(dispatch, '_log_agent_activity', lambda *event: activity.append(event))
    monkeypatch.setattr(dispatch, '_notify_push', lambda **event: notifications.append(event))

    def launch(_project, task, **kwargs):
        launches.append((task, kwargs))
        return 'sid'

    monkeypatch.setattr(dispatch, '_dispatch_via_runtime', launch)
    assert dispatch._dispatch_agent_internal('p1', 'Do the work', provider_override='codex',
                                             model_override=requested) == 'sid'
    task, setup = launches[0]
    assert task == 'Do the work' and setup['provider_name'] == expected_provider
    record = setup['engine_fallback']
    if mode == 'auto':
        assert setup['model_override'] == lower
        assert record['kind'] == 'tier' and record['from'] == requested and record['to'] == lower
        assert setup['display_task'].startswith(f'[Tier fallback: {requested} → {lower}')
        assert notifications[0]['title'] == 'Tier fallback'
    else:
        assert record['to'] == 'gemini' and notifications[0]['title'] == 'Engine fallback'
    assert len(activity) == len(notifications) == 1


def test_confirmed_model_that_becomes_blocked_never_crosses_vendors(dispatch, monkeypatch):
    runtime = tier.get_runtime('codex')
    selected = runtime.latest_for('fast')
    monkeypatch.setitem(dispatch.state.CONFIG, tier.CONFIG_KEY, 'auto')
    monkeypatch.setitem(dispatch.state.CONFIG, 'engine_fallback_order', [{'provider': 'gemini'}])
    monkeypatch.setattr(dispatch, '_model_quota_blocked', lambda _p, model: (
        'model quota exceeded' if model == selected else ''))
    monkeypatch.setattr(dispatch, '_apply_engine_fallback', lambda *_a, **_kw: pytest.fail(
        'the one-time model choice crossed providers'))
    with pytest.raises(engine_fallback.EngineFallbackBlocked, match='model quota exceeded'):
        dispatch._dispatch_agent_internal('p1', 'Do the work', provider_override='codex',
                                          model_override=selected, tier_fallback_once=True)
