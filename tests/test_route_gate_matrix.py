"""MC-1179 pass 08 / T8-3: one app-wide table of every mutating route and the gate on it.

38 test files stub the human gate open in their shared fixture, so a route that
never calls the gate passes every one of them. Three HIGH findings (ML1, P26,
SF22) were routes nobody had listed. `tests/route_gate_matrix_data.py` lists every
(method, rule) of `server.app.url_map` that is not GET/HEAD/OPTIONS with the gate
that guards it, and this file keeps that table equal to the route table.

What is checked:
  1. the table equals the route table (a route with no row fails, a row with no route fails);
  2. every row has a known gate and non-empty evidence; UNDECIDED rows say what they change;
  3. every row has a decision;
  4. every 'passcode' and 'human_only' row is probed live (see below).

Nothing here changes a gate. 'open' and 'unattended_refused' rows are NEVER
requested: a request to an open route is a real call.

The live probe (4) sends one request per row with an empty JSON body and no
passcode, against the real `server.app` with a passcode configured in a temp auth
file. A 'passcode' row gets a browser-style Origin to reach the passcode check.
A 'human_only' row gets no Origin by default. Routes that do not refuse a bare
no-Origin request (browser dashboard routes with Operate off, the Desk chat
send) get positive agent attribution.
Both kinds of gate must answer 403.

Because a misclassified row would ACT instead of refusing, the probe arms these
before any request is sent, each of which records the call and raises:
subprocess.Popen, subprocess.run, os.kill, os.execv, os._exit, shutil.rmtree,
urllib.request.urlopen. The suite's autouse guards stand behind that and were
read, not assumed: `_no_live_state_writes` (tests/live_state_guard.py) refuses any
write under the repo's data/, config.json or ~/.clayrune, and any socket connect
to the live server port 5199, and fails the test on a violation; `_no_real_cli_spawn`
refuses a spawn of the claude/codex/gemini CLIs. They do NOT cover a write
outside those roots, a spawn of any other program (hence the Popen patch), or
what a view does in memory, so the probe also asserts the response is the refusal
and not something else. A probe that comes back with any other status fails.
"""
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from route_gate_matrix_data import ROWS  # noqa: E402

GATES = {'passcode', 'human_only', 'unattended_refused', 'open'}
UNDECIDED = 'UNDECIDED'

# Rows that cannot be probed live, each with the reason. (method, rule) -> reason.
LIVE_EXCLUDED = {
    ('POST', '/api/agent-mail/holds/<event_id>/<action>'):
        'answers 404 not_found before the gate: the route is off unless the agent-mail feature flag is on, and the flag is live state',
    ('POST', '/api/backup/export-project/<project_id>'):
        'answers 400 "no registered project": the project lookup runs before the gate; a registered project would reach the export',
    ('POST', '/api/browser/agent-read/requests/<rid>/decision'):
        'answers 400/404 on the decision value and an unknown request id before the gate; a live request id would reach the grant',
    ('PUT', '/api/browser/profiles/<name>/agent-operate'):
        'validates the domain list and existing profile before charging a passcode guess; tested by test_browser_agent_read',
    ('PUT', '/api/browser/profiles/<name>/agent-read'):
        'answers 400 on the body (enabled, then at least one allowed domain) before the gate; a valid body would reach a browser-profile write',
    ('PATCH', '/api/desk/connect/browser-profile/<identifier>'):
        'answers 400 on the draft (request_id, name, url, browser_profile) before the gate; a valid draft would reach the connection store',
    ('POST', '/api/desk/connect/browser-profile/commit'):
        'answers 400 on the draft (request_id, name, url, browser_profile) before the gate; a valid draft would reach the connection store',
    ('POST', '/api/desk/connect/browser-setup/commit'):
        'answers 400 on the draft (request_id, then a draft object) before the gate; a valid draft would reach the connection store',
    ('POST', '/api/desk/connect/commit'):
        'answers 400 on the draft (request_id, then a draft object) before the gate; a valid draft would reach the connection store',
    ('POST', '/api/desk/connect/custom/commit'):
        'answers 400 on request_id and fingerprint before the gate; a valid pair would reach the custom-connection store',
    ('DELETE', '/api/desk/connect/custom/connections'):
        'answers 400 on the name and audience before the gate; a valid body would reach a connection delete',
    ('POST', '/api/desk/connect/custom/remote/adopt'):
        'answers 400 on name, reach and project before the gate; a valid body would adopt a remote server',
    ('POST', '/api/desk/connect/permissions/commit'):
        'answers 400 on the draft (request_id, then a draft object) before the gate; a valid draft would reach the connection store',
    ('POST', '/api/desk/connect/purpose/commit'):
        'answers 400 on the draft (request_id, then a draft object) before the gate; a valid draft would reach the connection store',
    ('POST', '/api/desk/connect/saved-site/<service_id>/account'):
        "answers 400 'choose an account' before the gate; a valid account would reach the saved-site store",
    ('POST', '/api/desk/connect/signin/fill'):
        'answers 404 unknown_service before the gate; a real service profile is live state and the route drives a browser sign-in',
    ('POST', '/api/desk/connect/signin/store-login'):
        'answers 404 unknown_service before the gate; a real service profile is live state and the route stores a login',
    ('DELETE', '/api/desk/engines/<engine_id>/connection'):
        "answers 404 'engine not found' before the gate; a real engine id is live state",
    ('PUT', '/api/desk/engines/<engine_id>/connection'):
        "answers 404 'engine not found' before the gate; a real engine id is live state",
    ('PUT', '/api/desk/impact/definition/<campaign_id>'):
        "answers 404 'not available' before the gate (feature off or no such campaign); needs campaign state",
    ('POST', '/api/desk/impact/refresh/<campaign_id>'):
        "answers 404 'not available' before the gate (feature off or no such campaign); needs campaign state",
    ('PUT', '/api/mcp/<scope>/<name>'):
        "answers 400 on scope before the gate; a valid scope writes the operator's MCP config outside the paths the live-state guard covers",
    ('POST', '/api/mcp/url/install'):
        "answers 400 'Name is required' before the gate; a valid body would install an MCP server into the operator's config, outside the paths the live-state guard covers",
    ('DELETE', '/api/passkeys/<credential_id>'):
        'answers 404 unknown_credential before its passkey-assertion proof; a real credential needs the passkey registry, which needs a vault passphrase',
    ('POST', '/api/passkeys/recover'):
        'answers 400 bad_confirm, and 503 once confirmed, because the passkey registry needs a vault passphrase; the confirm check runs before the gate',
    ('POST', '/api/passkeys/register/options'):
        'answers 503 passkey_vault_not_configured before the gate: the registry needs a vault passphrase, which is live state',
    ('POST', '/api/passkeys/reset'):
        'answers 400 bad_confirm, and 409 reset_not_needed once confirmed, before the gate; a registry that needs a reset is live state',
    ('POST', '/api/project/<project_id>/agent/<session_id>/attend'):
        "the view returns 410 'disabled' for every caller before it reaches the passcode check, so the passcode refusal cannot be observed",
    ('POST', '/api/project/<project_id>/dev-harness/install'):
        "answers 404 'Project not found' before the gate; a registered project would reach a harness install",
    ('POST', '/api/secrets/import-authenticator'):
        "answers 400 'not an otpauth-migration:// URI' before the gate; a valid migration URI would write the operator's vault",
}

