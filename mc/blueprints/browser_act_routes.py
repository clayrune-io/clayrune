"""Perform a single element action on a browser target."""
from __future__ import annotations

import json
import math
import re

from flask import Blueprint

from mc import browser_pane_clipboard
from mc import browser_page_controls as pc
from mc.blueprints import browser_routes as br
from mc.blueprints.browser_screenshot_routes import capture_to_file
from mc.browser_control_dom import HELPERS
from mc.browser_cdp_requests import DispatchedTargetChanged, DocumentChanged, TargetChanged

bp = Blueprint('browser_act_routes', __name__)

_ACTIONS = {'click', 'fill', 'select', 'check', 'uncheck', 'focus', 'scroll_into_view',
            'hover', 'type', 'key', 'navigate'}
_VALUE_ACTIONS = {'fill', 'select', 'type'}
_ACTION_ERRORS = {
    'stale_ref': ('the element ref is stale; refresh the element map', 409),
    'not_visible': ('the element has no visible box', 404),
    'not_actionable': ('the element does not support this action', 422),
    'disabled': ('the element is disabled', 409),
    'option_not_found': ('no enabled option matched the value or label', 404),
    'option_ambiguous': ('more than one enabled option matched; use a unique value', 409),
    'input_cancelled': ('the page cancelled the input event', 409),
    'value_rejected': ('the element did not accept the requested value', 422),
    'unsupported': ('this field does not support typing at the caret; use fill', 422),
    'not_checked': ('the element did not reach the requested checked state', 409),
    'hover_blocked': ('the element is outside the viewport or covered', 409),
    'embedded_page': ('unattended actions require a top-level page target', 403),
}

