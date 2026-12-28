"""Keep confirmed browser action failures as host-only, in-memory notices."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import re
from threading import Lock
from typing import Any, Literal, TypedDict
from urllib.parse import urlsplit

from mc import browser_http_signin


Kind = Literal['navigation_blocked', 'navigation_failed', 'navigation_http_error',
               'popup_blocked', 'popup_closed', 'popup_ended_lease', 'http_signin_human_only']


class _NoticeDetail(TypedDict, total=False):
    message: str


class Notice(_NoticeDetail):
    kind: Kind
    host: str | None


@dataclass(frozen=True)
class _Entry:
    seq: int
    target: str
    private: bool
    notice: Notice


class _Notices:
    def __init__(self):
        self.lock = Lock()
        self.seq = 0
        self.entries: deque[_Entry] = deque(maxlen=32)

    def add(self, target: str, private: bool, notice: Notice) -> None:
        with self.lock:
            self.seq += 1
            self.entries.append(_Entry(self.seq, target, private, notice))

    def after(self, seq: int, target: str | None, allow_chat_grant: bool) -> tuple[int, list[Notice]]:
        with self.lock:
            return self.seq, [e.notice for e in self.entries
                              if e.seq > seq and (target is None or target == e.target)
                              and (allow_chat_grant or not e.private)]


def checkpoint(pane: dict[str, Any]) -> int:
    notices: _Notices | None = pane.get('action_notices')
    return notices.seq if notices else 0


def notices_after(pane: dict[str, Any], seq: int, *, target: str | None = None,
                  allow_chat_grant: bool = True) -> tuple[int, list[Notice]]:
    notices: _Notices | None = pane.get('action_notices')
    return notices.after(seq, target, allow_chat_grant) if notices else (seq, [])


@dataclass(frozen=True)
class ActionWindow:
    pane: dict[str, Any]
    target: str
    seq: int

    def fields(self) -> dict[str, list[Notice]]:
        _, notices = notices_after(self.pane, self.seq, target=self.target)
        return {'notices': notices} if notices else {}


def hostname(url: str) -> str | None:
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    return host if host and re.fullmatch(r'[a-z0-9_.:-]{1,253}', host) else None


@dataclass(frozen=True)
class _Scope:
    target: str
    guarded: bool
    private: bool = False


@dataclass
class _Page:
    scope: _Scope
    target: str
    opener: str | None
    host: str | None
    main_request: str | None = None


@dataclass(frozen=True)
class _Navigation:
    scope: _Scope
    host: str | None
    method: str


class DocumentOutcomes:
    """Observe document traffic on the existing browser-level CDP connection."""

    def __init__(self, pane: dict[str, Any]):
        self.pane = pane
        self.pages: dict[str, _Page] = {}
        self.requests: dict[tuple[str, str], _Navigation] = {}
        self.closing: dict[str, tuple[_Scope, Notice]] = {}

    def watch(self, msg: dict[str, Any], *, lease_root: str | None = None, private: bool = False) -> bool:
        params = msg['params']
        info = params['targetInfo']
        kind = info['type']
        parent = self.pages.get(msg.get('sessionId', ''))
        if kind != 'page' and (kind != 'iframe' or (lease_root is None and parent is None)):
            return False
        target = info['targetId']
        scope = (_Scope(lease_root, True, private) if lease_root else
                 parent.scope if parent and kind == 'iframe' else _Scope(target, False))
        opener = info.get('openerId') if not scope.guarded and kind == 'page' else None
        self.pages[params['sessionId']] = _Page(scope, target, opener, hostname(info.get('url', '')))
        return True

    def expect_popup_close(self, sid: str, kind: Kind, url: str = '') -> None:
        page = self.pages.get(sid)
        if page:
            self.closing.setdefault(page.target, (page.scope, {
                'kind': kind, 'host': hostname(url) or page.host,
            }))

    def refused(self, sid: str, host: str | None, network_id: str | None = None) -> None:
        page = self.pages.get(sid)
        if page:
            if network_id:
                self.requests.pop((sid, network_id), None)
            self._publish(page.scope, {'kind': 'navigation_blocked', 'host': host})

    def event(self, msg: dict[str, Any]) -> None:
        method = msg.get('method')
        params = msg.get('params') or {}
        if method == 'Target.targetDestroyed':
            if closure := self.closing.pop(params.get('targetId', ''), None):
                self._publish(*closure)
        elif method == 'Target.detachedFromTarget':
            sid = params.get('sessionId', '')
            self.pages.pop(sid, None)
            for key in tuple(self.requests):
                if key[0] == sid:
                    self.requests.pop(key)
        elif method in ('Network.requestWillBeSent', 'Network.responseReceived',
                        'Network.loadingFailed', 'Network.loadingFinished'):
            self._network(method, msg.get('sessionId', ''), params)

    def _network(self, method: str, sid: str, params: dict[str, Any]) -> None:
        page = self.pages.get(sid)
        request_id = params.get('requestId')
        if page is None or not isinstance(request_id, str):
            return
        key = sid, request_id
        if method == 'Network.requestWillBeSent':
            if params.get('type') == 'Document':
                self._started(key, page, params)
            return
        if method == 'Network.responseReceived' and params.get('response', {}).get('status', 0) < 400:
            return
        navigation = self.requests.pop(key, None)
        if method == 'Network.responseReceived' and self._signin(page, params, navigation):
            return
        if navigation is None or method == 'Network.loadingFinished':
            return
        if method == 'Network.responseReceived':
            # The site answered, and its page may be usable (a sign-in or bot-check page).
            kind: Kind = 'navigation_http_error'
        elif params.get('blockedReason'):
            kind = 'navigation_blocked'
        elif not params.get('canceled') and params.get('errorText') != 'net::ERR_ABORTED':
            kind = 'navigation_failed'
        else:
            return
        self._publish(navigation.scope, {'kind': kind, 'host': navigation.host})

    def _signin(self, page: _Page, params: dict[str, Any], navigation: _Navigation | None) -> bool:
        response = params.get('response', {})
        if response.get('status') != 401 or not browser_http_signin.challenge_scheme(response.get('headers', {})):
            return False
        url = response.get('url', '')
        if page.scope.guarded:
            self._publish(page.scope, {'kind': 'http_signin_human_only', 'host': hostname(url),
                                      'message': browser_http_signin.HUMAN_ONLY})
            return True
        return bool(navigation and params.get('frameId') == page.target
                    and params.get('requestId') == page.main_request
                    and browser_http_signin.offer(self.pane, page.target, url, navigation.method))

    def _started(self, key: tuple[str, str], page: _Page, params: dict[str, Any]) -> None:
        req = params.get('request', {})
        host = hostname(req.get('url', ''))
        scope = page.scope
        if previous := self.requests.get(key):
            scope = previous.scope  # redirects keep the original action's scope
        elif params.get('frameId') == page.target:
            if page.opener:
                scope = _Scope(page.opener, False)
            page.opener = None
        if params.get('frameId') == page.target:
            page.host = host
            page.main_request = key[1]
            if not scope.guarded and self.pane.get('http_signin'):
                browser_http_signin.forget(self.pane, page.target)
        if key not in self.requests and len(self.requests) >= 128:
            self.requests.pop(next(iter(self.requests)))
        self.requests[key] = _Navigation(scope, host, req.get('method', ''))

    def _publish(self, scope: _Scope, notice: Notice) -> None:
        if not scope.guarded and scope.target not in self.pane.get('tabs', {}):
            return  # detached, restored, or hidden read tab
        notices: _Notices = self.pane.setdefault('action_notices', _Notices())
        notices.add(scope.target, scope.private, notice)
        from mc.browser_stream import bump
        bump(self.pane, 'action_notices_seq')