# Routes with special probe inputs. 'json' and 'base_url' prepare the request.
# 'attributed_agent' simulates a managed process match at caller attribution.
# 'error' is the expected refusal code. Bodies carry no valid passcode or proof.
PROBE_OVERRIDES = {
    ('POST', '/api/backup/import'): {'json': {'path': 'probe.crbackup', 'apply': True}},
    ('POST', '/api/browser/clipboard'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/date-picker'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/dialog'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/file-chooser'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/http-signin'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/input'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/print'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/select-menu'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/selection'): {'attributed_agent': True, 'error': 'human_only'},
    ('POST', '/api/browser/tab'): {'attributed_agent': True, 'error': 'human_only'},
    # chat_caller_refusal does not refuse a bare no-Origin request on its own.
    ('POST', '/api/desk/projects/<project_id>/chat'): {
        'attributed_agent': True,
        'error': 'Send this message from the Desk. Only a human-typed Desk message can start a turn.'},
    # A body that passes the route's own validation, so the request reaches the gate.
    ('POST', '/api/browser/profiles/<name>/session-grants'): {
        'json': {'agent_session_id': 'probe', 'hosts': ['93.184.216.34']}},
    ('POST', '/api/local-auth/set'): {'json': {'passcode': 'a-new-probe-passcode'}, 'error': 'bad_current_passcode'},
    ('POST', '/api/passkeys/register/finish'): {
        'base_url': 'http://localhost:5199',
        'json': {'ceremony_id': 'probe', 'credential': {}},
    },
}

PROBE_PASSCODE = 'route-gate-matrix-1234'
BROWSER_ORIGIN = 'http://localhost:5199'


def _app_routes():
    import server
    return {(m, r.rule) for r in server.app.url_map.iter_rules()
            for m in (r.methods or set()) - {'GET', 'HEAD', 'OPTIONS'}}


def _table_routes():
    return [(m, r) for m, r, _g, _e, _c in ROWS]


def test_table_equals_the_route_table():
    table = _table_routes()
    assert len(table) == len(set(table)), (
        f'duplicate rows: {sorted({k for k in table if table.count(k) > 1})}')
    app = _app_routes()
    missing = sorted(app - set(table))
    stale = sorted(set(table) - app)
    assert not missing, (
        f'{len(missing)} mutating route(s) have no row in tests/route_gate_matrix_data.py '
        f'(read the view, then add one): {missing}')
    assert not stale, f'{len(stale)} row(s) name a route the app does not have: {stale}'


