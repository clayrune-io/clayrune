"""Test suite for auth route generalization (ws_004).

Route test matrix:
  - Old shim /api/claude/auth-status returns identical payload to /api/agent/claude/auth-status
  - Old shim /api/claude/auth-probe returns identical payload to /api/agent/claude/auth-probe
  - /api/agent/gemini/auth-status returns a well-formed response
  - /api/agent/gemini/auth-probe returns a well-formed response
  - Unknown provider returns 404
  - /api/agent/<provider>/auth-logout returns a well-formed response
"""
import json
import sys
import time as _time
from pathlib import Path
from unittest.mock import patch

import pytest

# Ensure project root is on sys.path
PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mc.agent_runtime as _ar


# ── Helpers ──────────────────────────────────────────────────────────────────

def _get_flask_client():
    """Import server and return a Flask test client.

    Importing server.py registers all routes and hooks; we do it lazily inside
    each test function (or fixture) so the module-level state is fresh.
    """
    import server
    server.app.config['TESTING'] = True
    client = server.app.test_client()
    client.environ_base['HTTP_ORIGIN'] = 'http://localhost:5199'
    return client, server


@pytest.fixture()
def client():
    """Flask test client with a fresh import of server."""
    c, srv = _get_flask_client()
    return c, srv


# ── AgentRuntime unit tests ───────────────────────────────────────────────────