_ACT_JS = r"""(args => {
    __HELPERS__
    const {ref, selector, action, value, unattended} = args;
    const selected = ref === null ? query(selector) : {element:refs.elements.get(ref)};
    const el = selected.element;
    if (!el?.isConnected) return {error:selected.error || (ref === null ? 'selector_not_found' : 'stale_ref')};
    if (unattended && el.matches('iframe, frame, object, embed, fencedframe')) return {error:'embedded_page'};
    if (!rendered(el)) return {error:'not_visible'};
    if (disabled(el) && !['scroll_into_view', 'hover'].includes(action)) return {error:'disabled'};
    const previous_value = valueOf(el);

    const boundType = action === 'type';
    const editing = action === 'fill' || boundType;
    let input_method;
    if (action === 'select' || (editing && el instanceof HTMLSelectElement)) {
        if (!(el instanceof HTMLSelectElement)) return {error:'not_actionable'};
        if (editing) {
            el.focus();
            if (!el.isConnected) return {error:'stale_ref'};
            if (disabled(el)) return {error:'disabled'};
            input_method = 'element';
        }
        const optionsBefore = Array.from(el.options);
        const options = optionsBefore.filter(option => !option.matches(':disabled'));
        const byValue = options.filter(option => option.value === value);
        const matches = byValue.length ? byValue : options.filter(option => option.label === value);
        if (!matches.length) return {error:'option_not_found'};
        if (matches.length > 1) return {error:'option_ambiguous'};
        const option = matches[0];
        const requestedValue = option.value;
        const matchesValue = () => el.isConnected && !disabled(el) &&
            el.selectedOptions.length === 1 && el.value === requestedValue &&
            !el.selectedOptions[0].matches(':disabled');
        el.selectedIndex = option.index;
        if (!matchesValue() || el.selectedOptions[0] !== option) return {error:'value_rejected'};
        const committed = el.value;
        el.dispatchEvent(new Event('input', {bubbles:true, composed:true}));
        // An input handler can revert the selection. A change event then would
        // announce the page's value as though this action had selected it.
        if (matchesValue()) el.dispatchEvent(new Event('change', {bubbles:true}));
        const post_event_value = el.isConnected ? el.value : null;
        const options_rebuilt = !el.isConnected || optionsBefore.length !== el.options.length ||
            optionsBefore.some((option, index) => option !== el.options[index]);
        return {previous_value, value:post_event_value, input_method,
                committed, post_event_value, options_rebuilt};
    } else if (editing) {
        const input = el instanceof HTMLInputElement && ![
            'hidden', 'file', 'checkbox', 'radio', 'range', 'color', 'button', 'submit', 'reset', 'image'
        ].includes(el.type);
        const textarea = el instanceof HTMLTextAreaElement;
        if (el.readOnly) return {error:'not_actionable'};
        if (boundType && el instanceof HTMLInputElement && el.selectionStart === null) {
            return {error:'unsupported'};
        }
        if (!input && !textarea && !el.isContentEditable) {
            if (unattended) return {error:'unsupported'};
            if (!boundType || typeof el.focus !== 'function') return {error:'not_actionable'};
            el.focus();
            if (!el.matches(':focus')) return {error:'not_actionable'};
            input_method = 'native_fallback';
        } else {
            el.focus();
            if (!el.isConnected) return {error:'stale_ref'};
            input_method = 'element';
            if (boundType && !value) return {previous_value, value:valueOf(el), input_method};
            const inputType = boundType ? 'insertText' : value ? 'insertReplacementText' : 'deleteContentBackward';
            const detail = {bubbles:true, composed:true, inputType, data:value || null};
            if (!el.dispatchEvent(new InputEvent('beforeinput', {...detail, cancelable:true}))) {
                return {error:'input_cancelled'};
            }
            if (!el.isConnected) return {error:'stale_ref'};
            if (disabled(el)) return {error:'disabled'};
            if (el.readOnly) return {error:'not_actionable'};
            if (input || textarea) {
                const prototype = input ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
                const old = el.value;
                const caret = el.selectionDirection === 'backward' ? el.selectionStart : el.selectionEnd;
                if (boundType && caret === null) return {error:'unsupported'};
                const newValue = boundType ? old.slice(0, caret) + value + old.slice(caret) : value;
                const setValue = Object.getOwnPropertyDescriptor(prototype, 'value').set;
                setValue.call(el, newValue);
                if (newValue && !el.value) {
                    setValue.call(el, old);
                    return {error:'value_rejected'};
                }
                if (boundType) el.setSelectionRange(caret + value.length, caret + value.length);
            } else if (boundType) {
                const selection = el.ownerDocument.getSelection();
                if (selection?.focusNode && el.contains(selection.focusNode)) {
                    const selected = el.ownerDocument.createRange();
                    selected.setStart(selection.focusNode, selection.focusOffset);
                    selected.collapse(true);
                    const text = el.ownerDocument.createTextNode(value);
                    selected.insertNode(text);
                    selected.setStartAfter(text);
                    selected.collapse(true);
                    selection.removeAllRanges();
                    selection.addRange(selected);
                } else {
                    el.append(value);
                }
            } else {
                el.textContent = value;
            }
            el.dispatchEvent(new InputEvent('input', detail));
            el.dispatchEvent(new Event('change', {bubbles:true}));
        }
    } else if (action === 'check' || action === 'uncheck') {
        const native = el instanceof HTMLInputElement && el.type === 'checkbox';
        const aria = el.getAttribute('role') === 'checkbox';
        if (!native && !aria) return {error:'not_actionable'};
        const checked = () => native ? el.checked : el.getAttribute('aria-checked') === 'true';
        const wanted = action === 'check';
        if (checked() !== wanted) el.click();
        if (checked() !== wanted) return {error:'not_checked'};
    } else if (action === 'click') {
        if (typeof el.click !== 'function') return {error:'not_actionable'};
        el.click();
    } else if (['focus', 'key'].includes(action)) {
        if (typeof el.focus !== 'function') return {error:'not_actionable'};
        el.focus();
        if (document.activeElement !== el) return {error:'not_actionable'};
    } else if (action === 'scroll_into_view') {
        el.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'});
    } else if (action === 'hover') {
        const box = bounds(el);
        if (!onScreen(box)) return {error:'hover_blocked'};
        const x = (Math.max(0, box.x) + Math.min(viewport.width, box.x + box.w)) / 2;
        const y = (Math.max(0, box.y) + Math.min(viewport.height, box.y + box.h)) / 2;
        const hit = document.elementFromPoint(x + viewport.offsetLeft, y + viewport.offsetTop);
        if (!el.contains(hit)) return {error:'hover_blocked'};
        return {previous_value, value:previous_value, point:{x,y}};
    }
    return {previous_value, value:valueOf(el), input_method};
})(__ARGS__)"""