def test_every_row_has_a_known_gate_and_evidence():
    for m, rule, gate, evidence, changes in ROWS:
        where = f'{m} {rule}'
        assert gate in GATES, f'{where}: unknown gate {gate!r}'
        assert isinstance(evidence, str) and evidence.strip(), f'{where}: empty evidence'
        assert evidence == evidence.strip(), f'{where}: evidence has stray whitespace'
        if gate != 'open':
            assert evidence != UNDECIDED, f'{where}: only an open row may be UNDECIDED'
        if evidence == UNDECIDED:
            assert changes.strip(), f'{where}: an UNDECIDED row must say what the route changes'
        else:
            assert not changes.strip(), f'{where}: only an UNDECIDED row carries a changes note'


def test_no_rows_remain_undecided():
    undecided = {(m, r): changes for m, r, _g, e, changes in ROWS if e == UNDECIDED}
    assert not undecided


# ── live probe: passcode and human_only rows only ────────────────────────────

PROBED = [(m, r, g) for m, r, g, _e, _c in ROWS
          if g in ('passcode', 'human_only') and (m, r) not in LIVE_EXCLUDED]


def _url(rule):
    return re.sub(r'<(?:int:)?[^>]+>', lambda mo: '7' if mo.group(0).startswith('<int:') else 'probe', rule)


class MisclassifiedRowActed(AssertionError):
    """A probed row did something other than refuse."""


@pytest.fixture
def armed(tmp_path, monkeypatch):
    import os
    import shutil
    import subprocess
    import urllib.request

    import server
    from mc.blueprints import local_auth

    monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', tmp_path / 'local_auth.json')
    monkeypatch.setattr(local_auth, '_LOCAL_AUTH_FAILS', {})
    local_auth._local_auth_set_passcode(PROBE_PASSCODE)

    acted = []

    def tripwire(name):
        def fn(*args, **kwargs):
            acted.append(name)
            raise MisclassifiedRowActed(f'a probed route reached {name}')
        return fn

    for owner, attr, label in ((subprocess, 'Popen', 'subprocess.Popen'),
                               (subprocess, 'run', 'subprocess.run'),
                               (os, 'kill', 'os.kill'),
                               (os, 'execv', 'os.execv'),
                               (os, '_exit', 'os._exit'),
                               (shutil, 'rmtree', 'shutil.rmtree'),
                               (urllib.request, 'urlopen', 'urllib.request.urlopen')):
        monkeypatch.setattr(owner, attr, tripwire(label))
    server.app.config['TESTING'] = True
    return server.app.test_client(), acted


def test_live_probe_set_is_what_the_table_says():
    probed = {(m, r) for m, r, _g in PROBED}
    wanted = {(m, r) for m, r, g, _e, _c in ROWS if g in ('passcode', 'human_only')}
    assert probed | set(LIVE_EXCLUDED) == wanted
    assert not probed & set(LIVE_EXCLUDED)
    for key, reason in LIVE_EXCLUDED.items():
        assert key in wanted, f'{key} is excluded but is not a passcode/human_only row'
        assert reason.strip(), f'{key}: exclusion without a reason'


@pytest.mark.parametrize('method,rule,gate', PROBED, ids=[f'{m} {r}' for m, r, _g in PROBED])
def test_gated_row_refuses_without_proof(armed, monkeypatch, method, rule, gate):
    client, acted = armed
    headers = {'Origin': BROWSER_ORIGIN} if gate == 'passcode' else {}
    ov = PROBE_OVERRIDES.get((method, rule), {})
    if rule == '/api/passkeys/register/finish':
        from mc.blueprints import passkey_routes
        monkeypatch.setattr(passkey_routes, '_PORT', 5199)
        monkeypatch.setattr(passkey_routes, '_library_refusal', lambda: None)
    if ov.get('attributed_agent'):
        from mc import caller_attribution
        match = caller_attribution.Attribution(caller_attribution.ATTRIBUTED, 'route-matrix-agent')
        monkeypatch.setattr(caller_attribution, 'attribute_caller', lambda *_: match)
    kwargs = {'base_url': ov['base_url']} if 'base_url' in ov else {}
    resp = client.open(_url(rule), method=method, json=ov.get('json', {}), headers=headers, **kwargs)
    assert acted == [], f'{method} {rule} ({gate}) reached {acted} instead of refusing'
    assert resp.status_code == 403, (
        f'{method} {rule} is marked {gate} but answered {resp.status_code}: '
        f'{resp.get_data(as_text=True)[:200]}')
    expected_error = ov.get('error', 'bad_passcode' if gate == 'passcode' else None)
    if expected_error is not None:
        assert (resp.get_json(silent=True) or {}).get('error') == expected_error, (
            f'{method} {rule} is marked {gate} but refused for another reason than {expected_error!r}: '
            f'{resp.get_data(as_text=True)[:200]}')