class TestAgentRuntimeABC:
    def test_claude_auth_status_fallback(self):
        """ClaudeRuntime.auth_status() returns a well-formed dict without hooks."""
        rt = _ar.ClaudeRuntime()
        old_hook = _ar._CLAUDE_HOOKS.pop('auth_status', None)
        try:
            result = rt.auth_status()
            assert isinstance(result, dict)
            assert 'ok' in result
            assert result['ok'] is True
        finally:
            if old_hook is not None:
                _ar._CLAUDE_HOOKS['auth_status'] = old_hook

    def test_claude_auth_status_uses_hook(self):
        """ClaudeRuntime.auth_status() delegates to the registered hook."""
        rt = _ar.ClaudeRuntime()
        fake = {'ok': False, 'reason': 'not_logged_in', 'last_error_text': 'Please run /login',
                'detected_at': 1000.0, 'last_probe_at': None}
        _ar._CLAUDE_HOOKS['auth_status'] = lambda: dict(fake)
        try:
            result = rt.auth_status()
            assert result == fake
        finally:
            _ar._CLAUDE_HOOKS.pop('auth_status', None)

    def test_claude_auth_probe_uses_hook(self):
        """ClaudeRuntime.auth_probe() delegates to the registered hook."""
        rt = _ar.ClaudeRuntime()
        fake = {'ok': True, 'reason': None, 'last_error_text': None,
                'detected_at': None, 'last_probe_at': _time.time()}
        _ar._CLAUDE_HOOKS['auth_probe'] = lambda: dict(fake)
        try:
            result = rt.auth_probe()
            assert result == fake
        finally:
            _ar._CLAUDE_HOOKS.pop('auth_probe', None)

    def test_claude_auth_logout_not_supported(self):
        """ClaudeRuntime.auth_logout() returns ok=False (no programmatic logout)."""
        rt = _ar.ClaudeRuntime()
        result = rt.auth_logout()
        assert result['ok'] is False
        assert 'error' in result

    def test_gemini_auth_status_default(self):
        """GeminiRuntime.auth_status() returns cached state (unknown initially)."""
        rt = _ar.GeminiRuntime()
        result = rt.auth_status()
        assert isinstance(result, dict)
        assert 'ok' in result
        assert 'status' in result

    def test_gemini_auth_probe_no_key(self):
        """GeminiRuntime.auth_probe() returns not_logged_in when GEMINI_API_KEY unset."""
        rt = _ar.GeminiRuntime()
        with patch.dict('os.environ', {}, clear=True):
            # Also patch resolve_binary to return a fake path so we don't skip to not_installed
            with patch.object(rt, 'resolve_binary', return_value=Path('/fake/gemini')):
                result = rt.auth_probe()
        assert result['ok'] is False
        assert result['status'] == 'not_logged_in'
        assert 'GEMINI_API_KEY' in result['error_text']

    def test_gemini_auth_probe_with_key(self):
        """GeminiRuntime.auth_probe() returns ok when GEMINI_API_KEY is set AND
        the live generateContent probe call succeeds (MC-934: existing the key
        is no longer enough — auth_probe now spends one real call to verify
        it can actually serve a request)."""
        rt = _ar.GeminiRuntime()
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'fake-key-123'}):
            with patch.object(rt, 'resolve_binary', return_value=Path('/fake/gemini')):
                with patch.object(rt, '_probe_live_quota', return_value={
                        'reachable': True, 'ok': True, 'quota_status': 'ok',
                        'tier': 'unknown', 'quota_id': None, 'quota_value': None,
                        'invalid_key': False, 'error_text': None}):
                    result = rt.auth_probe()
        assert result['ok'] is True
        assert result['status'] == 'ok'
        assert result['method'] == 'env:GEMINI_API_KEY'

    def test_gemini_auth_probe_key_present_but_quota_exceeded(self):
        """MC-934: a key that EXISTS but has no quota left must not read as ok.
        This is the exact free-tier-death-trap case MC-932 measured — the
        auth probe must catch it, not just confirm the key is present."""
        rt = _ar.GeminiRuntime()
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'fake-key-123'}):
            with patch.object(rt, 'resolve_binary', return_value=Path('/fake/gemini')):
                with patch.object(rt, '_probe_live_quota', return_value={
                        'reachable': True, 'ok': False, 'quota_status': 'exceeded',
                        'tier': 'free', 'quota_id': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier',
                        'quota_value': '20', 'invalid_key': False,
                        'error_text': 'You exceeded your current quota.'}):
                    result = rt.auth_probe()
        assert result['ok'] is False
        assert result['status'] == 'quota_exceeded'
        assert result['tier'] == 'free'
        assert result['quota_value'] == '20'

    def test_gemini_auth_probe_key_present_but_invalid(self):
        """A key that exists but Google rejects must not read as ok either."""
        rt = _ar.GeminiRuntime()
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'bad-key'}):
            with patch.object(rt, 'resolve_binary', return_value=Path('/fake/gemini')):
                with patch.object(rt, '_probe_live_quota', return_value={
                        'reachable': True, 'ok': False, 'quota_status': 'unknown',
                        'tier': 'unknown', 'quota_id': None, 'quota_value': None,
                        'invalid_key': True, 'error_text': 'API key not valid.'}):
                    result = rt.auth_probe()
        assert result['ok'] is False
        assert result['status'] == 'invalid_api_key'

    def test_gemini_auth_probe_never_spends_a_call_with_no_key(self):
        """No credential at all → auth_probe must return not_logged_in WITHOUT
        ever invoking the live probe (nothing to spend a call against, and
        spending one would just be a guaranteed-401 waste)."""
        rt = _ar.GeminiRuntime()
        with patch.dict('os.environ', {}, clear=True):
            with patch.object(rt, 'resolve_binary', return_value=Path('/fake/gemini')):
                with patch.object(rt, '_probe_live_quota') as probe:
                    result = rt.auth_probe()
        probe.assert_not_called()
        assert result['status'] == 'not_logged_in'

    def test_gemini_auth_probe_not_installed(self):
        """GeminiRuntime.auth_probe() returns not_installed when binary missing."""
        rt = _ar.GeminiRuntime()
        with patch.object(rt, 'resolve_binary', return_value=None):
            result = rt.auth_probe()
        assert result['ok'] is False
        assert result['status'] == 'not_installed'

    def test_gemini_auth_probe_updates_cache(self):
        """auth_probe() updates the internal cache so auth_status() reflects it."""
        rt = _ar.GeminiRuntime()
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'k'}):
            with patch.object(rt, 'resolve_binary', return_value=Path('/fake/gemini')):
                with patch.object(rt, '_probe_live_quota', return_value={
                        'reachable': True, 'ok': True, 'quota_status': 'ok',
                        'tier': 'unknown', 'quota_id': None, 'quota_value': None,
                        'invalid_key': False, 'error_text': None}):
                    rt.auth_probe()
        assert rt._auth_cache['status'] == 'ok'
        assert rt.auth_status()['status'] == 'ok'

    def test_gemini_health_check_reflects_a_prior_quota_exceeded_probe(self):
        """MC-934: once an explicit probe finds the key quota-exceeded, health_check()
        (the cheap, cached path the Settings pill/poll actually reads) must keep
        reporting that — not drift back to 'ok' just because the env var is still
        set. This is what makes 'must not read as green' durable across a page
        reload instead of a one-frame status line."""
        rt = _ar.GeminiRuntime()
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'k'}):
            with patch.object(rt, 'resolve_binary', return_value=Path('/fake/gemini')):
                with patch.object(rt, '_probe_live_quota', return_value={
                        'reachable': True, 'ok': False, 'quota_status': 'exceeded',
                        'tier': 'free', 'quota_id': 'x-FreeTier', 'quota_value': '20',
                        'invalid_key': False, 'error_text': 'exhausted'}):
                    rt.auth_probe()
                with patch('mc.agent_runtime.subprocess.run') as mock_run:
                    mock_run.return_value.stdout = 'gemini 1.2.3'
                    mock_run.return_value.stderr = ''
                    health = rt.health_check()
        assert health.auth_state.status == 'quota_exceeded'

    def test_abc_auth_logout_default(self):
        """ABC default auth_logout returns ok=False for providers that override nothing."""
        # GeminiRuntime doesn't override auth_logout — uses ABC default
        rt = _ar.GeminiRuntime()
        result = rt.auth_logout()
        assert result['ok'] is False
        assert 'error' in result


# ── Flask route tests ─────────────────────────────────────────────────────────