@bp.post('/api/browser/act')
@pc.page_endpoint('act')
def browser_act(conn, pane, access, data):
    action = data.get('action')
    if not isinstance(action, str) or action not in _ACTIONS:
        raise pc.PageError('bad_request', 'action must be one of ' + ', '.join(sorted(_ACTIONS)), 400)
    access.action = 'act:' + action
    if pane is not None:
        browser_pane_clipboard.agent_acted(pane)
    if access.unattended and (action in ('hover', 'key') or (action == 'click' and ('x' in data or 'y' in data))):
        raise pc.PageError('unsupported', 'unattended input requires a bound element action', 422)
    value, screenshot = data.get('value'), data.get('screenshot', False)
    if not isinstance(screenshot, bool):
        raise pc.PageError('bad_request', 'screenshot must be a boolean', 400)
    ref, selector = data.get('ref'), data.get('selector')
    if action == 'navigate':
        if ref is not None or selector is not None or 'x' in data or 'y' in data:
            raise pc.PageError('bad_request', 'navigate takes a URL without an element or coordinates', 400)
        page = access.frame(conn, allow_blank=True)
        final = pc.navigate(conn, access, data.get('url'))
        return _body(conn, pane, access, action, page, final, {}, screenshot)
    count = access.lease.refused[0] if access.lease else 0
    if action == 'click' and ('x' in data or 'y' in data):
        if ref is not None or selector is not None:
            raise pc.PageError('bad_request', 'provide coordinates or an element', 400)
        point = {axis: data.get(axis) for axis in ('x', 'y')}
        if not all(type(v) in (float, int) and 0 <= v <= 100_000 and math.isfinite(v)
                   for v in point.values()):
            raise pc.PageError('bad_request', 'provide finite nonnegative x and y coordinates', 400)
        page = access.observed_frame(conn, data)
        action_conn = pc.document_connection(conn, page)
        visual = action_conn.call('Page.getLayoutMetrics')['cssVisualViewport']
        scale = pc.input_scale(pane, visual['scale'])
        layout_point = {axis: v / scale for axis, v in point.items()}
        if layout_point['x'] >= visual['clientWidth'] or layout_point['y'] >= visual['clientHeight']:
            raise pc.PageError('bad_request', 'click coordinates must be inside the current viewport', 400)
        pc.check_input_target(action_conn, access, page, layout_point)
        pc.assert_same_document(page, access.observed_frame(action_conn, data))
        result = _coordinate_click(action_conn, layout_point)
    else:
        page, result = _act_on_element(conn, access, action, ref, selector, value, data)
    if result.get('tab_changed'):
        if access.lease:
            access.lease.require_current()
        result.update(_click_tab_changed())
        return _body(conn, pane, access, action, page, None, result, False)
    try:
        access.blocked_since(count)
        final = access.frame(conn)
    except Exception as exc:
        if action == 'click' and isinstance(exc, TargetChanged):
            if access.lease:
                access.lease.require_current()
            return _body(conn, pane, access, action, page, None, _click_tab_changed(), False)
        if 'committed' not in result:
            raise
        error = pc.cdp_error(exc, 'act')
        br._log(f'[browser] post-select observation failed session={access.sid}: {error.kind}', flush=True)
        result['observation_error'] = pc.error_body(error, 'act')
        if screenshot:
            result['screenshot_error'] = pc.error_body(error, 'screenshot')
        return _body(conn, pane, access, action, page, None, result, False)
    return _body(conn, pane, access, action, page, final, result, screenshot)


