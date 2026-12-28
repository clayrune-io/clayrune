"""Read a native date control in isolation and edit its Chromium segments by key."""
from __future__ import annotations

from collections.abc import Callable, Generator, Iterator
from datetime import date
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from flask import Blueprint, jsonify, request

from mc import state
from mc.browser_route_access import dashboard_only, refuse_unresolved_dashboard

Command = tuple[str, dict[str, Any], str | None]
_DAY = 86_400_000
_KINDS = ('date', 'time', 'datetime-local', 'month', 'week')
_DATE = r'(?P<year>[0-9]{4,6})-(?P<month>[0-9]{2})-(?P<day>[0-9]{2})'
_TIME = r'(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2})(?::(?P<second>[0-9]{2})(?:\.(?P<millisecond>[0-9]{1,3}))?)?'
_FORMATS = {
    'date': _DATE,
    'time': _TIME,
    'datetime-local': _DATE + '[T ]' + _TIME,
    'month': r'(?P<year>[0-9]{4,6})-(?P<month>[0-9]{2})',
    'week': r'(?P<year>[0-9]{4,6})-W(?P<week>[0-9]{2})',
}
_STEP = {'date': _DAY, 'time': 1000, 'datetime-local': 1000, 'month': 1, 'week': 7 * _DAY}
_KEY_CODES = {'Backspace': 8, 'Escape': 27, 'ArrowUp': 38}
_SNAPSHOT = r'''async function(kinds, expectedOpen) {
    if (!(this instanceof HTMLInputElement) || !kinds.includes(this.type)
        || this.matches(':disabled') || this.readOnly) return null;
    // Opening and closing the native widget can finish after the input CDP
    // reply. Let the renderer settle without holding up the pane reader.
    const until = performance.now() + 180;
    let open = this.matches(':open');
    while (expectedOpen !== null && open !== expectedOpen && this.isConnected && performance.now() < until) {
        await new Promise(resolve => setTimeout(resolve, 12));
        open = this.matches(':open');
    }
    if (!this.isConnected || this.matches(':disabled') || this.readOnly) return null;
    if (!open && this.getRootNode().activeElement !== this) return null;
    const attr = name => (this.getAttribute(name) || '').slice(0, 64);
    return {open, type: this.type, value: this.value, required: this.required,
            min: attr('min'), max: attr('max'), step: attr('step'), base: attr('value')};
}'''


def snapshot(sid: str | None, oid: str, expected_open: bool | None = None) -> Command:
    return ('Runtime.callFunctionOn', {'objectId': oid, 'functionDeclaration': _SNAPSHOT,
            'arguments': [{'value': _KINDS}, {'value': expected_open}],
            'awaitPromise': True, 'returnByValue': True}, sid)


def has_date_type(attrs: list[str]) -> bool:
    return any(name == 'type' and value.lower() in _KINDS for name, value in zip(attrs[::2], attrs[1::2]))


def _parse(kind: str, value: str) -> tuple[int, dict[str, str]]:
    match = re.fullmatch(_FORMATS[kind], value)
    if not match:
        raise ValueError('invalid date or time')
    parts = {key: text for key, text in match.groupdict().items() if text is not None}
    time_ms = days = 0
    if 'hour' in parts:
        parts.setdefault('second', '00')
        parts['millisecond'] = parts.get('millisecond', '').ljust(3, '0')
        hour, minute, second = (int(parts[key]) for key in ('hour', 'minute', 'second'))
        if hour > 23 or minute > 59 or second > 59:
            raise ValueError('invalid time')
        time_ms = ((hour * 60 + minute) * 60 + second) * 1000 + int(parts['millisecond'])
    if 'year' in parts:
        year = int(parts['year'])
        if not 1 <= year <= 275760:
            raise ValueError('invalid year')
        parts['year'] = str(year).zfill(4)
        cycles, offset = divmod(year - 1, 400)
        if kind == 'month':
            month = date(offset + 1, int(parts['month']), 1).month
            return (year - 1970) * 12 + month - 1, parts
        native = (date.fromisocalendar(offset + 1, int(parts['week']), 1) if kind == 'week'
                  else date(offset + 1, int(parts['month']), int(parts['day'])))
        days = native.toordinal() + cycles * 146097 - date(1970, 1, 1).toordinal()
    stamp = days * _DAY + time_ms
    if stamp > 8_640_000_000_000_000:
        raise ValueError('invalid date')
    return stamp, parts


def _number(kind: str, value: str) -> int | None:
    try:
        return _parse(kind, value)[0]
    except ValueError:
        return None


def allowed(menu: dict[str, Any], value: str) -> bool:
    if not value:
        return not menu['required']
    kind = menu['type']
    stamp = _number(kind, value)
    if stamp is None:
        return False
    low, high = _number(kind, menu['min']), _number(kind, menu['max'])
    if kind == 'time' and low is not None and high is not None and low > high:
        if high < stamp < low:
            return False
    elif (low is not None and stamp < low) or (high is not None and stamp > high):
        return False
    raw = menu['step']
    if raw.lower() == 'any':
        return True
    try:
        step = Decimal(raw)
        if not step.is_finite() or step <= 0 or not -30 <= step.adjusted() <= 30:
            raise InvalidOperation
    except InvalidOperation:
        step = Decimal(60 if kind in ('time', 'datetime-local') else 1)
    base = low if low is not None else _number(kind, menu['base'])
    if base is None:
        base = -3 * _DAY if kind == 'week' else 0
    # Fractional HTML steps are valid even when the control represents whole units.
    # Use integer arithmetic so very fine steps and large years do not round.
    numerator, denominator = step.as_integer_ratio()
    return (stamp - base) * denominator % (numerator * _STEP[kind]) == 0