class TestAuthRoutes:
    @pytest.fixture(autouse=True)
    def _dashboard_passcode(self, monkeypatch, tmp_path):
        from mc.blueprints import local_auth

        monkeypatch.setattr(local_auth, 'LOCAL_AUTH_PATH', tmp_path / 'auth.json')
        monkeypatch.setattr(local_auth, '_LOCAL_AUTH_FAILS', {})
        local_auth._local_auth_set_passcode('auth-route-test-passcode')

    """Route-level tests via Flask test client."""

    def _patch_claude_state(self, srv, state):
        """Patch _claude_auth_state in the server module."""
        srv._claude_auth_state.clear()
        srv._claude_auth_state.update(state)
        # Re-register hook so the generic route picks up the patched state
        _ar._CLAUDE_HOOKS['auth_status'] = lambda: dict(srv._claude_auth_state)

    def test_shim_vs_generic_auth_status_identical(self):
        """Old /api/claude/auth-status and new /api/agent/claude/auth-status return same payload."""
        c, srv = _get_flask_client()
        test_state = {
            'ok': False,
            'reason': 'not_logged_in',
            'last_error_text': 'Please run /login',
            'detected_at': 12345.0,
            'last_probe_at': None,
        }
        self._patch_claude_state(srv, test_state)

        resp_shim = c.get('/api/claude/auth-status')
        resp_new = c.get('/api/agent/claude/auth-status')

        assert resp_shim.status_code == 200
        assert resp_new.status_code == 200

        payload_shim = json.loads(resp_shim.data)
        payload_new = json.loads(resp_new.data)

        assert payload_shim == payload_new, (
            f"Shim and generic route payloads differ:\n"
            f"  shim: {payload_shim}\n"
            f"  new:  {payload_new}"
        )

    def test_shim_vs_generic_auth_probe_identical(self):
        """Old /api/claude/auth-probe and new /api/agent/claude/auth-probe share same logic."""
        c, srv = _get_flask_client()

        # Mock _run_claude_auth_probe to avoid actual subprocess
        probe_result = {
            'ok': True,
            'reason': None,
            'last_error_text': None,
            'detected_at': None,
            'last_probe_at': _time.time(),
        }
        _ar._CLAUDE_HOOKS['auth_probe'] = lambda: dict(probe_result)

        resp_shim = c.post('/api/claude/auth-probe')
        resp_new = c.post('/api/agent/claude/auth-probe')

        assert resp_shim.status_code == 200
        assert resp_new.status_code == 200

        payload_shim = json.loads(resp_shim.data)
        payload_new = json.loads(resp_new.data)

        assert payload_shim == payload_new

    def test_unknown_provider_returns_404(self):
        """Unknown provider names return 404 on all generic auth routes."""
        c, _ = _get_flask_client()
        for path in [
            '/api/agent/nonexistent/auth-status',
            '/api/agent/nonexistent/auth-probe',
            '/api/agent/nonexistent/auth-logout',
        ]:
            method = 'GET' if path.endswith('auth-status') else 'POST'
            resp = c.open(path, method=method, json={'passcode': 'auth-route-test-passcode'})
            assert resp.status_code == 404, f"{path} should return 404, got {resp.status_code}"
            body = json.loads(resp.data)
            assert 'error' in body

    def test_unknown_provider_auth_login_returns_404(self):
        """auth-login with unknown provider returns 404."""
        c, _ = _get_flask_client()
        resp = c.post('/api/agent/nonexistent/auth-login', json={'passcode': 'auth-route-test-passcode'})
        assert resp.status_code == 404
        assert 'error' in json.loads(resp.data)

    def test_gemini_auth_status_well_formed(self):
        """GET /api/agent/gemini/auth-status returns a well-formed JSON response."""
        c, _ = _get_flask_client()
        resp = c.get('/api/agent/gemini/auth-status')
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert 'ok' in body
        assert isinstance(body['ok'], bool)

    def test_gemini_auth_probe_well_formed(self):
        """POST /api/agent/gemini/auth-probe returns a well-formed JSON response."""
        c, _ = _get_flask_client()
        with patch.object(_ar.GeminiRuntime, 'resolve_binary', return_value=None):
            resp = c.post('/api/agent/gemini/auth-probe')
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert 'ok' in body
        assert body['ok'] is False
        assert 'status' in body
        assert body['status'] == 'not_installed'

    def test_gemini_auth_probe_with_key_well_formed(self):
        """Gemini auth-probe with GEMINI_API_KEY set + a live call that succeeds
        returns ok=True. (MC-934: the route now depends on a real API call, so
        the underlying live-probe method is mocked here — no real network.)"""
        c, _ = _get_flask_client()
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'test-key-abc'}):
            with patch.object(_ar.GeminiRuntime, 'resolve_binary',
                               return_value=Path('/fake/gemini')):
                with patch.object(_ar.GeminiRuntime, '_probe_live_quota', return_value={
                        'reachable': True, 'ok': True, 'quota_status': 'ok',
                        'tier': 'unknown', 'quota_id': None, 'quota_value': None,
                        'invalid_key': False, 'error_text': None}):
                    resp = c.post('/api/agent/gemini/auth-probe')
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body['ok'] is True
        assert body['status'] == 'ok'
        assert body['method'] == 'env:GEMINI_API_KEY'

    def test_gemini_auth_probe_quota_exceeded_well_formed(self):
        """MC-934: quota-exceeded must round-trip through the route as ok=False,
        status='quota_exceeded' — this is the exact case Settings must NOT
        render green."""
        c, _ = _get_flask_client()
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'test-key-abc'}):
            with patch.object(_ar.GeminiRuntime, 'resolve_binary',
                               return_value=Path('/fake/gemini')):
                with patch.object(_ar.GeminiRuntime, '_probe_live_quota', return_value={
                        'reachable': True, 'ok': False, 'quota_status': 'exceeded',
                        'tier': 'free', 'quota_id': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier',
                        'quota_value': '20', 'invalid_key': False,
                        'error_text': 'You exceeded your current quota.'}):
                    resp = c.post('/api/agent/gemini/auth-probe')
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body['ok'] is False
        assert body['status'] == 'quota_exceeded'
        assert body['tier'] == 'free'

    def test_claude_auth_logout_not_supported(self):
        """POST /api/agent/claude/auth-logout returns ok=False (no programmatic logout)."""
        c, _ = _get_flask_client()
        resp = c.post('/api/agent/claude/auth-logout', json={'passcode': 'auth-route-test-passcode'})
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body['ok'] is False
        assert 'error' in body

    def test_gemini_auth_logout_not_supported(self):
        """POST /api/agent/gemini/auth-logout returns ok=False (ABC default)."""
        c, _ = _get_flask_client()
        resp = c.post('/api/agent/gemini/auth-logout', json={'passcode': 'auth-route-test-passcode'})
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body['ok'] is False
        assert 'error' in body

    def test_claude_login_launch_shim_calls_generic(self):
        """POST /api/claude/login-launch delegates to agent_auth_login('claude').

        This is the unverifiable host-terminal fallback (2026-09-22 fix): the
        frontend's single "Sign in" button only reaches it when
        /auth-login-remote reports remote_capable:False. Popen(shell=True)
        returns as soon as the shell spawns, so the route can never confirm a
        window actually opened — it must say `verified: False` rather than a
        bare `ok: True`, the same honesty contract as the provider-install
        terminal fix (docs/_journal/provider-install-terminal-popout.md)."""
        c, _ = _get_flask_client()
        # Patch _launch_terminal_for_binary to avoid OS interaction.
        # It moved to the agent_routes blueprint (1.12); the login-launch route
        # calls ITS module-local copy, so patch there (not server).
        from mc.blueprints import agent_routes as _bp_agent
        with patch.object(_bp_agent, '_launch_terminal_for_binary', return_value=None):
            with patch.object(_ar.ClaudeRuntime, 'resolve_binary',
                               return_value=Path('/fake/claude')):
                resp = c.post('/api/claude/login-launch', json={'passcode': 'auth-route-test-passcode'})
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body['ok'] is True
        assert body['verified'] is False
        assert body['command'] == str(Path('/fake/claude'))

    def test_agent_auth_login_binary_missing_returns_400(self):
        """auth-login returns 400 when provider binary is not installed."""
        c, _ = _get_flask_client()
        with patch.object(_ar.GeminiRuntime, 'resolve_binary', return_value=None):
            resp = c.post('/api/agent/gemini/auth-login', json={'passcode': 'auth-route-test-passcode'})
        assert resp.status_code == 400
        assert 'error' in json.loads(resp.data)

    def test_agent_provider_login_launch_reports_unverified(self):
        """POST /api/agent/provider/<name>/login-launch is the OTHER
        host-terminal route (legacy, kept for the `walkthrough` install flow)
        that hits the same unverifiable Popen(shell=True) launcher — must
        carry the same `verified: False` / `command` honesty fields as the
        auth-login fallback above, not a bare `ok: True`."""
        c, _ = _get_flask_client()
        from mc.blueprints import agent_routes as _bp_agent
        with patch.object(_bp_agent, '_launch_terminal_for_binary', return_value=None):
            with patch.object(_ar.GeminiRuntime, 'resolve_binary',
                               return_value=Path('/fake/gemini')):
                resp = c.post('/api/agent/provider/gemini/login-launch', json={'passcode': 'auth-route-test-passcode'})
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body['ok'] is True
        assert body['verified'] is False
        assert body['command'] == str(Path('/fake/gemini'))

    def test_agent_provider_login_launch_unknown_provider_404(self):
        c, _ = _get_flask_client()
        resp = c.post('/api/agent/provider/nonexistent/login-launch', json={'passcode': 'auth-route-test-passcode'})
        assert resp.status_code == 404


