"""Carry a page's "Copy" to the clipboard of the person who clicked (MC-1280).

A site's own "Copy link" button writes to the clipboard of the Chromium behind
the pane, which is no use to someone looking at it from a phone. Here the write
is caught inside the page and handed to the one viewer whose click caused it.

Who gets what is decided on this side only. The page chooses the text (it could
always choose what its own button copies); it cannot choose whether anyone
receives it:

  - a grant is minted only by a left press+release sent to `/api/browser/input`
    by a dashboard viewer, and its token goes back in that one HTTP response;
  - only a write timestamped inside that grant's window is handed over, and the
    timestamp is taken in an isolated world the page cannot reach;
  - any later press or keystroke ends the window, so one write belongs to one
    click; an agent's `/api/browser/act` ends it and blocks new grants.

The page's writes never reach the native clipboard: headless Chromium shares the
host's (measured 2026-12-18), so passing them through would let a page, or an
agent's click, write the operator's clipboard with no click of theirs.

The text is never logged, stored or broadcast. It sits in the page's isolated
world for at most ten seconds until the viewer's request reads it.

No `Runtime.enable` / `addBinding`: sites can detect it. The page is polled
instead (`Page.createIsolatedWorld` + `Runtime.evaluate`).
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from typing import Any, Callable

from mc.browser_cdp_requests import PanePage, TargetChanged

WINDOW_SECONDS = 4.0      # a write this long after the release still counts
MAX_CHARS = 100_000
_WORLD = 'clayrune-pane-clipboard'
_KEYBOARD_KINDS = ('key', 'text', 'edit', 'ime')
_lock = threading.Lock()

# Runs in the page's own world. References are taken before any page script.
_HOOK_JS = r"""(() => {
  const KEY = __KEY__, CAP = __CAP__;
  const fire = window.dispatchEvent.bind(window), Ev = window.CustomEvent;
  const apply = Reflect.apply, P = Promise, Denied = DOMException;
  const send = text => { try { fire(new Ev(KEY, {detail: text})); } catch (e) {} };
  const refuse = () => P.reject(new Denied('Write permission denied.', 'NotAllowedError'));
  // A cross-origin frame without allow="clipboard-write" stays refused, as in a real tab.
  const allowed = () => {
    try {
      const policy = document.permissionsPolicy || document.featurePolicy;
      return !policy || policy.allowsFeature('clipboard-write');
    } catch (e) { return true; }
  };
  const wrap = (owner, name, handler) => {
    const d = owner && Object.getOwnPropertyDescriptor(owner, name);
    if (!d || typeof d.value !== 'function') return;
    // A Proxy of the native still prints as "[native code]".
    Object.defineProperty(owner, name, {...d, value: new Proxy(d.value, {apply: handler})});
  };
  const proto = window.Clipboard && window.Clipboard.prototype;
  wrap(proto, 'writeText', (native, self, args) => {
    if (!(self instanceof window.Clipboard) || !args.length || !allowed()) return apply(native, self, args);
    let text;
    try { text = `${args[0]}`; } catch (e) { return P.reject(e); }
    if (text.length > CAP) return refuse();
    send(text);
    return P.resolve();
  });
  wrap(proto, 'write', (native, self, args) => {
    if (!(self instanceof window.Clipboard) || !args.length || !allowed()) return apply(native, self, args);
    let item;
    try { item = Array.from(args[0]).find(i => i.types.includes('text/plain')); } catch (e) { return P.reject(e); }
    if (!item) return refuse();                       // plain text only
    return item.getType('text/plain').then(blob => blob.text()).then(text => {
      if (text.length > CAP) return refuse();
      send(text);
    });
  });
  // execCommand('copy') is replayed here so the native write never happens:
  // the page's own `copy` handlers run, then we take what they set, or the selection.
  const copy = doc => {
    const active = doc.activeElement, selection = doc.getSelection();
    const node = selection && selection.anchorNode;
    const target = (active && active !== doc.body && active)
      || (node && (node.nodeType === 1 ? node : node.parentElement))
      || doc.body || doc.documentElement;
    if (!target) return false;
    const data = new DataTransfer();
    const event = new ClipboardEvent('copy', {clipboardData: data, bubbles: true, cancelable: true, composed: true});
    target.dispatchEvent(event);
    let text = '';
    if (event.defaultPrevented) {
      text = data.getData('text/plain');
    } else if (active && /^(INPUT|TEXTAREA)$/.test(active.tagName) && active.selectionEnd > active.selectionStart) {
      if (active.type !== 'password') text = active.value.slice(active.selectionStart, active.selectionEnd);
    } else {
      text = String(selection || '');
    }
    if (!text || text.length > CAP) return false;
    send(text);
    return true;
  };
  wrap(Document.prototype, 'execCommand', (native, self, args) =>
    String(args[0]).toLowerCase() === 'copy' ? copy(self) : apply(native, self, args));
})()"""

# Runs in our isolated world: page scripts can neither read nor call it.
_VAULT_JS = r"""(() => {
  const KEY = __KEY__, CAP = __CAP__, TTL = 10000;
  let items = [];
  const prune = () => { items = items.filter(i => Date.now() - i.at < TTL); };
  addEventListener(KEY, event => {
    const text = event.detail;
    if (typeof text !== 'string' || !text || text.length > CAP) return;
    prune();
    items.push({at: Date.now(), text});
    if (items.length > 5) items.shift();
    setTimeout(prune, TTL + 50);
  }, true);
  globalThis.__mcClipTake = (since, until) => {
    prune();
    for (let i = items.length - 1; i >= 0; i--) {
      if (items[i].at >= since && items[i].at < until) return items.splice(i, 1)[0].text;
    }
    return null;
  };
})()"""


def _state(session: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        clip = session.get('clip')
        if clip is None:
            clip = session['clip'] = {'event': 'e' + secrets.token_hex(12), 'press': None,
                                      'grants': {}, 'frames': {}, 'agent_at': 0.0}
        return clip


def _script(template: str, key: str) -> str:
    return template.replace('__KEY__', json.dumps(key)).replace('__CAP__', str(MAX_CHARS))


# ── CDP reader hooks ─────────────────────────────────────────────────────────

def install(send: Callable, session: dict[str, Any], session_id: str | None = None) -> None:
    """Hook one page (or cross-site frame) target, now and for every later document."""
    key = _state(session)['event']
    for source, world in ((_VAULT_JS, _WORLD), (_HOOK_JS, None)):
        params = {'source': _script(source, key), 'runImmediately': True}
        if world:
            params['worldName'] = world
        send('Page.addScriptToEvaluateOnNewDocument', params, session_id=session_id)


def on_attached(send: Callable, session: dict[str, Any], parent_sid: str | None,
                params: dict[str, Any]) -> None:
    """A cross-site iframe is its own CDP target; hook it and remember its tab."""
    info = params.get('targetInfo') or {}
    sid = params.get('sessionId')
    if info.get('type') != 'iframe' or not sid:
        return
    clip = _state(session)
    owner = clip['frames'].get(parent_sid)
    if owner is None:
        owner = next((tid for tid, tab in (session.get('tabs') or {}).items()
                      if parent_sid and tab.get('session_id') == parent_sid),
                     session.get('root_target_id'))
    clip['frames'][sid] = owner
    install(send, session, sid)
    # Frames nested inside this one attach under its session, not the page's.
    send('Target.setAutoAttach', {'autoAttach': True, 'waitForDebuggerOnStart': False, 'flatten': True},
         session_id=sid)


# ── Grants ───────────────────────────────────────────────────────────────────

def _close_all(clip: dict[str, Any], now: float) -> None:
    for grant in list(clip['grants'].values()):
        grant['until'] = min(grant['until'], now)


def note_input(session: dict[str, Any], data: dict[str, Any], *, trusted: bool) -> dict[str, str]:
    """Called for every dashboard input before it is queued for Chromium.

    Returns `{'clip': token}` for the release of a left click or tap, to be sent
    back to that caller only, else `{}`. `trusted` is False when the caller
    could not be told apart from a local process; it then gets no token."""
    kind = data.get('type')
    now = time.time()
    if kind in _KEYBOARD_KINDS:
        clip = _state(session)
        _close_all(clip, now)
        return {}
    if kind != 'mouse':
        return {}
    action = data.get('action') or 'click'
    left = data.get('button', 'left') == 'left'
    clip = _state(session)
    if action in ('mousePressed', 'click'):
        _close_all(clip, now)
        clip['press'] = now if left else None
    if action not in ('mouseReleased', 'click') or not left:
        return {}
    press, clip['press'] = clip['press'], None
    if not trusted or press is None or now - clip['agent_at'] < WINDOW_SECONDS:
        return {}
    for token, grant in list(clip['grants'].items()):
        if now - grant['since'] > 60:
            clip['grants'].pop(token, None)
    token = secrets.token_urlsafe(18)
    clip['grants'][token] = {'since': press, 'until': now + WINDOW_SECONDS,
                             'target': session.get('active_target_id')}
    return {'clip': token}


def agent_acted(session: dict[str, Any]) -> None:
    """An agent is about to drive this pane: nothing it causes reaches a viewer."""
    clip = _state(session)
    clip['agent_at'] = now = time.time()
    clip['press'] = None
    _close_all(clip, now)


# ── Collect ──────────────────────────────────────────────────────────────────

def _take_from_page(page: PanePage, since_ms: int, until_ms: int) -> str | None:
    stack = [page.call('Page.getFrameTree')['frameTree']]
    while stack:
        node = stack.pop()
        stack.extend(node.get('childFrames') or ())
        try:
            world = page.call('Page.createIsolatedWorld',
                              {'frameId': node['frame']['id'], 'worldName': _WORLD})
            result = page.call('Runtime.evaluate', {
                'contextId': world['executionContextId'], 'returnByValue': True,
                'expression': f'typeof __mcClipTake === "function" ? __mcClipTake({since_ms}, {until_ms}) : null',
            })
        except TargetChanged:
            raise
        except RuntimeError:
            continue                          # the frame navigated or went away
        value = (result.get('result') or {}).get('value')
        if isinstance(value, str) and value and len(value) <= MAX_CHARS:
            return value
    return None


def collect(session: dict[str, Any], token: str) -> dict[str, Any]:
    """One look for what the granted click copied.

    `{'text': str, 'done': True}` once, `{'done': False}` while the window is
    open, `{'done': True}` when there is nothing to come."""
    clip = _state(session)
    grant = clip['grants'].get(token)
    if grant is None:
        return {'done': True}
    closed = time.time() > grant['until'] + 0.2
    since_ms, until_ms = int(grant['since'] * 1000), int(grant['until'] * 1000) + 1
    frames = [None] + [sid for sid, owner in list(clip['frames'].items()) if owner == grant['target']]
    text = None
    for frame_sid in frames:
        page = PanePage(session, grant['target'], require_active=False, frame_session=frame_sid)
        try:
            text = _take_from_page(page, since_ms, until_ms)
        except TargetChanged:
            closed = True
            break
        except (RuntimeError, TimeoutError, KeyError):
            clip['frames'].pop(frame_sid, None)   # a detached frame
            continue
        if text:
            break
    if text or closed:
        clip['grants'].pop(token, None)
    if text:
        return {'text': text, 'done': True}
    return {'done': closed}
