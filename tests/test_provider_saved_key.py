"""The Settings key box may say "saved" only when a key for that provider was
saved in Clayrune. Being signed in some other way is not a saved key."""
import json
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import agent_runtime, provider_saved_key  # noqa: E402

SECRET = 'fixture-key-value-7731'


@pytest.fixture()
def providers(tmp_path, monkeypatch):
    """Every runtime signed in; returns the provider rows for a given store."""
    import server
    from mc.blueprints import agent_routes as ar
    path = tmp_path / 'provider_env.json'
    monkeypatch.setattr(ar, 'PROVIDER_ENV_PATH', path)
    signed_in = agent_runtime.HealthStatus(
        installed=True, binary_path=None, version='1.0',
        auth_state=agent_runtime.AuthState(status='ok', last_checked=''),
        install_hint='')
    for rt in agent_runtime.available_runtimes():
        monkeypatch.setattr(rt, 'health_check', lambda: signed_in)
    client = server.app.test_client()

    def get(store=None):
        if store is not None:
            path.write_text(store if isinstance(store, str) else json.dumps(store), encoding='utf-8')
        resp = client.get('/api/agent/providers')
        assert resp.status_code == 200
        assert SECRET not in resp.get_data(as_text=True)
        return {p['name']: p for p in resp.get_json()['providers']}
    return get


def _saved(rows):
    return {name for name, p in rows.items() if p['key_saved'] is True}


def test_signed_in_without_a_key_is_not_saved(providers):
    rows = providers()  # no provider_env.json at all
    assert rows['codex']['auth_status'] == 'ok'
    assert all(p['key_saved'] is False for p in rows.values())


@pytest.mark.parametrize('provider,field', sorted(provider_saved_key.KEY_FIELD.items()))
def test_saved_key_marks_only_its_own_provider(providers, provider, field):
    assert _saved(providers({provider: {field: SECRET}})) == {provider}


def test_shell_key_is_not_saved(providers, monkeypatch):
    monkeypatch.setenv('CODEX_API_KEY', SECRET)
    assert _saved(providers({})) == set()


def test_legacy_codex_openai_key_counts_as_saved(providers):
    assert _saved(providers({'codex': {'OPENAI_API_KEY': SECRET}})) == {'codex'}


def test_cleared_or_unrelated_value_is_not_saved(providers):
    assert _saved(providers({'codex': {'CODEX_API_KEY': ''},
                             'qwen': {'OPENAI_API_KEY': SECRET}})) == set()


@pytest.mark.parametrize('store', ['{broken', '[]', '{"codex": "x"}'])
def test_unreadable_store_never_claims_saved(providers, store):
    assert _saved(providers(store)) == set()


def test_field_map_matches_the_settings_box():
    js = (PROJECT_ROOT / 'static' / 'js' / 'provider-auth.js').read_text(encoding='utf-8')
    block = re.search(r'const PROVIDER_AUTH_KEYS = \{(.*?)\n\};', js, re.S)
    assert block
    assert dict(re.findall(r"^\s*(\w+):\s*'(\w+)'", block.group(1), re.M)) == provider_saved_key.KEY_FIELD