# ── Remote/captured login — MC-927 URL-surfacing fallback ────────────────────
# `_launch_terminal_for_binary` opens a window on the HOST, invisible over the
# tunnel. `/api/agent/<provider>/auth-login-remote` captures the CLI's OAuth
# URL from a piped subprocess instead — verified (2026-08-31, real `claude`
# binary, no mocking) to work for claude; gemini's auth flow is an Ink TUI
# that produces no output at all without a real TTY, so it correctly reports
# remote_capable:False here rather than hanging or faking a URL.

import os as _os
import shutil as _shutil

_HAS_CLAUDE_CLI = _shutil.which('claude') is not None
# `claude auth login` opens an OAuth consent tab in the operator's real browser.
# Unattended agents run the suite dozens of times a day, so this must be opt-in.
_LIVE_AUTH_OK = _os.environ.get('MC_LIVE_AUTH_TESTS') == '1'


class TestRemoteLogin:
    def _reset_sessions(self):
        from mc.blueprints import agent_routes as ar
        with ar._captured_login_lock:
            ar._captured_login_sessions.clear()

    def test_auth_login_argv_default_is_none(self):
        """Base AgentRuntime.auth_login_argv is opt-in — default None means
        'use the host-terminal fallback', not a spawnable command."""
        assert _ar.GeminiRuntime.auth_login_argv(None, '/fake/gemini') is None  # type: ignore[arg-type]

    def test_claude_auth_login_argv(self):
        rt = _ar.ClaudeRuntime.__new__(_ar.ClaudeRuntime)
        assert rt.auth_login_argv('/fake/claude') == ['/fake/claude', 'auth', 'login']

    def test_extract_login_url_strips_trailing_punctuation(self):
        from mc.blueprints import agent_routes as ar
        text = 'If the browser did not open, visit: https://claude.com/x?y=1&z=2\nPaste code'
        assert ar._extract_login_url(text) == 'https://claude.com/x?y=1&z=2'
        assert ar._extract_login_url('no url here') is None

    def test_remote_login_unknown_provider_404(self):
        c, _ = _get_flask_client()
        resp = c.post('/api/agent/nonexistent/auth-login-remote')
        assert resp.status_code == 404

    def test_remote_login_binary_missing_400(self):
        c, _ = _get_flask_client()
        with patch.object(_ar.ClaudeRuntime, 'resolve_binary', return_value=None):
            resp = c.post('/api/agent/claude/auth-login-remote')
        assert resp.status_code == 400

    def test_remote_login_not_capable_without_pty_reports_plainly(self):
        """Gemini has no auth_login_argv override AND no real-PTY backend is
        available — the route must say so (200, remote_capable:False)
        instead of hanging or spawning a CLI that will never emit anything
        over a pipe. (MC-928: when a PTY IS available this path instead
        launches a PTY terminal session — see the sibling test below.)"""
        from mc.blueprints import agent_routes as ar
        c, _ = _get_flask_client()
        with patch.object(_ar.GeminiRuntime, 'resolve_binary',
                           return_value=Path('/fake/gemini')), \
             patch.object(ar.pty_backend, 'pty_available', return_value=False):
            resp = c.post('/api/agent/gemini/auth-login-remote')
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body['ok'] is False
        assert body['remote_capable'] is False
        assert 'console' in body['error']

    def test_remote_login_falls_back_to_pty_when_available(self):
        """MC-928: a provider whose CLI needs a real console (gemini) gets a
        real-PTY terminal pop-out session instead of a plain 'no', once a
        PTY backend is available — the general fix the URL-capture path
        above was a stopgap for. launch_pty_session itself is exercised
        directly by tests/test_terminal_routes.py; here we only need to
        confirm the route wires into it and shapes the response."""
        from mc.blueprints import agent_routes as ar
        c, _ = _get_flask_client()
        with patch.object(_ar.GeminiRuntime, 'resolve_binary',
                           return_value=Path('/fake/gemini')), \
             patch.object(ar.pty_backend, 'pty_available', return_value=True), \
             patch.object(ar, 'launch_pty_session', return_value=('abc123', None)) as mock_launch:
            resp = c.post('/api/agent/gemini/auth-login-remote')
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body == {
            'ok': True,
            'remote_capable': True,
            'pty': True,
            'session_id': 'abc123',
            'command': str(Path('/fake/gemini')),
        }
        mock_launch.assert_called_once()
        assert mock_launch.call_args.args[1] == str(Path('/fake/gemini'))

    def test_remote_login_pty_launch_failure_reports_not_capable(self):
        """A PTY backend is installed but the spawn itself fails (e.g. the
        binary vanished between resolve_binary() and spawn()) — still a
        plain 200/remote_capable:False, not a 500."""
        from mc.blueprints import agent_routes as ar
        c, _ = _get_flask_client()
        with patch.object(_ar.GeminiRuntime, 'resolve_binary',
                           return_value=Path('/fake/gemini')), \
             patch.object(ar.pty_backend, 'pty_available', return_value=True), \
             patch.object(ar, 'launch_pty_session', return_value=(None, 'boom')):
            resp = c.post('/api/agent/gemini/auth-login-remote')
        assert resp.status_code == 200
        body = json.loads(resp.data)
        assert body == {'ok': False, 'remote_capable': False, 'error': 'boom'}

    def test_auth_login_pty_extra_default_is_bare(self):
        """Base AgentRuntime.auth_login_pty_extra is opt-in — a runtime that
        doesn't override it (e.g. Claude, which uses the plain-pipe
        auth_login_argv path instead) gets (None, None): bare binary, no
        extra env, today's behaviour unchanged."""
        rt = _ar.ClaudeRuntime.__new__(_ar.ClaudeRuntime)
        assert rt.auth_login_pty_extra('/fake/claude') == (None, None)

    def test_codex_auth_login_pty_extra(self):
        rt = _ar.CodexRuntime.__new__(_ar.CodexRuntime)
        assert rt.auth_login_pty_extra('/fake/codex') == (['login', '--device-auth'], None)

    def test_gemini_auth_login_pty_extra(self):
        rt = _ar.GeminiRuntime.__new__(_ar.GeminiRuntime)
        assert rt.auth_login_pty_extra('/fake/gemini') == (None, {'NO_BROWSER': '1'})

    def test_qwen_auth_login_pty_extra(self):
        rt = _ar.QwenRuntime.__new__(_ar.QwenRuntime)
        assert rt.auth_login_pty_extra('/fake/qwen') == (None, {'NO_BROWSER': '1'})

    def test_remote_login_pty_passes_runtime_argv_and_env_extra(self):
        """agent_auth_login_remote's PTY branch must forward the runtime's
        auth_login_pty_extra() into launch_pty_session — this is what makes
        `codex login --device-auth` / NO_BROWSER=1 actually reach the spawn
        instead of the bare binary with no env."""
        from mc.blueprints import agent_routes as ar
        c, _ = _get_flask_client()
        with patch.object(_ar.CodexRuntime, 'resolve_binary',
                           return_value=Path('/fake/codex')), \
             patch.object(ar.pty_backend, 'pty_available', return_value=True), \
             patch.object(ar, 'launch_pty_session', return_value=('abc123', None)) as mock_launch:
            resp = c.post('/api/agent/codex/auth-login-remote')
        assert resp.status_code == 200
        mock_launch.assert_called_once()
        _, kwargs = mock_launch.call_args
        assert kwargs['argv_extra'] == ['login', '--device-auth']
        assert kwargs['env_extra'] is None

    def test_remote_login_pty_passes_gemini_env_extra(self):
        from mc.blueprints import agent_routes as ar
        c, _ = _get_flask_client()
        with patch.object(_ar.GeminiRuntime, 'resolve_binary',
                           return_value=Path('/fake/gemini')), \
             patch.object(ar.pty_backend, 'pty_available', return_value=True), \
             patch.object(ar, 'launch_pty_session', return_value=('abc123', None)) as mock_launch:
            resp = c.post('/api/agent/gemini/auth-login-remote')
        assert resp.status_code == 200
        mock_launch.assert_called_once()
        _, kwargs = mock_launch.call_args
        assert kwargs['argv_extra'] is None
        assert kwargs['env_extra'] == {'NO_BROWSER': '1'}

    @pytest.mark.skipif(not (_HAS_CLAUDE_CLI and _LIVE_AUTH_OK),
                        reason='needs claude CLI and MC_LIVE_AUTH_TESTS=1 '
                               '(spawns a real login, opens a browser tab)')
    def test_remote_login_claude_captures_real_url(self):
        """End-to-end against the REAL claude binary (no mocking): spawns
        `claude auth login`, waits for the URL, submits a bogus code, and
        confirms the CLI is still alive to retry (verified interactively:
        a wrong code re-prompts rather than exiting)."""
        from mc.blueprints import agent_routes as ar
        self._reset_sessions()
        c, _ = _get_flask_client()
        try:
            resp = c.post('/api/agent/claude/auth-login-remote')
            assert resp.status_code == 200
            body = json.loads(resp.data)
            assert body['remote_capable'] is True
            assert body['status'] == 'url_ready', body
            assert body['url'].startswith('https://claude.com/')

            # Second call while in-flight must reuse the session, not spawn a
            # competing process fighting the first for the same stdin.
            with ar._captured_login_lock:
                pid_before = ar._captured_login_sessions['claude']['proc'].pid
            resp2 = c.post('/api/agent/claude/auth-login-remote')
            assert json.loads(resp2.data)['url'] == body['url']
            with ar._captured_login_lock:
                assert ar._captured_login_sessions['claude']['proc'].pid == pid_before

            status_resp = c.get('/api/agent/claude/auth-login-remote/status')
            assert json.loads(status_resp.data)['status'] == 'url_ready'

            code_resp = c.post('/api/agent/claude/auth-login-remote/code',
                                json={'code': 'bogus-test-code-not-real'})
            assert code_resp.status_code == 200
            code_body = json.loads(code_resp.data)
            assert code_body['still_running'] is True
            assert 'invalid' in code_body['output_tail'].lower()
        finally:
            # Kill the subprocess THIS TEST spawned — not a by-name sweep.
            with ar._captured_login_lock:
                session = ar._captured_login_sessions.pop('claude', None)
            if session is not None:
                try:
                    session['proc'].kill()
                except Exception:
                    pass

    def test_remote_login_code_with_no_session_404(self):
        self._reset_sessions()
        c, _ = _get_flask_client()
        resp = c.post('/api/agent/claude/auth-login-remote/code', json={'code': 'x'})
        assert resp.status_code == 404


