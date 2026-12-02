"""DOM helpers shared by the element map and actions in one isolated world."""

HELPERS = r"""
const interactive = 'a[href],button,input:not([type="hidden"]),textarea,select,summary,' +
    '[role="button"],[role="tab"],[role="menuitem"],[role="checkbox"],' +
    '[contenteditable]:not([contenteditable="false"])';
const limit = (value, length = 160) => String(value ?? '').trim().slice(0, length);
const viewport = window.visualViewport;

function rendered(el) {
    if (!el.isConnected || el.closest('[inert],[aria-hidden="true"]')) return false;
    if (!el.checkVisibility({checkOpacity:true, checkVisibilityCSS:true,
                             contentVisibilityAuto:true})) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
}

function bounds(el) {
    const rect = el.getBoundingClientRect();
    return {x:rect.x - viewport.offsetLeft, y:rect.y - viewport.offsetTop,
            w:rect.width, h:rect.height};
}

function onScreen(box) {
    return box.x < viewport.width && box.y < viewport.height &&
           box.x + box.w > 0 && box.y + box.h > 0;
}

function disabled(el) {
    return el.matches(':disabled') || Boolean(el.closest('[aria-disabled="true"]'));
}

function valueOf(el) {
    if (el instanceof HTMLInputElement && ['password', 'file'].includes(el.type)) return null;
    if (el instanceof HTMLInputElement && ['checkbox', 'radio'].includes(el.type)) return el.checked;
    if (el.getAttribute('role') === 'checkbox') return el.getAttribute('aria-checked');
    if (el instanceof HTMLSelectElement && el.multiple) {
        return Array.from(el.selectedOptions).slice(0, 100).map(option => limit(option.value, 320));
    }
    if ('value' in el) return String(el.value).slice(0, 320);
    if (el.isContentEditable) return limit(el.innerText, 320);
    return null;
}

function query(selector) {
    try { return {element:document.querySelector(selector)}; }
    catch { return {error:'invalid_selector'}; }
}

const refs = globalThis.__clayruneElementRefs ??= {
    prefix:Array.from(crypto.getRandomValues(new Uint32Array(2)), n => n.toString(16)).join('-'),
    next:0, ids:new WeakMap(), elements:new Map()
};

function refFor(el) {
    let id = refs.ids.get(el);
    if (!id) {
        id = refs.prefix + '-' + ++refs.next;
        refs.ids.set(el, id);
    }
    refs.elements.delete(id);
    refs.elements.set(id, el);
    if (refs.elements.size > 2048) refs.elements.delete(refs.elements.keys().next().value);
    return id;
}
"""
