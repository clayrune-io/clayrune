"""Desk v1 (MC-977, R0 plan T0a) — the `desk_v1` flag + `user_timezone`.

Desk v1 is ON by default as of the 2026-10-16 rollout, with an explicit
opt-out restoring the legacy Desk. This pins that config contract
(the JS-side behaviour — `openDesk()` branching,
every v1 route rendering, Back — is covered by
`tools/smoke/desk-v1-harness.mjs`, which actually boots the page):

1. `server.py`'s `_load_config()` defaults `desk_v1` to `True` and
   `user_timezone` to `''` when no config.json exists yet.
2. Both keys are on the Settings panel's editable surface
   (`mc/blueprints/settings_routes.py::_CONFIG_EDITABLE_KEYS`) — otherwise the
   toggle added to `static/js/settings-drill.js` would PUT a key the server
   silently drops.
3. `GET`/`PUT /api/config` round-trip both keys like any other editable
   setting, persisting to config.json.

Reuses the `ctx` fixture shape from `tests/test_settings_routes.py`
(module-only patches — CONFIG_PATH/SETTINGS_PATH/PROJECTS_BASE point at tmp,
`state.CONFIG` + `state.agent_sessions` snapshotted and restored — the
Phase-0 test-port rule: patch `mc.blueprints.settings_routes.*`, never
`server.*`).
"""
import ast
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

SERVER = PROJECT_ROOT / 'server.py'