def _act_on_element(conn, access, action, ref, selector, value, data):
    if (ref is None) == (selector is None) or 'x' in data or 'y' in data:
        raise pc.PageError('bad_request', 'provide exactly one of ref or selector', 400)
    if ref is not None and (not isinstance(ref, str) or re.fullmatch(r'[0-9a-f-]{1,64}', ref) is None):
        raise pc.PageError('bad_request', 'ref must come from an element map', 400)
    if action in _VALUE_ACTIONS and (not isinstance(value, str) or len(value) > 16384):
        raise pc.PageError('bad_request', 'fill, select and type require a string value up to 16384 characters', 400)
    key = data.get('key')
    if action == 'key' and (not isinstance(key, str) or not key.strip() or len(key) > 64):
        raise pc.PageError('bad_request', 'key requires a key name or modifier combination', 400)
    args = {'ref': ref, 'selector': selector, 'action': action, 'unattended': access.unattended,
            'value': value if action in _VALUE_ACTIONS else None}
    page = access.observed_frame(conn, data, check_children=action in ('type', 'key', 'fill'))
    conn = pc.document_connection(conn, page)
    script = _ACT_JS.replace('__HELPERS__', HELPERS).replace('__ARGS__', json.dumps(args))
    try:
        result = pc.evaluate(conn, page, script, recheck_document=True,
                             user_gesture=action == 'click')
    except DispatchedTargetChanged as exc:
        # The preceding isolated-world and frame reads can also lose the tab.
        if action == 'click' and exc.method == 'Runtime.evaluate':
            return page, _click_tab_changed()
        raise
    if result.get('error') in _ACTION_ERRORS:
        detail, status = _ACTION_ERRORS[result['error']]
        raise pc.PageError(result['error'], detail, status)
    if action == 'hover':
        pc.assert_same_document(page, access.frame(conn))
        point = result.pop('point')
        pc.check_input_target(conn, access, page, point)
        conn.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', **point})
    elif action == 'key' or (action == 'type' and result.get('input_method') == 'native_fallback'):
        pc.assert_same_document(page, access.observed_frame(conn, data))
        pc.check_input_target(conn, access, page, None)
        _send_input(conn, {'type': 'text', 'text': value} if action == 'type'
                    else {'type': 'key', 'key': key})
    return page, result


def _click_tab_changed():
    return {'tab_changed': True, 'guidance': 'Click input was sent. Observe the current tab before acting again.'}


def _coordinate_click(conn, point):
    pressed = False
    for method, params in br._input_commands({'type': 'mouse', **point}):
        click_input = params['type'] != 'mouseMoved'
        try:
            conn.call(method, params)
        except (TargetChanged, DocumentChanged) as exc:
            if pressed or (click_input and isinstance(exc, DispatchedTargetChanged)):
                return _click_tab_changed()
            raise
        pressed = click_input
    return {}


def _send_input(conn, payload):
    for method, params in br._input_commands(payload):
        conn.call(method, params)


def _body(conn, pane, access, action, page, final, result, screenshot):
    body = {'action': action, 'url_before': page['url'], 'url_after': final['url'] if final else None,
            'warning': br._UNTRUSTED_CONTENT_WARNING, **result}
    if screenshot:
        try:
            body['screenshot'] = capture_to_file(conn, pane, access)
        except Exception as exc:
            error = pc.cdp_error(exc, 'screenshot')
            br._log(f'[browser] post-action screenshot failed session={access.sid}: {error.kind}', flush=True)
            body['screenshot_error'] = pc.error_body(error, 'screenshot')
    return body
