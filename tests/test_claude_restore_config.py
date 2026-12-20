"""CLAUDE_CODE_RESTORE_CONFIG_FROM_BACKUP for unattended Claude launches (2026-12-17).

Claude Code 2.1.348: with the variable set, `claude -p` restores a damaged
~/.claude.json from its newest good backup instead of exiting. Mirrors
CLAUDE_CODE_RETRY_WATCHDOG (tests/test_claude_retry_watchdog.py): set for the
fence's unattended trigger types only, never for an attended chat, never over an
explicit operator value, independent of the fence switch.
"""
import pytest

from mc import launch_marker
from mc.launch_marker import launch_env
from steward import fence

VAR = 'CLAUDE_CODE_RESTORE_CONFIG_FROM_BACKUP'


def test_constant_is_the_documented_name():
    assert launch_marker.RESTORE_CONFIG_ENV == VAR


@pytest.mark.parametrize('trigger_type', sorted(fence._UNATTENDED_TRIGGER_TYPES))
def test_set_for_every_unattended_trigger_type(trigger_type, monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    env = launch_env(trigger_type)
    assert env[VAR] == '1'
    assert env[launch_marker.RETRY_WATCHDOG_ENV] == '1'  # composed, not replacing


@pytest.mark.parametrize('trigger_type', ['manual', '', None, 'some_future_type'])
def test_not_set_for_attended_or_unknown(trigger_type, monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    assert VAR not in launch_env(trigger_type)


@pytest.mark.parametrize('value', ['0', '1', 'false'])
def test_explicit_operator_value_is_respected(value, monkeypatch):
    monkeypatch.setenv(VAR, value)
    assert launch_env('schedule')[VAR] == value


def test_empty_operator_value_counts_as_unset(monkeypatch):
    monkeypatch.setenv(VAR, '')
    assert launch_env('schedule')[VAR] == '1'


def test_attended_launch_keeps_an_operator_value_it_inherited():
    # Not stripped like the launch marker: an operator who exported it wants it.
    assert launch_env('manual', base={VAR: '1'})[VAR] == '1'


def test_does_not_depend_on_the_fence_switch(monkeypatch):
    from mc import state
    monkeypatch.delenv(VAR, raising=False)
    monkeypatch.setitem(state.CONFIG, 'fence_unattended_enabled', False)
    env = launch_env('schedule')
    assert env[VAR] == '1' and launch_marker.LAUNCH_MARKER_ENV not in env


def test_helper_does_not_mutate_the_server_environment(monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    launch_env('schedule')
    assert VAR not in launch_marker.os.environ
