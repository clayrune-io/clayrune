"""Dashboard-only Basic and Digest authentication for top-level page loads.

The existing Network observer detects a challenge without Fetch. A human
submission arms Fetch for one exact GET in the human tab, supplies the answer
at most once, then removes the interceptor. The agent lease owns its own Fetch
connection and never enters this retry path.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from threading import Lock
from time import monotonic
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from flask import Blueprint, jsonify, request

from mc import state
from mc.browser_route_access import dashboard_only, refuse_unresolved_dashboard

_LOCK = Lock()
_SCHEMES = {'basic', 'digest'}
_TIMEOUT = 15.0
HUMAN_ONLY = 'Only a person can answer a site sign-in in a dashboard browser tab.'


def challenge_scheme(headers: dict[str, Any]) -> str | None:
    for name, value in headers.items():
        if name.lower() != 'www-authenticate' or not isinstance(value, str):
            continue
        # Repeated headers are joined with newlines in CDP. A single header
        # can also list challenges, with commas allowed inside quoted realms.
        for line in value.splitlines():
            unquoted = re.sub(r'"(?:[^"\\]|\\.)*"', '""', line)
            match = re.search(r'(?:^|,)\s*(basic|digest)(?=\s|$)', unquoted, re.IGNORECASE)
            if match:
                return match[1].lower()
    return None


def origin(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if (parts.scheme not in ('http', 'https') or not host or parts.username is not None
            or not re.fullmatch(r'[a-z0-9_.:-]{1,253}', host)):
        return None
    host = f'[{host}]' if ':' in host else host
    default_port = 443 if parts.scheme == 'https' else 80
    return f'{parts.scheme}://{host}' + (f':{port}' if port is not None and port != default_port else '')


@dataclass(frozen=True)
class Challenge:
    target: str
    url: str
    origin: str
    retryable: bool
    id: str = field(default_factory=lambda: uuid4().hex)
    message: str | None = None

    def public(self) -> dict[str, Any]:
        return {'id': self.id, 'target_id': self.target, 'origin': self.origin, 'retryable': self.retryable,
                'message': self.message}


def _human_tab(pane: dict[str, Any], target: str) -> bool:
    tab = pane.get('tabs', {}).get(target)
    return (tab is not None and not tab.get('agent_control')
            and pane.get('page_disposition', {}).get(target) not in ('agent-control', 'agent-popup', 'hidden'))


def _bump(pane: dict[str, Any]) -> None:
    from mc.browser_stream import bump
    bump(pane, 'http_signin_seq')


def forget(pane: dict[str, Any], target: str) -> None:
    with _LOCK:
        if pane.get('http_signin', {}).pop(target, None) is not None:
            _bump(pane)


def offer(pane: dict[str, Any], target: str, url: str, method: str) -> bool:
    site = origin(url)
    if not site or len(url) > 8192 or not _human_tab(pane, target):
        return False
    normalized = urlunsplit(urlsplit(url)._replace(fragment=''))
    with _LOCK:
        pane.setdefault('http_signin', {})[target] = Challenge(target, normalized, site, method == 'GET')
        _bump(pane)
    return True


def visible(pane: dict[str, Any], target: str | None) -> dict[str, Any] | None:
    if target and _human_tab(pane, target):
        with _LOCK:
            challenge = pane.get('http_signin', {}).get(target)
            return challenge.public() if challenge else None
    return None


@dataclass
class Answer:
    challenge: Challenge
    username: str = field(repr=False)
    password: str = field(repr=False)

    def clear(self) -> None:
        self.username = self.password = ''


def session_ended(pane: dict[str, Any]) -> None:
    with _LOCK:
        if answer := pane.pop('http_signin_answer', None):
            answer.clear()
        pane.pop('http_signin', None)
        pane.pop('http_signin_busy', None)


@dataclass
class Attempt:
    answer: Answer
    sid: str | None
    enabled_id: int
    deadline: float = field(default_factory=lambda: monotonic() + _TIMEOUT)
    navigation_id: int | None = None
    fetch_id: str | None = None
    supplied: bool = False


class SignIn:
    def __init__(self, pane: dict[str, Any], send: Callable[..., int]):
        self.pane = pane
        self.send = send
        self.attempt: Attempt | None = None
        # Exclude the sign-in tab and its frames from the auth trace after it
        # receives credentials. A site can put its request headers in its own
        # response or console output, in addition to CDP emitting extra headers.
        self.private_sids: set[str | None] = set()
        self.parents: dict[str, str | None] = {}

    def start(self, answer_id: str) -> None:
        with _LOCK:
            answer = self.pane.get('http_signin_answer')
            if not answer or answer.challenge.id != answer_id:
                return
            del self.pane['http_signin_answer']
            challenge = answer.challenge
            target = challenge.target
            tab = self.pane.get('tabs', {}).get(target, {})
            current = self.pane.get('http_signin', {}).get(target)
            if (self.attempt or current is not challenge or self.pane.get('active_target_id') != target
                    or not _human_tab(self.pane, target)):
                answer.clear()
                return
            del self.pane['http_signin'][target]
            self.pane['http_signin_busy'] = True
            _bump(self.pane)
        # CDP patterns interpret * and ? as wildcards and backslash as escape.
        pattern = re.sub(r'([\\*?])', r'\\\1', challenge.url)
        sid = tab.get('session_id')
        try:
            cmd = self.send('Fetch.enable', {'handleAuthRequests': True, 'patterns': [
                {'urlPattern': pattern, 'resourceType': 'Document', 'requestStage': 'Request'},
            ]}, session_id=sid)
        except Exception:
            answer.clear()
            with _LOCK:
                self.pane.pop('http_signin_busy', None)
            raise
        self.attempt = Attempt(answer, sid, cmd)

    def finish(self, message: str | None = None) -> None:
        if attempt := self.attempt:
            self.attempt = None
            attempt.answer.clear()
            with _LOCK:
                self.pane.pop('http_signin_busy', None)
            self.send('Fetch.disable', {}, session_id=attempt.sid)
            previous = attempt.answer.challenge
            if message and _human_tab(self.pane, previous.target):
                with _LOCK:
                    self.pane.setdefault('http_signin', {}).setdefault(previous.target, Challenge(
                        previous.target, previous.url, previous.origin, previous.retryable, message=message,
                    ))
                    _bump(self.pane)

    def cancel_for_input(self, method: str, params: dict[str, Any]) -> None:
        if method not in ('Page.navigate', 'Page.reload', 'Page.navigateToHistoryEntry', '_close_tab'):
            return
        target = params.get('target_id') if method == '_close_tab' else self.pane.get('active_target_id')
        if self.attempt and self.attempt.answer.challenge.target == target:
            self.finish()
        if target and self.pane.get('http_signin'):
            forget(self.pane, target)

    def expire(self) -> None:
        if self.attempt and monotonic() >= self.attempt.deadline:
            self.finish('The sign-in request timed out.')

    def close(self) -> None:
        if self.attempt:
            self.attempt.answer.clear()
            self.attempt = None
        session_ended(self.pane)

    def _credentials(self, p: dict[str, Any], attempt: Attempt) -> None:
        challenge = attempt.answer.challenge
        offered = p.get('authChallenge', {})
        response = {'response': 'CancelAuth'}
        if (not attempt.supplied and attempt.fetch_id == p['requestId']
                and p.get('frameId') == challenge.target
                and origin(offered.get('origin', '')) == challenge.origin
                and offered.get('source') == 'Server'
                and offered.get('scheme', '').lower() in _SCHEMES
                and _human_tab(self.pane, challenge.target)):
            attempt.supplied = True
            self.private_sids.add(attempt.sid)
            response = {'response': 'ProvideCredentials', 'username': attempt.answer.username,
                        'password': attempt.answer.password}
            attempt.answer.clear()
        try:
            self.send('Fetch.continueWithAuth', {'requestId': p['requestId'], 'authChallengeResponse': response},
                      session_id=attempt.sid)
        except Exception as exc:
            # A transport error must never include the outbound parameters.
            raise RuntimeError(f'HTTP sign-in transport failed ({type(exc).__name__})') from None

    def event(self, message: dict[str, Any]) -> bool:
        method = message.get('method')
        attempt = self.attempt
        if attempt is None and method not in ('Target.attachedToTarget', 'Target.detachedFromTarget',
                                              'Target.targetDestroyed'):
            return False
        p = message.get('params') or {}
        sid = message.get('sessionId')
        if method == 'Target.attachedToTarget' and p.get('targetInfo', {}).get('type') == 'iframe':
            self.parents[p['sessionId']] = sid
        elif method == 'Target.detachedFromTarget':
            detached = p.get('sessionId')
            if isinstance(detached, str):
                self.parents.pop(detached, None)
                self.private_sids.discard(detached)
        if method == 'Target.targetDestroyed' and isinstance(p.get('targetId'), str):
            forget(self.pane, p['targetId'])
        if attempt is None:
            return False
        challenge = attempt.answer.challenge
        if method == 'Target.targetDestroyed' and p.get('targetId') == challenge.target:
            attempt.answer.clear()
            self.attempt = None  # The target closed, so its interception has already ended.
            with _LOCK:
                self.pane.pop('http_signin_busy', None)
            return False
        if (message_id := message.get('id')) is not None:
            if message_id == attempt.enabled_id:
                if 'error' in message:
                    self.finish('The browser could not start sign-in.')
                elif self.pane.get('active_target_id') != challenge.target:
                    self.finish('The browser tab changed before sign-in started.')
                else:
                    attempt.navigation_id = self.send('Page.navigate', {'url': challenge.url}, session_id=attempt.sid)
                return True
            if message_id == attempt.navigation_id:
                self.finish()
                return True
        if sid != attempt.sid:
            return False
        if method == 'Fetch.requestPaused':
            req = p.get('request', {})
            if (attempt.fetch_id is None and p.get('frameId') == challenge.target
                    and req.get('url') == challenge.url and req.get('method') == 'GET'):
                attempt.fetch_id = p['requestId']
            self.send('Fetch.continueRequest', {'requestId': p['requestId']}, session_id=sid)
            return True
        if method == 'Fetch.authRequired':
            self._credentials(p, attempt)
            return True
        return False

    def trace_allowed(self, sid: str | None) -> bool:
        while sid in self.parents:
            if sid in self.private_sids:
                return False
            sid = self.parents[sid]
        return sid not in self.private_sids


def register_routes(bp: Blueprint) -> None:
    @bp.post('/api/browser/http-signin')
    @dashboard_only('answer a browser HTTP sign-in prompt')
    def answer_http_signin():
        if request.content_length is not None and request.content_length > 16_384:
            return jsonify({'error': 'invalid_request'}), 400
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get('session_id'), str):
            return jsonify({'error': 'invalid_request'}), 400
        pane = state.browser_sessions.get(data['session_id'])
        if not pane or pane.get('status') != 'running':
            return jsonify({'error': 'unknown_session'}), 404
        if refused := refuse_unresolved_dashboard(pane):
            return refused
        action, target = data.get('action'), pane.get('active_target_id')
        if action not in ('cancel', 'submit') or not isinstance(target, str):
            return jsonify({'error': 'invalid_request'}), 400
        with _LOCK:
            challenge = pane.get('http_signin', {}).get(target)
            if (not challenge or data.get('target_id') != target or data.get('id') != challenge.id
                    or not _human_tab(pane, target)):
                return jsonify({'error': 'http_signin_changed'}), 409
            if action == 'cancel':
                del pane['http_signin'][target]
                _bump(pane)
                return jsonify({'ok': True})
            if not challenge.retryable:
                return jsonify({'error': 'http_signin_request_cannot_retry'}), 409
            username, password = data.get('username'), data.get('password')
            if (not isinstance(username, str) or not isinstance(password, str)
                    or len(username) > 2048 or len(password) > 2048):
                return jsonify({'error': 'invalid_request'}), 400
            if pane.get('http_signin_answer') is not None or pane.get('http_signin_busy'):
                return jsonify({'error': 'http_signin_pending'}), 409
            pane['http_signin_answer'] = Answer(challenge, username, password)
            pane['cmd_queue'].put(('_http_signin_answer', {'id': challenge.id}))
        return jsonify({'ok': True}), 202
