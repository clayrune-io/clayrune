"""Secrets a page shows are masked before /api/browser/read or the element
picker hands the page to an agent (mc/browser_read_redact.py).

Pure envelope tests: canned js_result shaped like the real reader's, no
Chromium, no network. Token strings are built at runtime so this file does not
itself look like a leaked key to a scanner.
"""
from __future__ import annotations

import pytest

from mc import state
from mc import browser_read_redact as rr
from mc.blueprints import browser_routes as br
from mc.blueprints import browser_pick_routes as pick

ANT = 'sk-' + 'ant-api03-' + 'Q' * 40
GHP = 'ghp' + '_' + 'a1B2c3D4e5' * 4
AKIA = 'AKIA' + 'IOSFODNN7EXAMPLE'
URL = 'https://console.example.com/settings/keys'


def _js(text, title='Settings'):
    return {'content_type': 'text/html', 'title': title,
            'runs': [{'text': text, 'hidden': None}]}


@pytest.fixture(autouse=True)
def _config(monkeypatch):
    monkeypatch.setattr(state, 'CONFIG', dict(state.CONFIG))
    state.CONFIG.pop(rr.CONFIG_KEY, None)
    yield


@pytest.mark.parametrize('token', [ANT, GHP, AKIA])
def test_token_on_page_is_masked_and_counted(token):
    body, status = br._build_read_envelope(URL, _js(f'Your key: {token} (copy it now)'))
    assert status == 200
    text = body['content']['text']
    assert token not in text
    assert rr.TOKEN_MARKER in text
    assert text.startswith('Your key: ') and text.endswith(' (copy it now)')
    assert body['secrets_masked'] == 1
    assert token not in repr(body)


def test_several_tokens_and_title_are_counted():
    body, _ = br._build_read_envelope(URL, _js(f'{ANT}\n{GHP}\n{AKIA}', title=f'key {AKIA}'))
    for t in (ANT, GHP, AKIA):
        assert t not in repr(body)
    assert body['secrets_masked'] == 4


def test_ordinary_page_is_unchanged():
    page = ('Pricing: Pro is $20/month. Ask sk-ills team at desk 4. '
            'Commit 48d817a2 merged; AKIA is a prefix name. Bearer of good news.')
    body, _ = br._build_read_envelope(URL, _js(page))
    assert body['content']['text'] == page
    assert body['title'] == 'Settings'
    assert body['secrets_masked'] == 0


def test_setting_off_returns_token_verbatim():
    state.CONFIG[rr.CONFIG_KEY] = False
    body, _ = br._build_read_envelope(URL, _js(f'Your key: {ANT}', title=GHP))
    assert ANT in body['content']['text']
    assert body['title'] == GHP
    assert body['secrets_masked'] == 0


def test_mask_runs_before_truncation(monkeypatch):
    # A cut through the key must not leave a partial, unmatched key behind.
    prefix = 'x ' * 10
    monkeypatch.setattr(br, '_READ_MAX_CHARS', len(prefix) + 20)
    body, _ = br._build_read_envelope(URL, _js(prefix + ANT))
    assert 'Q' * 10 not in body['content']['text']
    assert body['secrets_masked'] == 1


def test_dispensed_vault_value_is_masked_by_name(monkeypatch):
    from mc import secrets_store
    value = 'plain-looking-vault-value-9f3k2'
    monkeypatch.setattr(secrets_store, 'dispensed_values', lambda: [(value, 'stripe_admin')])
    body, _ = br._build_read_envelope(URL, _js(f'pw: {value}'))
    assert value not in body['content']['text']
    assert '[redacted:stripe_admin]' in body['content']['text']
    assert body['secrets_masked'] == 1


def _pick_js(text, html):
    d = _js(text)
    d.update({'html': html, 'tag': 'input', 'selector': '#key', 'styles': {}})
    return d


def test_pick_masks_text_and_html():
    body, status = pick.build_pick_envelope(
        URL, _pick_js(f'key {GHP}', f'<input id="key" value="{ANT}">'))
    assert status == 200
    assert GHP not in body['content']['text']
    assert ANT not in body['content']['html']
    assert body['secrets_masked'] == 2


def test_pick_setting_off_returns_verbatim():
    state.CONFIG[rr.CONFIG_KEY] = False
    body, _ = pick.build_pick_envelope(
        URL, _pick_js(f'key {GHP}', f'<input value="{ANT}">'))
    assert GHP in body['content']['text']
    assert ANT in body['content']['html']
    assert body['secrets_masked'] == 0


def test_setting_is_saveable_and_defaults_on():
    from mc.blueprints import settings_routes
    src = open(settings_routes.__file__, encoding='utf-8').read()
    assert "'browser_read_redact_secrets'" in src
    assert rr.enabled() is True


# ── Bearer/Basic: credentials masked, prose kept (Quill, 2026-11-03) ─────────
import pytest as _pytest  # noqa: E402

from mc import browser_read_redact as _brr  # noqa: E402

_PROSE = [
    'Basic responsibilities include triage',
    'Basic\ninternationalization support',
    'Bearer authentication-is-required',
    'Basic plan $10/mo',
    'Pro tier, Basic tier',
    'our task-management-dashboard',
]
_CREDENTIALS = [
    ('Authorization: Bearer abcdefghijklmnopqrstuvwxyz', 'Authorization: [redacted:token]'),
    ('Authorization: Basic dXNlcjpwYXNzd29yZA==', 'Authorization: [redacted:token]'),
    ('Use Bearer abcd1234efgh5678ijkl here', 'Use [redacted:token] here'),
    ('sk-ant-api03-abcdefghijklmnopqrstuv', '[redacted:token]'),
    ('ghp_abcdefghijklmnopqrstuvwxyz0123', '[redacted:token]'),
    ('Basic\nsk-ant-api03-abcdefghijklmnopqrstuv', 'Basic\n[redacted:token]'),
]


@_pytest.mark.parametrize('text', _PROSE)
def test_bearer_basic_prose_is_not_masked(text):
    assert _brr.mask(text) == (text, 0)


@_pytest.mark.parametrize('text,expected', _CREDENTIALS)
def test_bearer_basic_credentials_are_masked(text, expected):
    assert _brr.mask(text) == (expected, 1)


def test_desk_connect_pattern_keeps_its_wider_bearer_match():
    from mc.desk_connect.parameter_schema import TOKEN_PREFIXES
    assert TOKEN_PREFIXES.search('Bearer authentication-is-required')
