"""Return rendered interactive controls and their pane-input coordinates."""
from __future__ import annotations

import json

from flask import Blueprint

from mc import browser_page_controls as pc
from mc.blueprints import browser_routes as br
from mc.browser_control_dom import HELPERS

bp = Blueprint('browser_elements_routes', __name__)

_ELEMENTS_JS = r"""(selector => {
    __HELPERS__
    __HIDDEN__
    const queried = selector === null ? {element:document.documentElement} : query(selector);
    const root = queried.element;
    if (!root) return {error:queried.error || 'selector_not_found'};

    function visibleText(element) {
        if (!element || !rendered(element)) return '';
        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
        let text = '';
        for (let node = walker.nextNode(), seen = 0; node && seen < 400 && text.length < 160;
             node = walker.nextNode(), seen++) {
            if (rendered(node.parentElement) && !hiddenReason(node.parentElement)) {
                text += node.data.trim().slice(0, 160) + ' ';
            }
        }
        return limit(text.replace(/\s+/g, ' '));
    }

    function label(el) {
        const ids = limit(el.getAttribute('aria-labelledby'), 600).split(/\s+/).slice(0, 8);
        const labelled = ids.map(id => visibleText(document.getElementById(id))).filter(Boolean).join(' ');
        const labels = Array.from(el.labels || []).slice(0, 8).map(visibleText).filter(Boolean).join(' ');
        const buttonValue = el.matches('input[type=button],input[type=submit],input[type=reset]') ? el.value : '';
        return limit(labelled || limit(el.getAttribute('aria-label')) || labels || visibleText(el) ||
                     buttonValue || el.getAttribute('alt') || el.querySelector('img[alt]')?.alt ||
                     el.getAttribute('title') || el.getAttribute('placeholder'));
    }

    function role(el) {
        if (el.getAttribute('role')) return limit(el.getAttribute('role'));
        if (el.matches('a[href]')) return 'link';
        if (el.matches('button,summary,input[type=button],input[type=submit],input[type=reset],input[type=image]')) {
            return 'button';
        }
        if (el.matches('select')) return el.multiple || el.size > 1 ? 'listbox' : 'combobox';
        if (el.matches('input[type=checkbox],input[type=radio]')) return el.type;
        if (el.matches('input[type=range]')) return 'slider';
        if (el.matches('input[type=number]')) return 'spinbutton';
        return 'textbox';
    }

    const elements = [];
    const descendants = root.querySelectorAll(interactive);
    const includeRoot = root.matches(interactive);
    const count = descendants.length + Number(includeRoot);
    let scanned = 0;
    while (scanned < Math.min(count, 10000) && elements.length < 200) {
        const el = includeRoot ? (scanned === 0 ? root : descendants[scanned - 1]) : descendants[scanned];
        scanned++;
        if (!rendered(el)) continue;
        const box = bounds(el);
        if (!onScreen(box)) continue;
        const item = {ref:refFor(el), tag:el.localName, role:role(el),
                      label:label(el), value:valueOf(el), disabled:disabled(el), box};
        if (el instanceof HTMLSelectElement) {
            item.options = Array.from(el.options).slice(0, 200).map(option => ({
                value:limit(option.value, 320), label:limit(option.label),
                disabled:option.matches(':disabled'), selected:option.selected
            }));
            item.options_truncated = el.options.length > item.options.length;
        }
        elements.push(item);
    }
    return {elements, truncated:scanned < count, visual_scale:viewport.scale};
})(__SELECTOR__)"""


@bp.post('/api/browser/elements')
@pc.page_endpoint('elements')
def browser_elements(conn, pane, access, data):
    page = access.frame(conn)
    script = (_ELEMENTS_JS.replace('__HELPERS__', HELPERS)
              .replace('__HIDDEN__', br._HIDDEN_REASON_JS)
              .replace('__SELECTOR__', json.dumps(data.get('selector'))))
    result = pc.evaluate(conn, page, script)
    pc.assert_same_document(page, access.frame(conn))
    scale = pc.input_scale(pane, result.pop('visual_scale'))
    for item in result['elements']:
        item['box'] = {key: value * scale for key, value in item['box'].items()}
    return {'origin_url': page['url'], 'warning': br._UNTRUSTED_CONTENT_WARNING,
            **access.observation(page), **result}
