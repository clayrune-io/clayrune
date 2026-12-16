"""Validated project lead check-in preferences and current engine support."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from mc import characters, engine_selection, state
from mc.agent_mail_target import MAIL_WAKE_PROVIDERS

DEFAULT_INTERVAL = 180
DEFAULT_EMAIL_LIMIT = 3
DEFAULT_START = 8
DEFAULT_END = 20
CHANNELS = ('chat', 'email', 'both')
KEYS = frozenset({'checkin_enabled', 'checkin_interval_minutes', 'checkin_start_hour',
                  'checkin_end_hour', 'checkin_channel', 'checkin_email_limit'})
FENCED = frozenset({'claude', 'codex', 'gemini', 'qwen'})
ENGINE_NAME = {'claude': 'Claude', 'codex': 'Codex', 'gemini': 'Gemini', 'qwen': 'Qwen',
               'aider': 'Aider', 'opencode': 'OpenCode', 'goose': 'Goose', 'kiro': 'Kiro'}


@dataclass(frozen=True)
class Settings:
    enabled: bool
    interval: int
    start: int
    end: int
    channel: str
    email_limit: int


@dataclass(frozen=True)
class Capability:
    provider: str = ''
    checkin_reason: str = ''
    email_reason: str = ''
    mail_supported: bool = True


def settings(project: Mapping[str, Any]) -> Settings:
    def number(key: str, default: int, low: int, high: int) -> int:
        value = project.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'{key} must be a whole number from {low} to {high}')
        return value

    enabled = project.get('checkin_enabled', False)
    if type(enabled) is not bool:
        raise ValueError('checkin_enabled must be true or false')
    interval = number('checkin_interval_minutes', DEFAULT_INTERVAL, 30, 720)
    start = number('checkin_start_hour', DEFAULT_START, 0, 23)
    end = number('checkin_end_hour', DEFAULT_END, 1, 24)
    if start >= end:
        raise ValueError('Waking hours must end after they start')
    channel = project.get('checkin_channel', 'both')
    if channel not in CHANNELS:
        raise ValueError('Choose chat, email, or both for check-in delivery')
    return Settings(enabled, interval, start, end, channel,
                    number('checkin_email_limit', DEFAULT_EMAIL_LIMIT, 0, 24))


def capability(project: dict[str, Any], provider: str = '') -> Capability:
    ref = project.get('default_character') or ''
    if not isinstance(ref, str) or ':' not in ref:
        return Capability(checkin_reason='Choose a default agent type to enable lead check-ins.')
    scope, name = ref.split(':', 1)
    meta = characters.read_character(scope, name, project.get('project_path'),
                                     project_id=project.get('id'), include_body=False)
    if not meta:
        return Capability(checkin_reason='The selected default agent type is missing.')
    if not provider:
        try:
            provider, _ = engine_selection.resolve_provider(
                state.CONFIG, project, character=meta.get('engine'), legacy_default='claude')
        except engine_selection.EngineSelectionError:
            return Capability(checkin_reason='The lead agent’s engine is unavailable.')
    label = ENGINE_NAME.get(provider, provider)
    if provider not in FENCED:
        return Capability(provider, f'Check-ins unavailable because {label} has no verified unattended fence yet.')
    if not state.CONFIG.get('fence_unattended_enabled', True):
        return Capability(provider, 'Enable the unattended fence in Settings to run lead check-ins.')
    if provider not in MAIL_WAKE_PROVIDERS:
        return Capability(provider, email_reason=(
            f'Email follow-up unavailable because {label} chats cannot be woken by a mail reply yet.'),
            mail_supported=False)
    if state.CONFIG.get('agent_mail_outbound_enabled') is not True:
        return Capability(provider, email_reason='Enable outbound Agent-mail in Settings to use email follow-up.')
    return Capability(provider)


def validate(project: dict[str, Any], changes: dict[str, Any]) -> None:
    candidate = {**project, **changes}
    value = settings(candidate)
    if value.enabled:
        support = capability(candidate)
        if support.checkin_reason:
            raise ValueError(support.checkin_reason)
        # Both remains the default even with no configured transport. It can
        # publish in chat while mail is unavailable.
        if value.channel == 'email' and support.email_reason:
            raise ValueError(support.email_reason)
        if changes.get('checkin_channel') == 'both' and not support.mail_supported:
            raise ValueError(support.email_reason)
