"""Caller and transport checks for browser pane routes."""
from functools import wraps

from flask import g, jsonify, request

from mc import browser_operate, caller_attribution, state
from mc.secrets_caller_attended import classify_caller

PIPE_REQUIRED = ('Unattended browser operate requires Chromium CDP over a pipe. '
                 'Close WebSocket browser panes and reopen them with browser_cdp_pipe enabled.')
SESSION_PIPE_REQUIRED = ('Chat grants require Chromium CDP over a pipe. '
                         'Close this browser pane and reopen it with browser_cdp_pipe enabled.')


def attribution() -> caller_attribution.Attribution:
    if 'browser_attribution' not in g:
        g.browser_attribution = caller_attribution.request_attribution(
            request, state.agent_sessions, state.tracked_processes)
    return g.browser_attribution


def chat_cli_caller(att: caller_attribution.Attribution) -> bool:
    """Require the chat's live CLI root for manual IP grants."""
    if att.status != caller_attribution.ATTRIBUTED or att.pid is None:
        return False
    if state.tracked_processes.get(att.pid, {}).get('type') == 'agent_job':
        return False
    proc = state.agent_sessions.get(att.session_id, {}).get('proc')
    if getattr(proc, 'pid', None) != att.pid:
        return False
    try:
        return proc.poll() is None
    except (OSError, ValueError):
        return False


def refuse_dashboard(action: str):
    status = attribution().status
    if status == caller_attribution.ATTRIBUTED:
        return jsonify({'error': 'human_only',
                        'message': f'Only a person at the Clayrune dashboard can {action}.'}), 403
    if status == caller_attribution.UNAVAILABLE and browser_operate.enabled():
        return jsonify({'error': 'caller_unknown',
                        'message': 'The browser dashboard could not resolve the caller.'}), 403
    return None


def raw_read_allowed() -> bool:
    att = attribution()
    if att.status == caller_attribution.UNATTRIBUTED and (
        request.headers.get('Origin') or request.headers.get('Sec-Fetch-Site')
    ):
        return True
    unattended, _, _ = classify_caller(
        request, state.agent_sessions, state.tracked_processes, attribution=att)
    return not unattended


def dashboard_only(action: str):
    def decorate(view):
        @wraps(view)
        def run(*args, **kwargs):
            refused = refuse_dashboard(action)
            return refused if refused is not None else view(*args, **kwargs)
        return run
    return decorate


def dashboard_stream(body):
    if attribution().status != caller_attribution.UNAVAILABLE:
        return body

    def while_disabled():
        for chunk in body:
            if browser_operate.enabled():
                return
            yield chunk

    return while_disabled()


def pane_uses_pipe(pane: dict) -> bool:
    from mc.blueprints import browser_routes as br
    return br._cdp_transport(pane) is not None


def enable_transport_error() -> str | None:
    from mc.blueprints import browser_routes as br
    if not br._cdp_transport_wanted(None, False):
        return PIPE_REQUIRED
    with br.browser_lock:
        if any(pane.get('status') == 'running' and not pane_uses_pipe(pane)
               for pane in br.browser_sessions.values()):
            return PIPE_REQUIRED
    return None


def managed_launch(data: dict, url: str):
    """Reserve the existing profile's guarded target without launching a pane."""
    from mc.browser_page_controls import PageAccess, PageError, cdp_error, error_body, navigate, target
    from mc.blueprints import browser_routes as br

    att = attribution()
    if att.status != caller_attribution.ATTRIBUTED and (
        request.headers.get('Origin') or request.headers.get('Sec-Fetch-Site')
    ):
        return refuse_dashboard('launch a browser pane')
    unattended, _, owner = classify_caller(request, state.agent_sessions, state.tracked_processes, attribution=att)
    attended = not unattended and bool(owner)
    access = PageAccess(True, 'launch', owner, attended=attended,
                        chat_cli=attended and chat_cli_caller(att))
    outcome = 'ok'
    try:
        if not attended and not browser_operate.enabled():
            raise PageError('unattended_operate_disabled',
                            'Unattended browser operate is switched off in Settings.', 403)
        if not owner:
            raise PageError('caller_unknown', 'A verified managed agent session is required.', 403)
        profile = data.get('profile')
        if profile is None and not data.get('ephemeral'):
            profile = br._default_profile()
        profile = profile.strip().lower() if isinstance(profile, str) else ''
        pane = br._session_using_profile(profile) if profile else None
        if pane is None:
            raise PageError('profile_not_open', 'Open the named profile at the dashboard first.', 409)
        access.set_session(pane['session_id'])
        # Target setup validates an explicit destination before opening the tab.
        with target(access, {'action': 'navigate', 'url': url}) as (conn, _):
            page = access.frame(conn, allow_blank=True) if url == 'about:blank' else navigate(conn, access, url)
        final_url = 'about:blank' if access.lease and page['url'] == access.lease.marker else page['url']
        return jsonify({'session_id': access.tab_session_id, 'target_id': access.target_id,
                        'agent_tab': True, 'reused': True, 'url': final_url, 'profile': profile}), 200
    except Exception as exc:
        error = cdp_error(exc, 'launch')
        outcome = error.kind
        if not isinstance(exc, PageError) and error.kind == 'cdp_error':
            br._log(f'[browser] managed launch failed: {type(exc).__name__}', flush=True)
        return jsonify(error_body(error, 'launch', suggest_session_grant=attended)), error.status
    finally:
        access.audit(outcome)


def refuse_stop(data: dict):
    """A managed caller may release only its own lease through Stop."""
    from mc import browser_agent_tabs, browser_session_grant

    att = attribution()
    sid = data.get('session_id')
    if att.status == caller_attribution.ATTRIBUTED and isinstance(sid, str):
        tab = browser_agent_tabs.get_tab(sid)
        if tab is not None and tab.control and att.session_id and tab.owner == att.session_id:
            if not isinstance(tab.control.grant, browser_session_grant.SessionGrant) or chat_cli_caller(att):
                return None
    return refuse_dashboard('stop the browser pane')