# ── Mode-B structured-error auth detection (2026-06-22 regression) ────────────
# A Claude API 401 in Mode B arrives as a structured `result` event that parses
# as JSON, so the non-JSON-only line scanner never saw it and the cached state
# stayed at its optimistic ok:True default — "Settings says signed in, real run
# is 401". These lock the structured scan + the honest pill mapping.

class TestStructuredAuthDetection:
    def _reset(self):
        import mc.state as st
        st._claude_auth_state.update(ok=True, reason=None, last_error_text=None,
                                     detected_at=None, last_probe_at=None)
        return st

    def test_modeb_structured_401_flips_state(self):
        """is_error result carrying a 401 must flip ok:False (the core gap)."""
        st = self._reset()
        from mc.blueprints import agent_routes as ar
        ar._scan_result_event_for_auth({
            'type': 'result', 'subtype': 'error_during_execution', 'is_error': True,
            'result': 'API Error: 401 {"type":"error","error":{"type":"authentication_error"}}',
        })
        assert st._claude_auth_state['ok'] is False
        assert st._claude_auth_state['reason'] == 'invalid_api_key'

    def test_clean_success_is_positive_confirmation(self):
        """A clean success clears stale errors and stamps last_probe_at."""
        st = self._reset()
        st._claude_auth_state.update(ok=False, reason='invalid_api_key')
        from mc.blueprints import agent_routes as ar
        ar._scan_result_event_for_auth({'type': 'result', 'subtype': 'success',
                                        'is_error': False, 'result': 'ok'})
        assert st._claude_auth_state['ok'] is True
        assert st._claude_auth_state['last_probe_at'] is not None

    def test_assistant_prose_does_not_trip(self):
        """Prose mentioning 401/login in a NON-error result must not flip auth."""
        self._reset()
        import mc.state as st
        from mc.blueprints import agent_routes as ar
        ar._scan_result_event_for_auth({
            'type': 'result', 'subtype': 'success', 'is_error': False,
            'result': 'the user might not be logged in; saw a 401 in unrelated code',
        })
        assert st._claude_auth_state['ok'] is True

    def test_broadened_sentinels(self):
        """OAuth-expired and bare-401 forms are now recognized."""
        from mc.blueprints import agent_routes as ar
        assert ar._scan_for_auth_error('OAuth token has expired') == 'not_logged_in'
        assert ar._scan_for_auth_error('401 Unauthorized') == 'invalid_api_key'
        assert ar._scan_for_auth_error('all good, nothing here') is None

    def test_pill_status_derives_from_ok_not_dead_key(self):
        """Health hook must not read the nonexistent state['state'] key.

        Verified ok -> 'ok'; failure -> reason; never-probed default -> 'unknown'.
        """
        import server
        st = self._reset()
        # never probed -> unknown (not a false "signed in")
        assert server._claude_health_check_hook().auth_state.status == 'unknown'
        # verified ok
        st._claude_auth_state.update(ok=True, last_probe_at=_time.time())
        assert server._claude_health_check_hook().auth_state.status == 'ok'
        # failure surfaces the reason
        st._claude_auth_state.update(ok=False, reason='invalid_api_key')
        assert server._claude_health_check_hook().auth_state.status == 'invalid_api_key'

    def test_health_check_reports_version_and_binary_path_on_success(self):
        """Claude was the only provider hardcoding version=None/binary_path=None
        (agent_providers 'ver=(blank)' on a clean VM even though `claude` was
        installed and on PATH). The hook must now resolve+probe like the other
        runtimes do."""
        import server
        from mc import cli_health_version
        self._reset()
        with patch.object(server, '_resolve_claude', return_value='/fake/claude.cmd'):
            with patch.object(server, 'shutil') as mock_shutil:
                mock_shutil.which.return_value = '/fake/claude.cmd'
                with patch.object(cli_health_version, 'subprocess') as mock_subprocess:
                    mock_subprocess.run.return_value.stdout = '2.1.280 (Claude Code)\n'
                    mock_subprocess.run.return_value.stderr = ''
                    mock_subprocess.run.return_value.returncode = 0
                    health = server._claude_health_check_hook()
        assert health.installed is True
        assert health.binary_path == Path('/fake/claude.cmd')
        assert health.version == '2.1.280 (Claude Code)'

    def test_health_check_version_degrades_to_none_without_raising(self):
        """A failed/slow --version probe must not raise or block the route."""
        import server
        from mc import cli_health_version
        self._reset()
        with patch.object(server, '_resolve_claude', return_value='/fake/claude.cmd'):
            with patch.object(server, 'shutil') as mock_shutil:
                mock_shutil.which.return_value = '/fake/claude.cmd'
                with patch.object(cli_health_version, 'subprocess') as mock_subprocess:
                    mock_subprocess.run.side_effect = OSError('boom')
                    health = server._claude_health_check_hook()
        assert health.installed is True
        assert health.binary_path == Path('/fake/claude.cmd')
        assert health.version is None

    def test_health_check_skips_version_probe_when_not_installed(self):
        """Not installed -> no subprocess spawned, binary_path stays None."""
        import server
        self._reset()
        with patch.object(server, '_resolve_claude', return_value='claude'):
            with patch.object(server, 'shutil') as mock_shutil:
                mock_shutil.which.return_value = None
                with patch.object(server, 'subprocess') as mock_subprocess:
                    health = server._claude_health_check_hook()
        assert health.installed is False
        assert health.binary_path is None
        assert health.version is None
        mock_subprocess.run.assert_not_called()