def _server_config_defaults():
    """The literal `defaults` dict from server.py's `_load_config`, parsed
    with `ast` rather than imported — same technique as
    `test_memory_doc_config.py::_server_defaults` — so a test about the
    DEFAULTS dict can't be fooled by a config.json already on disk merging
    something else in ahead of it."""
    tree = ast.parse(SERVER.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == '_load_config':
            for stmt in ast.walk(node):
                if (isinstance(stmt, ast.Assign)
                        and any(getattr(t, 'id', '') == 'defaults' for t in stmt.targets)
                        and isinstance(stmt.value, ast.Dict)):
                    out = {}
                    for k, v in zip(stmt.value.keys, stmt.value.values):
                        if not isinstance(k, ast.Constant):
                            continue
                        try:
                            out[k.value] = ast.literal_eval(v)
                        except Exception:
                            pass
                    return out
    raise AssertionError('could not find _load_config defaults dict in server.py')


def test_load_config_defaults_desk_v1_on_and_timezone_blank():
    defaults = _server_config_defaults()
    assert defaults['desk_v1'] is True
    assert defaults['user_timezone'] == ''


@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    import server  # noqa: F401  (registers the blueprint + runs wire() on import)
    from mc import state
    from mc.blueprints import local_auth as la
    from mc.blueprints import settings_routes as sr

    monkeypatch.setattr(la, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')

    settings_path = tmp_path / 'settings.json'
    config_path = tmp_path / 'config.json'
    projects_base = tmp_path / 'projects_base'
    projects_base.mkdir()
    monkeypatch.setattr(sr, 'SETTINGS_PATH', settings_path)
    monkeypatch.setattr(sr, 'CONFIG_PATH', config_path)
    monkeypatch.setattr(sr, 'PROJECTS_BASE', projects_base)
    # MC-995: PUT /api/config now also requires the retyped dashboard passcode.
    # Bypassed here as in test_settings_routes.py; the real gate is exercised
    # in tests/test_human_proof_guard.py.
    monkeypatch.setattr(sr, '_require_human_passcode', lambda data: None)

    cfg_snapshot = dict(state.CONFIG)
    sess_snapshot = dict(state.agent_sessions)

    server.app.config['TESTING'] = True

    class Ctx:
        pass
    c = Ctx()
    c.client = server.app.test_client()
    c.sr = sr
    c.state = state
    c.config_path = config_path
    yield c

    state.CONFIG.clear()
    state.CONFIG.update(cfg_snapshot)
    state.agent_sessions.clear()
    state.agent_sessions.update(sess_snapshot)


def test_desk_v1_and_timezone_are_editable_keys(ctx):
    assert 'desk_v1' in ctx.sr._CONFIG_EDITABLE_KEYS
    assert 'user_timezone' in ctx.sr._CONFIG_EDITABLE_KEYS
    assert 'desk_v1_default_migrated' not in ctx.sr._CONFIG_EDITABLE_KEYS


def test_get_config_reports_desk_v1_on_by_default(ctx):
    # Deterministic regardless of what this box's real config.json holds —
    # ctx.state is the snapshotted/restored live CONFIG, set explicitly here
    # to the documented default before reading the projection back.
    ctx.state.CONFIG['desk_v1'] = True
    ctx.state.CONFIG['user_timezone'] = ''
    body = ctx.client.get('/api/config').get_json()
    assert body['desk_v1'] is True
    assert body['user_timezone'] == ''


@pytest.mark.parametrize('enabled', [False, True])
def test_put_config_toggles_desk_v1_and_persists(ctx, enabled):
    ctx.state.CONFIG['desk_v1_default_migrated'] = True
    resp = ctx.client.put('/api/config', json={'desk_v1': enabled})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['updated'] == ['desk_v1']
    assert ctx.state.CONFIG['desk_v1'] is enabled
    saved = json.loads(ctx.config_path.read_text(encoding='utf-8'))
    assert saved['desk_v1'] is enabled
    assert saved['desk_v1_default_migrated'] is True


def test_put_config_sets_user_timezone_and_persists(ctx):
    resp = ctx.client.put('/api/config', json={'user_timezone': 'America/New_York'})
    assert resp.status_code == 200
    assert ctx.state.CONFIG['user_timezone'] == 'America/New_York'
    saved = json.loads(ctx.config_path.read_text(encoding='utf-8'))
    assert saved['user_timezone'] == 'America/New_York'


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('key', ['desk_research_enabled', 'desk_dispatch_enabled', 'desk_agent_actions_enabled'])
def test_put_config_toggles_desk_research_and_persists(ctx, enabled, key):
    response = ctx.client.put('/api/config', json={key: enabled})
    assert response.status_code == 200
    assert ctx.state.CONFIG[key] is enabled
    assert json.loads(ctx.config_path.read_text(encoding='utf-8'))[key] is enabled


# ── wiring the flag actually reaches the two frontend files it must ───────────

def test_settings_drill_has_a_desk_v1_toggle_row():
    src = (PROJECT_ROOT / 'static' / 'js' / 'settings-drill.js').read_text(encoding='utf-8')
    ownership = (PROJECT_ROOT / 'static' / 'js' / 'settings-ownership.js').read_text(encoding='utf-8')
    profile = (PROJECT_ROOT / 'static' / 'js' / 'floor-preferences.js').read_text(encoding='utf-8')
    # Settings rows moved into their owning modules; retain both row and
    # mounting assertions so a disconnected row cannot satisfy the guard.
    assert "import './settings-ownership.js'" in src
    assert 'SettingsOwnership.systemExtras(cfg, {toggle})' in src
    # The Desk v1 switch is gone (MC-1179 pass 04): the legacy Desk it toggled
    # back to was deleted, so a row that saves a value nothing reads is a lie.
    assert "toggle('desk_v1'" not in ownership
    assert "toggle('desk_v1'" not in src
    assert 'openUserProfile()' in src
    assert "{key: 'user_timezone'" in profile
    assert 'window.openUserProfile' in profile


def test_open_desk_goes_to_v1_whatever_the_stored_flag_says():
    """MC-1179 pass 04: the legacy Desk is deleted, so `openDesk()` hands to
    `window.deskV1Open()` without reading `desk_v1`. An install whose config
    still holds `desk_v1: false` must see the same Desk as one holding true."""
    src = (PROJECT_ROOT / 'static' / 'js' / 'desk-open.js').read_text(encoding='utf-8')
    body = src[src.index('function openDesk'):src.index('window.openDesk')]
    assert 'window.deskV1Open' in body
    assert 'desk_v1' not in body
    assert '_globalConfig' not in body
    assert 'openLegacyDesk' not in src


def test_legacy_desk_file_and_script_tag_are_gone():
    assert not (PROJECT_ROOT / 'static' / 'js' / 'desk.js').exists()
    html = (PROJECT_ROOT / 'static' / 'index.html').read_text(encoding='utf-8')
    assert '/static/js/desk.js' not in html
    assert '/static/js/desk-open.js' in html


# ── desk_v1_live (MC-1021 R1-W S0) ────────────────────────────────────────────
# The v1 store reads live data only when this is on; default ON since slice S10
# (every surface is wired, the fixtures no longer ship to the page).

def test_load_config_defaults_desk_v1_live_on():
    assert _server_config_defaults()['desk_v1_live'] is True


def test_desk_v1_live_is_an_editable_key(ctx):
    assert 'desk_v1_live' in ctx.sr._CONFIG_EDITABLE_KEYS


def test_put_config_toggles_desk_v1_live_and_persists(ctx):
    resp = ctx.client.put('/api/config', json={'desk_v1_live': True})
    assert resp.status_code == 200
    assert resp.get_json()['updated'] == ['desk_v1_live']
    assert ctx.state.CONFIG['desk_v1_live'] is True
    saved = json.loads(ctx.config_path.read_text(encoding='utf-8'))
    assert saved['desk_v1_live'] is True


def test_get_config_reports_desk_v1_live(ctx):
    ctx.state.CONFIG['desk_v1_live'] = False
    assert ctx.client.get('/api/config').get_json()['desk_v1_live'] is False


def test_store_loads_before_the_shell():
    # The Desk's scripts are imported in order by desk-v1-entry.js (MC-1205), no longer tagged in index.html.
    entry = (PROJECT_ROOT / 'static' / 'js' / 'desk-v1-entry.js').read_text(encoding='utf-8')
    assert entry.index("'desk-v1-store'") < entry.index("'desk-v1-shell'")


def test_fixtures_are_not_served_to_the_page():
    """R1-W S10: the fixture data is the smoke harness's, never production's.
    The file lives under tools/smoke/fixtures/, index.html has no script tag
    for it, and nothing under static/js/ reads `window.DeskV1Fixtures` except
    the store (which reads it only if the harness injected it)."""
    import re
    html = (PROJECT_ROOT / 'static' / 'index.html').read_text(encoding='utf-8')
    assert not re.search(r'<script[^>]*desk-v1-fixtures', html)
    assert not (PROJECT_ROOT / 'static' / 'js' / 'desk-v1-fixtures.js').exists()
    assert (PROJECT_ROOT / 'tools' / 'smoke' / 'fixtures' / 'desk-v1-fixtures.js').exists()
    readers = []
    for js in (PROJECT_ROOT / 'static' / 'js').glob('*.js'):
        for n, line in enumerate(js.read_text(encoding='utf-8').splitlines(), 1):
            code = line.split('//', 1)[0]
            if 'DeskV1Fixtures' in code and js.name != 'desk-v1-store.js':
                readers.append(f'{js.name}:{n}')
    assert readers == []


def test_shell_labels_demo_mode():
    """Flag off = demo mode, and every v1 page says so (never a silent fallback)."""
    shell = (PROJECT_ROOT / 'static' / 'js' / 'desk-v1-shell.js').read_text(encoding='utf-8')
    assert 'Demo data - not your workspace' in shell
    assert 'DeskV1Store.demo()' in shell


def test_desk_agent_actions_switch_is_defaulted_wired_and_read_under_the_same_key():
    from mc.desk_agent_act import guard
    assert guard.CONFIG_KEY == 'desk_agent_actions_enabled'
    assert "'desk_agent_actions_enabled': True" in (PROJECT_ROOT / 'server.py').read_text(encoding='utf-8')
    ownership = (PROJECT_ROOT / 'static' / 'js' / 'settings-ownership.js').read_text(encoding='utf-8')
    assert "toggle('desk_agent_actions_enabled', cfg.desk_agent_actions_enabled !== false)" in ownership
