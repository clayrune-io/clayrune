"""Attribution-only human gate for mutating routes that checked no caller
(MC-1179 pass 08 / T8-3 follow-up, gate batch 1).

An agent's Bash `curl` and an unattended session reach every route on the local
API. A route that records "a person clicked", drives the remote-access control
plane, pairs a phone, deletes a project or stops the server must not be
reachable that way. This is the lightest gate the codebase has: no passcode, no
prompt, no UI change. A person at the dashboard (or on the phone / tunnel, whose
requests carry the browser Origin of the page) is served exactly as before.

It composes the two checks `mc.project_publish_gate.require_human_publish` is
built from -- `is_unattended_caller()` and `project_safety_settings.is_agent_caller()`
(browser Origin, then OS attribution of the loopback peer to a managed agent
process) -- and nothing else. It does NOT add an attribution check of its own,
and it does NOT ask for the passcode (publish gate = this + passcode;
`_require_human_passcode` stays the stronger gate for the routes that have it).

`project_safety_settings` imports `workflow_routes`, so it is imported inside
the call, never at module top, to keep the import graph acyclic (same as
`mc.workflow_human_gate`).

Use `@human_only('<what the route does>')` directly under `@bp.route`, above any
other decorator of the view, so the refusal runs before any lookup, validation,
save, thread or outside call. The wrapped view keeps its name, so the Flask
endpoint does not change.
"""
from __future__ import annotations

from functools import wraps

from flask import Response, jsonify


def refuse_non_human(action: str) -> tuple[Response, int] | None:
    """None for a person at the dashboard (or phone/tunnel), else a 403 to return as-is.

    `action` is a plain phrase for the error text, e.g. "stop the Clayrune server".
    """
    from mc.project_safety_settings import is_agent_caller
    from mc.unattended import is_unattended_caller
    if is_unattended_caller() or is_agent_caller():
        return jsonify({
            'error': 'human_only',
            'message': (f'Only a person at the Clayrune dashboard can {action}. '
                        'Agent and unattended callers are refused.'),
        }), 403
    return None


def is_human_reader() -> bool:
    """For a GET that hands a person more than it hands an agent (the
    agent-log and conversation lists show off-the-record chats to the
    dashboard only). Never use it to guard a write: use `refuse_non_human`.

    `refuse_non_human` cannot serve a GET. A browser sends no `Origin` header
    on a same-origin GET, so every dashboard read would be taken for an
    agent's curl. A browser does send `Sec-Fetch-Site` on every fetch, and
    page script cannot set it. So a reader is a person when:

      * OS attribution does not place the caller inside a managed agent's
        process tree (no header talks its way past that), and
      * the request carries `Origin` (a POST-style or cross-origin fetch from
        the app shell), or says `Sec-Fetch-Site: same-origin` and is not a
        top-level navigation (an agent can drive a browser pane to a URL; a
        typed URL arrives as `Sec-Fetch-Site: none` / `Sec-Fetch-Mode:
        navigate`).

    A browser too old to send `Sec-Fetch-Site` is answered as an agent: the
    safe direction.
    """
    from flask import request
    from mc import caller_attribution, state
    env = request.environ
    attribution = caller_attribution.attribute_caller(
        request.remote_addr or '', env.get('REMOTE_PORT'), env.get('SERVER_PORT'),
        caller_attribution.managed_roots(state.agent_sessions, state.tracked_processes))
    if attribution.status == caller_attribution.ATTRIBUTED:
        return False
    headers = request.headers
    if headers.get('Origin'):
        return True
    return ((headers.get('Sec-Fetch-Site') or '').strip().lower() == 'same-origin'
            and (headers.get('Sec-Fetch-Mode') or '').strip().lower() != 'navigate')


def refuse_non_human_reader(action: str) -> tuple[Response, int] | None:
    """`refuse_non_human` for a GET: None for a person at the dashboard, else
    the same 403. For a read that an agent must not get at all (the forget
    records hold a forgotten chat's title and memory lines). It asks
    `is_human_reader`, because `refuse_non_human` reads `Origin` and a
    browser sends none on a same-origin GET."""
    if is_human_reader():
        return None
    return jsonify({
        'error': 'human_only',
        'message': (f'Only a person at the Clayrune dashboard can {action}. '
                    'Agent and unattended callers are refused.'),
    }), 403


def human_only(action: str):
    """Decorator form of `refuse_non_human` for a Flask view."""
    def deco(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            refusal = refuse_non_human(action)
            if refusal is not None:
                return refusal
            return fn(*args, **kwargs)
        return wrapped
    return deco
