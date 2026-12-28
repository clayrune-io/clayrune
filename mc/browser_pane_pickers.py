"""Display Chromium's open select menu and commit via its native input path."""
from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from time import monotonic
from typing import Any, Callable
from uuid import uuid4

from flask import Blueprint, jsonify, request

from mc import browser_pane_date_picker as dates, state
from mc.browser_route_access import dashboard_only, refuse_unresolved_dashboard
from mc.browser_stream import bump

_WORLD = 'clayrune-select-menu'
_LIMIT = 10_000
_KEYS = {'Home': 36, 'End': 35, 'ArrowUp': 38, 'ArrowDown': 40, 'Enter': 13, 'Escape': 27}
_SNAPSHOT = r'''function(limit) {
    if (!(this instanceof HTMLSelectElement) || !this.matches(':open') || this.matches(':disabled')
        || this.multiple || this.size > 1 || this.options.length > limit) return null;
    const groups = Array.from(this.querySelectorAll('optgroup'));
    return {selected: this.selectedIndex, options: Array.from(this.options).flatMap((o, index) => {
        const group = o.closest('optgroup');
        if (getComputedStyle(o).display === 'none' || (group && getComputedStyle(group).display === 'none')) return [];
        return [{index, label: o.label.slice(0, 512), disabled: o.disabled || !!group?.disabled,
                 group: group ? groups.indexOf(group) : -1, heading: group?.label.slice(0, 512) || ''}];
    })};
}'''

Command = tuple[str, dict[str, Any], str | None]
Flow = Generator[Command, dict[str, Any], None]


@dataclass(frozen=True)
class Menu:
    target: str
    document: str | None
    sid: str | None
    object_id: str
    group: str
    data: dict[str, Any]
    kind: str = 'select_menu'


def _tab_allowed(pane: dict[str, Any], target: str) -> bool:
    tab = pane.get('tabs', {}).get(target)
    return bool(tab is not None and pane.get('active_target_id') == target
                and not tab.get('agent_control')
                and pane.get('page_disposition', {}).get(target) not in ('agent-control', 'agent-popup', 'hidden'))


def _key_commands(name: str, sid: str | None) -> Generator[Command, None, None]:
    for mode in ('rawKeyDown', 'keyUp'):
        yield ('Input.dispatchKeyEvent', {'type': mode, 'key': name, 'code': name,
                                        'windowsVirtualKeyCode': _KEYS[name]}, sid)