def _keys(name: str, sid: str | None) -> Iterator[Command]:
    literal = len(name) == 1
    code = 'Digit' + name if literal else name
    keycode = ord(name) if literal else _KEY_CODES[name]
    params = {'key': name, 'code': code, 'windowsVirtualKeyCode': keycode}
    yield 'Input.dispatchKeyEvent', {**params, **({'text': name} if literal else {}),
                                    'type': 'keyDown' if literal else 'rawKeyDown'}, sid
    yield 'Input.dispatchKeyEvent', {**params, 'type': 'keyUp'}, sid


def _fields(node: dict[str, Any]) -> Iterator[tuple[str, int, dict[str, str]]]:
    attrs = _attributes(node)
    prefix = '-webkit-datetime-edit-'
    pseudo = attrs.get('pseudo', '')
    if pseudo.startswith(prefix) and pseudo.endswith('-field') and attrs.get('role') == 'spinbutton':
        yield pseudo[len(prefix):-len('-field')], node['backendNodeId'], attrs
    for child in node.get('children', ()):
        yield from _fields(child)


def _attributes(node: dict[str, Any]) -> dict[str, str]:
    attributes = node.get('attributes', [])
    return dict(zip(attributes[::2], attributes[1::2]))


def open_picker(sid: str | None, oid: str,
                key_sid: str | None) -> Generator[Command, dict[str, Any], dict[str, Any] | None]:
    data = (yield snapshot(sid, oid, expected_open=True)).get('result', {}).get('value')
    if not data or not data['open']:
        return None
    for _ in range(3):
        for command in _keys('Escape', key_sid):
            yield command
        current = (yield snapshot(sid, oid, expected_open=False)).get('result', {}).get('value')
        if not current:
            return None
        if not current['open']:
            return current
    return None


def apply(data: dict[str, Any], value: str, sid: str | None, oid: str,
          key_sid: str | None) -> Generator[Command, dict[str, Any], bool]:
    current = (yield snapshot(sid, oid)).get('result', {}).get('value')
    signature = ('type', 'value', 'required', 'min', 'max', 'step', 'base')
    if not current or current['open'] or any(current[key] != data[key] for key in signature):
        return False
    kind = data['type']
    if value and value == current['value']:
        return True
    result = yield 'DOM.describeNode', {'objectId': oid, 'depth': -1, 'pierce': True}, sid
    roots = result.get('node', {}).get('shadowRoots', ())
    desired = _parse(kind, value)[1] if value else {}
    fields = [field for root in roots if root.get('shadowRootType') == 'user-agent'
              for field in _fields(root)]
    ampm = any(part == 'ampm' for part, *_ in fields)
    if desired and ampm and 'hour' in desired:
        hour = int(desired['hour'])
        desired.update(hour=str(hour % 12 or 12).zfill(2), ampm=str(int(hour >= 12)))
    for part, backend_id, attrs in fields:
        if 'disabled' in attrs or attrs.get('aria-disabled') == 'true':
            continue
        if value and part not in desired:
            continue
        # A real UA shadow segment gives us the order and identity, independent
        # of the page language, text direction, or surrounding author shadows.
        yield 'DOM.focus', {'backendNodeId': backend_id}, sid
        if part == 'ampm' and value:
            # An empty symbolic segment can take one key to initialise and a
            # second to toggle. Read Chromium's numeric state in either locale.
            keys = ('ArrowUp', 'ArrowUp')
        else:
            keys = ('Backspace', *desired.get(part, ''))
        for key in keys:
            focused = (yield snapshot(sid, oid)).get('result', {}).get('value')
            if not focused or focused['open'] or any(focused[k] != data[k] for k in signature if k != 'value'):
                return False
            if part == 'ampm' and value:
                segment = yield 'DOM.describeNode', {'backendNodeId': backend_id, 'depth': 0}, sid
                state_attrs = _attributes(segment.get('node', {}))
                wanted = int(state_attrs.get('aria-valuemin', '1')) + int(desired[part])
                if state_attrs.get('aria-valuenow') == str(wanted):
                    break
            for command in _keys(key, key_sid):
                yield command
    actual = (yield snapshot(sid, oid)).get('result', {}).get('value')
    if not actual:
        return False
    if not value:
        return actual['value'] == ''
    return _number(kind, actual['value']) == _number(kind, value)


def register_routes(bp: Blueprint, tab_allowed: Callable[[dict[str, Any], str], bool]) -> None:
    @bp.post('/api/browser/date-picker')
    @dashboard_only('answer a browser date or time picker')
    def answer_date_picker():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get('session_id'), str):
            return jsonify({'error': 'invalid_request'}), 400
        pane = state.browser_sessions.get(data['session_id'])
        if not pane or pane.get('status') != 'running':
            return jsonify({'error': 'unknown_session'}), 404
        if refused := refuse_unresolved_dashboard(pane):
            return refused
        menu = pane.get('date_picker')
        if (not menu or data.get('id') != menu['id'] or data.get('target_id') != menu['target_id']
                or not tab_allowed(pane, menu['target_id'])):
            return jsonify({'error': 'date_picker_changed'}), 409
        action, value = data.get('action'), data.get('value')
        if action == 'cancel' and value is None:
            pass
        elif action != 'apply' or not isinstance(value, str) or len(value) > 32 or not allowed(menu, value):
            return jsonify({'error': 'invalid_date_value'}), 400
        with state.browser_lock:
            if pane.get('date_picker') is not menu or pane.get('date_picker_pending') == menu['id']:
                return jsonify({'error': 'date_picker_changed'}), 409
            pane['date_picker_pending'] = menu['id']
            pane['cmd_queue'].put(('_date_picker_answer', {'menu': menu, 'value': value}))
        return jsonify({'ok': True}), 202