# ── MC-934(b)(c) — quota-warning signal read from clayrune.log ────────────────
# _recent_quota_failures parses the `[runtime-error] provider=... model=...
# session=... ts=...: detail` lines _runtime_log_completion writes (MC-935),
# and _model_quota_blocked uses that to refuse re-dispatching a model that is
# guaranteed to fail again within the same quota window. Both are pure
# file-read / string functions — DATA_DIR is repointed at tmp_path so no test
# ever touches the real clayrune.log.


class TestRecentQuotaFailures:
    @pytest.fixture()
    def logenv(self, tmp_path, monkeypatch):
        from mc.blueprints import agent_routes as ar
        data_dir = tmp_path / 'data' / 'projects'
        data_dir.mkdir(parents=True)
        monkeypatch.setattr(ar, 'DATA_DIR', data_dir)
        log_dir = tmp_path / 'data' / 'logs'
        log_dir.mkdir(parents=True)
        log_path = log_dir / 'clayrune.log'
        return {'ar': ar, 'log_path': log_path}

    def _write(self, logenv, lines):
        logenv['log_path'].write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def test_no_log_file_returns_empty(self, logenv):
        assert logenv['ar']._recent_quota_failures('gemini') == {}

    def test_parses_a_quota_line_for_the_right_provider_and_model(self, logenv):
        self._write(logenv, [
            "[runtime-error] provider=gemini model=gemini-3.6-flash "
            "session=s1 ts=2026-09-02T10:00:00Z: [API Error: 429 quota exceeded]",
        ])
        out = logenv['ar']._recent_quota_failures('gemini')
        assert 'gemini-3.6-flash' in out
        assert out['gemini-3.6-flash']['ts'] == '2026-09-02T10:00:00Z'
        assert 'quota' in out['gemini-3.6-flash']['detail'].lower()

    def test_ignores_a_different_provider(self, logenv):
        self._write(logenv, [
            "[runtime-error] provider=codex model=gpt-5.4 "
            "session=s1 ts=2026-09-02T10:00:00Z: quota exceeded",
        ])
        assert logenv['ar']._recent_quota_failures('gemini') == {}

    def test_ignores_a_non_quota_failure(self, logenv):
        """A network blip or auth error is not a quota signal — must not warn
        the model picker about a class of failure a retry could fix."""
        self._write(logenv, [
            "[runtime-error] provider=gemini model=gemini-3.6-flash "
            "session=s1 ts=2026-09-02T10:00:00Z: network timeout",
        ])
        assert logenv['ar']._recent_quota_failures('gemini') == {}

    def test_last_occurrence_wins(self, logenv):
        self._write(logenv, [
            "[runtime-error] provider=gemini model=gemini-3.6-flash "
            "session=s1 ts=2026-09-02T09:00:00Z: quota exceeded (first)",
            "[runtime-error] provider=gemini model=gemini-3.6-flash "
            "session=s2 ts=2026-09-02T11:00:00Z: quota exceeded (second)",
        ])
        out = logenv['ar']._recent_quota_failures('gemini')
        assert out['gemini-3.6-flash']['ts'] == '2026-09-02T11:00:00Z'
        assert 'second' in out['gemini-3.6-flash']['detail']

    def test_unrelated_log_noise_is_skipped(self, logenv):
        self._write(logenv, [
            "some boot banner line",
            "[dispatch] provider=gemini model=gemini-3.6-flash session=s1",
            "[runtime-error] provider=gemini model=gemini-3.6-flash "
            "session=s1 ts=2026-09-02T10:00:00Z: quota exceeded",
        ])
        out = logenv['ar']._recent_quota_failures('gemini')
        assert list(out.keys()) == ['gemini-3.6-flash']


