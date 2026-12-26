"""A new vendor start or API call may not bypass the run ledger (dac7c0e5).

Fails when somebody adds, moves or removes a place in mc/, server.py or steward/
that starts a program or opens a connection without reviewing it in
tests/run_ledger_call_sites.txt.
"""
from pathlib import Path

import pytest

import run_ledger_call_sites as sites
from mc import agent_runtime, run_ledger

LIST = Path(__file__).with_name('run_ledger_call_sites.txt')
HELP = ('New AI or vendor call: wrap it in run_ledger.record(...) and add it to '
        'tests/run_ledger_call_sites.txt as `recorded`. Anything else: list it under its category.')
# Files that may name a vendor API host, and what records their calls.
VENDOR_HOST_FILES = {
    'mc/agent_runtime.py': 'GeminiRuntime._probe_live_quota is recorded; other hits are messages',
    'mc/api_credits_transport.py': 'recorded',
    'mc/cli_install.py': 'install instructions, no call',
    'mc/codex_key_relay.py': 'forwards for Codex runs that are recorded where they start',
    'mc/desk_agent_lint_links.py': 'chat hosts a listing may not link to, no call',
    'mc/desk_engines.py': 'submit is recorded',
    'mc/desk_net_errors.py': 'error texts, no call',
    'mc/desk_oauth.py': 'free list-models read behind the Test connection button',
    'mc/voice_gemini.py': 'recorded',
}


def reviewed() -> dict[str, str]:
    out = {}
    for line in LIST.read_text(encoding='utf-8').splitlines():
        text = line.split('  # ')[0].strip()
        if text and not text.startswith('#'):
            category, key = text.split(None, 1)
            assert category in ('recorded', 'via', 'watched', 'other'), line
            assert key not in out, f'listed twice: {key}'
            out[key] = category
    return out


def unreviewed(found: list[sites.Site], known: dict[str, str]) -> list[str]:
    bad = []
    for s in found:
        category = known.get(s.key)
        if category is None:
            bad.append(f'{s.key}:{s.line} ({s.kind}) is not reviewed')
        elif category == 'recorded' and not s.recorded:
            bad.append(f'{s.key}:{s.line} is listed as recorded but is outside run_ledger.record()')
    return bad


def test_every_start_and_connection_is_reviewed():
    found, known = sites.all_sites(), reviewed()
    bad = unreviewed(found, known)
    assert not bad, HELP + '\n' + '\n'.join(bad)
    gone = sorted(set(known) - {s.key for s in found})
    assert not gone, 'no longer in the source, remove from the list:\n' + '\n'.join(gone)


def test_vendor_hosts_only_in_reviewed_files():
    assert sites.files_naming_a_vendor_host() == set(VENDOR_HOST_FILES), HELP


@pytest.mark.parametrize('body, kind', [
    ("subprocess.run([claude_bin, '-p', text])", 'spawn'),
    ("subprocess.Popen(['codex', 'exec', text])", 'spawn'),
    ("subprocess.run(['cmd', '/c', codex, 'exec'])", 'spawn'),
    ("urllib.request.urlopen(req)", 'net'),
    ("requests.post(url, json=body)", 'net'),
])
def test_an_unrecorded_new_call_is_caught(body, kind):
    found = sites.sites_in(f'def sneaky():\n    {body}\n', 'mc/new_feature.py')
    assert [(s.kind, s.key, s.recorded) for s in found] == [(kind, 'mc/new_feature.py::sneaky', False)]
    assert unreviewed(found, reviewed())
    assert unreviewed(found, {'mc/new_feature.py::sneaky': 'recorded'}), 'the label alone is not enough'
    wrapped = sites.sites_in(
        f"def fine():\n    with run_ledger.record(provider='x'):\n        {body}\n", 'mc/new_feature.py')
    assert not unreviewed(wrapped, {'mc/new_feature.py::fine': 'recorded'})


def test_plain_tools_need_no_review():
    assert not sites.sites_in("subprocess.run(['git', 'status'])", 'mc/x.py')


def test_every_engine_is_traced_also_a_new_one():
    engines = [c for c in vars(agent_runtime).values()
               if isinstance(c, type) and issubclass(c, agent_runtime.AgentRuntime)
               and c is not agent_runtime.AgentRuntime]
    assert len(engines) >= 8
    for cls in engines:
        for name in run_ledger.TRACED_METHODS:
            if name in cls.__dict__:
                assert getattr(cls.__dict__[name], '_run_ledger', False), f'{cls.__name__}.{name}'

    class NewRuntime(agent_runtime.AgentRuntime):  # type: ignore[abstract]
        def oneshot(self, *a, **k):  # type: ignore[override]
            return None
    assert getattr(NewRuntime.oneshot, '_run_ledger', False)
