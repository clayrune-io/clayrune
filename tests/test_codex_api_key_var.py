"""The Codex Settings field must save CODEX_API_KEY, the only key var
`codex exec` sends as bearer auth (a bare OPENAI_API_KEY is ignored; see
CodexRuntime._codex_auth_state). Keys already saved as OPENAI_API_KEY under
the codex provider keep working via an in-memory CODEX_API_KEY alias at
startup hydrate, without rewriting provider_env.json. Aider/Goose keep
OPENAI_API_KEY."""
import json
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc.blueprints import agent_routes as ar  # noqa: E402
from mc import agent_runtime  # noqa: E402

JS = (PROJECT_ROOT / 'static' / 'js' / 'provider-auth.js').read_text(encoding='utf-8')


def _field_map():
    block = re.search(r'const PROVIDER_AUTH_KEYS = \{(.*?)\n\};', JS, re.S).group(1)
    return dict(re.findall(r"^\s*(\w+):\s*'(\w+)'", block, re.M))


def test_provider_field_mapping():
    m = _field_map()
    assert m['codex'] == 'CODEX_API_KEY'
    assert m['aider'] == 'OPENAI_API_KEY'
    assert m['goose'] == 'OPENAI_API_KEY'


@pytest.fixture()
def hydrate(monkeypatch, tmp_path):
    # setenv first: delenv of an absent name records nothing to undo, and the
    # code under test writes these two into os.environ itself.
    for name in ('CODEX_API_KEY', 'OPENAI_API_KEY'):
        monkeypatch.setenv(name, '')
        monkeypatch.delenv(name)
    path = tmp_path / 'provider_env.json'
    monkeypatch.setattr(ar, 'PROVIDER_ENV_PATH', path)

    def run(data):
        path.write_text(json.dumps(data), encoding='utf-8')
        ar._hydrate_provider_env_into_os()
        return path
    return run


def test_legacy_codex_openai_key_aliased(hydrate, monkeypatch):
    path = hydrate({'codex': {'OPENAI_API_KEY': 'sk-legacy'}})
    import os
    assert os.environ['CODEX_API_KEY'] == 'sk-legacy'
    assert os.environ['OPENAI_API_KEY'] == 'sk-legacy'
    assert json.loads(path.read_text(encoding='utf-8')) == {'codex': {'OPENAI_API_KEY': 'sk-legacy'}}
    monkeypatch.delenv('CODEX_API_KEY')
    monkeypatch.delenv('OPENAI_API_KEY')


def test_explicit_codex_key_wins_over_legacy(hydrate, monkeypatch):
    import os
    hydrate({'codex': {'OPENAI_API_KEY': 'sk-old', 'CODEX_API_KEY': 'sk-new'}})
    assert os.environ['CODEX_API_KEY'] == 'sk-new'
    monkeypatch.delenv('CODEX_API_KEY')
    monkeypatch.delenv('OPENAI_API_KEY')


def test_shell_codex_key_wins(hydrate, monkeypatch):
    import os
    monkeypatch.setenv('CODEX_API_KEY', 'sk-shell')
    hydrate({'codex': {'OPENAI_API_KEY': 'sk-old'}})
    assert os.environ['CODEX_API_KEY'] == 'sk-shell'
    monkeypatch.delenv('OPENAI_API_KEY')


@pytest.mark.parametrize('provider', ['aider', 'goose', 'qwen'])
def test_other_providers_openai_key_not_aliased(hydrate, monkeypatch, provider):
    import os
    hydrate({provider: {'OPENAI_API_KEY': 'sk-other-vendor'}})
    assert 'CODEX_API_KEY' not in os.environ
    assert os.environ['OPENAI_API_KEY'] == 'sk-other-vendor'
    monkeypatch.delenv('OPENAI_API_KEY')


def test_failure_text_names_only_working_var():
    msg = agent_runtime.get_runtime('codex').explain_exit_error(1, 'error: not authenticated')
    assert 'CODEX_API_KEY' in msg and 'OPENAI_API_KEY' not in msg