class TestModelQuotaBlocked:
    @pytest.fixture()
    def logenv(self, tmp_path, monkeypatch):
        from mc.blueprints import agent_routes as ar
        data_dir = tmp_path / 'data' / 'projects'
        data_dir.mkdir(parents=True)
        monkeypatch.setattr(ar, 'DATA_DIR', data_dir)
        log_dir = tmp_path / 'data' / 'logs'
        log_dir.mkdir(parents=True)
        return {'ar': ar, 'log_path': log_dir / 'clayrune.log'}

    def _write_failure(self, logenv, ts, model='gemini-3.6-flash', provider='gemini'):
        logenv['log_path'].write_text(
            f"[runtime-error] provider={provider} model={model} "
            f"session=s1 ts={ts}: [API Error: 429 quota exceeded]\n",
            encoding='utf-8')

    def test_no_history_is_not_blocked(self, logenv):
        assert logenv['ar']._model_quota_blocked('gemini', 'gemini-3.6-flash') == ''

    def test_recent_failure_blocks_with_an_explanation(self, logenv):
        from datetime import datetime, timezone
        recent = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
        self._write_failure(logenv, recent)
        msg = logenv['ar']._model_quota_blocked('gemini', 'gemini-3.6-flash')
        assert msg
        assert 'gemini-3.6-flash' in msg
        assert 'quota' in msg.lower()

    def test_old_failure_outside_the_window_does_not_block(self, logenv):
        from datetime import datetime, timezone, timedelta
        old = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat().replace('+00:00', 'Z')
        self._write_failure(logenv, old)
        assert logenv['ar']._model_quota_blocked('gemini', 'gemini-3.6-flash') == ''

    def test_failure_on_a_different_model_does_not_block_this_one(self, logenv):
        from datetime import datetime, timezone
        recent = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
        self._write_failure(logenv, recent, model='gemini-3.6-flash')
        assert logenv['ar']._model_quota_blocked('gemini', 'gemini-flash-lite-latest') == ''

    def test_dispatch_refuses_a_model_with_a_fresh_quota_failure(self, logenv, monkeypatch):
        """End-to-end: _dispatch_agent_internal must raise before ever reaching
        _dispatch_via_runtime for a model MC just watched fail on quota."""
        from datetime import datetime, timezone
        ar = logenv['ar']
        recent = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
        self._write_failure(logenv, recent)
        monkeypatch.setattr(ar, 'load_project',
                            lambda pid: {'id': 'tc', 'name': 'TC',
                                        'project_path': str(logenv['log_path'].parent),
                                        'provider': 'claude'})
        called = {'hit': False}

        def _fake_runtime_dispatch(*a, **kw):
            called['hit'] = True
            return 'sid'
        monkeypatch.setattr(ar, '_dispatch_via_runtime', _fake_runtime_dispatch)
        with pytest.raises(ValueError, match='quota'):
            ar._dispatch_agent_internal('tc', 'do a thing', provider_override='gemini',
                                        model_override='gemini-3.6-flash')
        assert called['hit'] is False
