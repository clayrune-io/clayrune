"""S5.3: a per-character rollover pin of 0 or less means "no pin".

The global setting treats 0 or less as "rollover off". A character pin of 0
or less used to become the 60,000 minimum, the most aggressive limit there
is, for any chat whose provider reports no floor (every non-Claude chat). The
same number meant opposite things at the two levels. It now means "this
character has no pin: use the global setting".
"""
import pytest

from mc import rollover_threshold as rt
from mc.rollover_threshold import threshold_with_reason

GLOBAL = 180_000


def _configs(pin):
    return [
        {'context_rollover_tokens': GLOBAL,
         'context_rollover_by_character': {'global:dave': pin}},
        {'context_rollover_tokens': GLOBAL,
         'context_rollover_overrides': [{'character': 'global:dave', 'tokens': pin}]},
    ]


@pytest.mark.parametrize('provider', ['codex', 'gemini', 'claude', '', None])
@pytest.mark.parametrize('pin', [0, -1, -100_000, '0', '-5'])
@pytest.mark.parametrize('shape', [0, 1])
def test_a_pin_of_zero_or_less_uses_the_global_setting(provider, pin, shape):
    session = {'character': 'global:dave', 'provider': provider}
    assert threshold_with_reason(session, _configs(pin)[shape]) == (GLOBAL, 'base')


@pytest.mark.parametrize('pin', [0, -1])
def test_it_is_not_logged_as_an_ignored_override(monkeypatch, pin):
    rt._log_ignored_override.cache_clear()
    rt._log_unusable_override.cache_clear()
    messages = []
    monkeypatch.setattr(rt, '_log', messages.append)
    for provider in ('codex', 'claude'):
        threshold_with_reason({'character': 'global:dave', 'provider': provider},
                              _configs(pin)[0])
    assert messages == []


def test_a_pin_of_zero_with_a_known_floor_uses_the_global_setting():
    session = {'character': 'global:dave', 'provider': 'codex', '_mt_fresh_floor': 50_000}
    assert threshold_with_reason(session, _configs(0)[0]) == (GLOBAL, 'base')


def test_a_less_specific_target_still_applies_under_an_empty_pin():
    # "No pin" for the character does not switch off a model target.
    config = {'context_rollover_tokens': GLOBAL,
              'context_rollover_overrides': [
                  {'character': 'global:dave', 'tokens': 0},
                  {'model': 'gpt-6', 'tokens': 240_000}]}
    session = {'character': 'global:dave', 'provider': 'codex', 'model': 'gpt-6'}
    assert threshold_with_reason(session, config) == (240_000, 'override:model')


def test_a_positive_pin_still_applies_for_a_provider_with_no_floor():
    session = {'character': 'global:dave', 'provider': 'codex'}
    assert threshold_with_reason(session, _configs(100_000)[0]) == (100_000, 'override:character')
    # A small positive pin is still raised to the minimum, as before.
    assert threshold_with_reason(session, _configs(1)[0]) == (60_000, 'override:character')


def test_the_global_setting_at_zero_still_means_off():
    session = {'character': 'global:dave', 'provider': 'codex'}
    config = {'context_rollover_tokens': 0,
              'context_rollover_by_character': {'global:dave': 0}}
    assert threshold_with_reason(session, config) == (0, 'disabled')


def test_a_target_with_no_character_is_left_as_it_was():
    # Out of scope for S5.3: a model-only target of 0 keeps its old result.
    config = {'context_rollover_tokens': GLOBAL,
              'context_rollover_overrides': [{'model': 'gpt-6', 'tokens': 0}]}
    session = {'character': 'global:dave', 'provider': 'codex', 'model': 'gpt-6'}
    assert threshold_with_reason(session, config) == (60_000, 'override:model')