class SelectMenus:
    """The CDP reader advances at most one probe or native answer at a time."""

    def __init__(self, pane: dict[str, Any], send: Callable[..., int]):
        self.pane = pane
        self.send = send
        self.frames: dict[str, str] = {}
        self.menu: Menu | None = None
        self.flow: Flow | None = None
        self.waiting: int | None = None
        self.deadline = 0.0
        self.probe_group: tuple[str, set[str | None]] | None = None
        self.target: str | None = None

    def _advance(self, result: dict[str, Any] | None) -> None:
        if self.flow is None:
            return
        try:
            method, params, sid = next(self.flow) if result is None else self.flow.send(result)
            self.waiting = self.send(method, params, session_id=sid)
        except StopIteration:
            self._stop_flow()
        except Exception as exc:
            print(f'[browser] native picker failed: {type(exc).__name__}', flush=True)
            self.clear()

    def _stop_flow(self) -> None:
        self.waiting = None
        if self.flow is not None:
            self.flow.close()
            self.flow = None
        if self.probe_group is not None:
            group, sessions = self.probe_group
            self.probe_group = None
            for sid in sessions:
                self._release(group, sid)

    def _release(self, group: str, sid: str | None) -> None:
        try:
            self.send('Runtime.releaseObjectGroup', {'objectGroup': group}, session_id=sid)
        except Exception as exc:
            print(f'[browser] native picker object release failed: {type(exc).__name__}', flush=True)

    def _start(self, flow: Flow, target: str) -> None:
        self.flow = flow
        self.target = target
        self.deadline = monotonic() + 5
        self._advance(None)

    def clear(self) -> None:
        self._stop_flow()
        self.target = None
        if self.menu is not None:
            self._dismiss(self.menu)

    def before_input(self, method: str, params: dict[str, Any]) -> None:
        if method in ('Page.navigate', 'Page.reload', '_activate_tab', '_close_tab', '_new_tab'):
            self.clear()
        elif method == 'Input.dispatchMouseEvent' and params.get('type') == 'mousePressed':
            self.clear()
        elif method == 'Input.dispatchKeyEvent' and self.menu is not None:
            self.clear()

    def after_input(self, method: str, params: dict[str, Any], input_id: int) -> None:
        click = (method == 'Input.dispatchMouseEvent' and params.get('type') == 'mouseReleased'
                 and params.get('button') == 'left')
        key = (method == 'Input.dispatchKeyEvent' and params.get('type') == 'keyUp'
               and (params.get('key') in ('F4', 'Enter', ' ')
                    or (params.get('key') == 'ArrowDown' and params.get('modifiers', 0) & 1)))
        if not (click or key):
            return
        target = self.pane.get('active_target_id')
        if isinstance(target, str) and _tab_allowed(self.pane, target):
            self.clear()
            group, sessions = uuid4().hex, set()
            self.probe_group = group, sessions
            self.target = target
            self.deadline = monotonic() + 3
            self.flow = self._probe(target, group, sessions)
            next(self.flow)  # Wait for the mouse release result before inspecting focus.
            self.waiting = input_id

    def _probe(self, target: str, group: str, sessions: set[str | None]) -> Flow:
        yield ('', {}, None)
        tab = self.pane['tabs'][target]
        document, sid = tab.get('loader_id'), tab.get('session_id')
        frame_id = target
        oid = None
        context = None
        for _ in range(32):
            if oid is None:
                sid = self.frames.get(frame_id, sid)
                world = yield ('Page.createIsolatedWorld', {'frameId': frame_id, 'worldName': _WORLD}, sid)
                context = world.get('executionContextId')
                if not context:
                    return
                sessions.add(sid)
                obj = yield ('Runtime.evaluate', {'expression': 'document.activeElement',
                                                  'contextId': context, 'objectGroup': group}, sid)
                oid = obj.get('result', {}).get('objectId')
                if not oid:
                    return
            result = yield self._snapshot(sid, oid)
            if data := result.get('result', {}).get('value'):
                self._publish(Menu(target, document, sid, oid, group, data), sessions)
                return
            result = yield ('DOM.describeNode', {'objectId': oid, 'depth': 0, 'pierce': True}, sid)
            node = result.get('node', {})
            attrs = node.get('attributes', [])
            if node.get('nodeName') == 'INPUT' and dates.has_date_type(attrs):
                data = yield from dates.open_picker(sid, oid, tab.get('session_id'))
                if data:
                    self._publish(Menu(target, document, sid, oid, group, data, 'date_picker'), sessions)
                return
            if node.get('frameId') and node.get('nodeName') in ('IFRAME', 'FRAME'):
                frame_id = node['frameId']
                oid = None
            elif roots := [r for r in node.get('shadowRoots', []) if r.get('shadowRootType') != 'user-agent']:
                root = yield ('DOM.resolveNode', {'backendNodeId': roots[0]['backendNodeId'],
                                                  'executionContextId': context, 'objectGroup': group}, sid)
                root_id = root.get('object', {}).get('objectId')
                if not root_id:
                    return
                obj = yield ('Runtime.callFunctionOn', {'objectId': root_id, 'objectGroup': group,
                             'functionDeclaration': 'function() { return this.activeElement; }'}, sid)
                oid = obj.get('result', {}).get('objectId')
                if not oid:
                    return
            else:
                return

    def _publish(self, menu: Menu, sessions: set[str | None]) -> None:
        self.probe_group = None
        for other in sessions - {menu.sid}:
            self._release(menu.group, other)
        menu.data.update(id=menu.group, target_id=menu.target)
        self.menu = menu
        self.pane[menu.kind] = menu.data
        bump(self.pane, menu.kind + '_seq')

    @staticmethod
    def _snapshot(sid: str | None, oid: str) -> Command:
        return ('Runtime.callFunctionOn', {'objectId': oid, 'functionDeclaration': _SNAPSHOT,
                'arguments': [{'value': _LIMIT}], 'returnByValue': True}, sid)

    def answer(self, params: dict[str, Any]) -> None:
        menu = self.menu
        if (menu is None or self.flow is not None or menu.data is not params['menu']
                or not _tab_allowed(self.pane, menu.target)):
            return
        if self.pane['tabs'][menu.target].get('loader_id') != menu.document:
            self.clear()
            return
        flow = self._answer_date(menu, params['value']) if menu.kind == 'date_picker' else self._answer(menu, params['index'])
        self._start(flow, menu.target)

    def _answer_date(self, menu: Menu, value: str | None) -> Flow:
        applied = value is None
        try:
            if value is not None:
                key_sid = self.pane['tabs'][menu.target].get('session_id')
                applied = yield from dates.apply(menu.data, value, menu.sid, menu.object_id, key_sid)
        finally:
            self._dismiss(menu)
            if not applied:
                self.pane['date_picker_failed'] = {'id': menu.group, 'target_id': menu.target}
                bump(self.pane, 'date_picker_failed_seq')

    def _answer(self, menu: Menu, index: int | None) -> Flow:
        try:
            result = yield self._snapshot(menu.sid, menu.object_id)
            current = result.get('result', {}).get('value')
            if not current:
                return
            sid = self.pane['tabs'][menu.target].get('session_id')
            available = [item['index'] for item in current['options'] if not item['disabled']]
            if index is None or current['options'] != menu.data['options'] or index not in available:
                for command in _key_commands('Escape', sid):
                    yield command
                return
            position = available.index(index)
            from_end = len(available) - 1 - position
            start, arrow, steps = ('Home', 'ArrowDown', position) if position <= from_end else ('End', 'ArrowUp', from_end)
            self.deadline = monotonic() + max(5, steps / 30)
            for name in (start, *([arrow] * steps), 'Enter'):
                for command in _key_commands(name, sid):
                    # A navigation or tab switch between keys invalidates the answer.
                    yield command
        finally:
            self._dismiss(menu)

    def _dismiss(self, menu: Menu) -> None:
        self._release(menu.group, menu.sid)
        if self.menu is menu:
            self.menu = None
            if menu.kind == 'date_picker':
                self.pane.pop('date_picker_pending', None)
            if self.pane.pop(menu.kind, None) is not None:
                bump(self.pane, menu.kind + '_seq')

    def event(self, message: dict[str, Any]) -> bool:
        method = message.get('method')
        params = message.get('params') or {}
        if method == 'Target.attachedToTarget':
            info = params.get('targetInfo', {})
            if info.get('type') == 'iframe':
                self.frames.setdefault(info['targetId'], params['sessionId'])
        elif method == 'Target.detachedFromTarget':
            for frame, sid in tuple(self.frames.items()):
                if sid == params.get('sessionId'):
                    self.frames.pop(frame)
        target = self.target
        menu = self.menu
        navigated = (target and method == 'Page.frameNavigated'
                     and (message.get('sessionId') == self.pane.get('tabs', {}).get(target, {}).get('session_id')
                          or (menu is not None and message.get('sessionId') == menu.sid)))
        detached = (menu is not None and method == 'Target.detachedFromTarget'
                    and params.get('sessionId') == menu.sid)
        if target and (not _tab_allowed(self.pane, target) or navigated or detached):
            self.clear()
        if self.waiting is not None and message.get('id') == self.waiting:
            if 'error' in message or monotonic() >= self.deadline:
                self.clear()
            else:
                self._advance(message.get('result', {}))
            return True
        return False

    def expire(self) -> None:
        if self.waiting is not None and monotonic() >= self.deadline:
            self.clear()


def register_routes(bp: Blueprint) -> None:
    dates.register_routes(bp, _tab_allowed)

    @bp.post('/api/browser/select-menu')
    @dashboard_only('answer a browser select menu')
    def answer_select_menu():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get('session_id'), str):
            return jsonify({'error': 'invalid_request'}), 400
        pane = state.browser_sessions.get(data['session_id'])
        if not pane or pane.get('status') != 'running':
            return jsonify({'error': 'unknown_session'}), 404
        if refused := refuse_unresolved_dashboard(pane):
            return refused
        menu = pane.get('select_menu')
        if (not menu or data.get('id') != menu['id'] or data.get('target_id') != menu['target_id']
                or not _tab_allowed(pane, menu['target_id'])):
            return jsonify({'error': 'select_menu_changed'}), 409
        index = data.get('index')
        if index is not None and (type(index) is not int or not any(
                o['index'] == index and not o['disabled'] for o in menu['options'])):
            return jsonify({'error': 'invalid_option'}), 400
        pane['cmd_queue'].put(('_select_menu_answer', {'menu': menu, 'index': index}))
        return jsonify({'ok': True}), 202
