"""Arm built-in observers in each human tab's top-frame isolated world."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable
from uuid import uuid4

_WORLD = 'clayrune-browser-observers'
_BINDING = 'clayruneDocumentEvent'
Handler = Callable[[str, str | None, str], None]


@dataclass
class Document:
    target: str
    token: str
    context: int | None = None
    waiting: int | None = None


class DocumentObservers:
    def __init__(self, send: Callable[..., int]):
        self.send = send
        self.observers: dict[str, tuple[str, Handler]] = {}
        self.documents: dict[str | None, Document] = {}
        self.pending: dict[int, tuple[str | None, str]] = {}

    def register(self, name: str, source: str, handler: Handler) -> None:
        self.observers[name] = source, handler

    def attach(self, target: str, sid: str | None = None) -> None:
        try:
            self._arm(target, sid)
        except Exception as exc:
            print(f'[browser] document observer attach failed: {exc}', flush=True)

    def _clear(self, sid: str | None) -> None:
        if (document := self.documents.pop(sid, None)) and document.waiting is not None:
            self.pending.pop(document.waiting, None)

    def _arm(self, target: str, sid: str | None, frame: str | None = None) -> None:
        self._clear(sid)
        self.documents[sid] = Document(target, uuid4().hex)
        if frame is None:
            self._queue(sid, 'Page.getFrameTree', {})
        else:
            self._create_world(sid, frame)

    def _queue(self, sid: str | None, method: str, params: dict) -> None:
        command_id = self.send(method, params, session_id=sid)
        self.documents[sid].waiting = command_id
        self.pending[command_id] = sid, method

    def _create_world(self, sid: str | None, frame: str) -> None:
        self._queue(sid, 'Page.createIsolatedWorld', {'frameId': frame, 'worldName': _WORLD})

    def _source(self, token: str) -> str:
        listeners = '\n'.join(
            f'((report) => {{ {source} }})(value => emit({json.dumps(name)}, value));'
            for name, (source, _) in self.observers.items()
        )
        # Back/forward cache and repeated setup can return the same world.
        # Refresh its token so old events cannot act on the current document.
        return f"""(() => {{
            const token = {json.dumps(token)};
            const previous = globalThis.clayruneObserverState;
            if (previous) {{ previous.token = token; return; }}
            const state = globalThis.clayruneObserverState = {{token}};
            const emit = (name, value) => globalThis.{_BINDING}(
                [state.token, name, value].join(':'));
            {listeners}
        }})()"""

    def _answer(self, sid: str | None, method: str, msg: dict) -> None:
        document = self.documents[sid]
        document.waiting = None
        result = msg.get('result') or {}
        if 'error' in msg or 'exceptionDetails' in result:
            raise RuntimeError(f'{method} rejected observer setup')
        if method == 'Page.getFrameTree':
            self._create_world(sid, result['frameTree']['frame']['id'])
        elif method == 'Page.createIsolatedWorld':
            document.context = result['executionContextId']
            # Enabling Runtime on this session would serialize console values
            # from the main world and can invoke page-defined getters.
            self._queue(sid, 'Runtime.addBinding', {
                'name': _BINDING, 'executionContextId': document.context,
            })
        elif method == 'Runtime.addBinding':
            self._queue(sid, 'Runtime.evaluate', {
                'contextId': document.context, 'expression': self._source(document.token),
            })

    def event(self, msg: dict[str, Any]) -> bool:
        method = msg.get('method')
        params = msg.get('params') or {}
        sid = msg.get('sessionId')
        document = self.documents.get(sid)
        try:
            command_id = msg.get('id')
            if isinstance(command_id, int) and (waiting := self.pending.pop(command_id, None)):
                reply_sid, operation = waiting
                self._answer(reply_sid, operation, msg)
                return True
            if method == 'Runtime.bindingCalled' and params.get('name') == _BINDING:
                token, _, event = params.get('payload', '').partition(':')
                name, _, value = event.partition(':')
                if (document and token == document.token
                        and params.get('executionContextId') == document.context
                        and (observer := self.observers.get(name))):
                    observer[1](document.target, sid, value)
                return True
            if method == 'Page.frameNavigated' and document:
                frame = params.get('frame') or {}
                if not frame.get('parentId') and (frame_id := frame.get('id')):
                    self._arm(document.target, sid, frame_id)
            elif method == 'Target.detachedFromTarget' and params.get('sessionId'):
                self._clear(params['sessionId'])
            elif method == 'Target.targetDestroyed':
                for attached_sid, attached in tuple(self.documents.items()):
                    if attached.target == params.get('targetId'):
                        self._clear(attached_sid)
        except Exception as exc:
            print(f'[browser] document observer failed: {method or "CDP reply"}: {exc}', flush=True)
        return False
