// ── Quick-reply chips above the chat composers (backlog bd2c43d4) ───────────
//
// One thin row above every chat composer (new chat, open chat, split pane, timeline).
// Tap sends the chip's text; long-press or right-click puts it in the box.
//
// WIRING NOTE: refreshModal() rebuilds the composers wholesale, so nothing is
// bound per node. A MutationObserver puts the row back after a rebuild, and
// every gesture is delegated from `document` (same as slash-autocomplete.js).
//
// NAMING: module-scoped bindings are `_qr`-prefixed; see the same note in
// slash-autocomplete.js (tools/smoke/inline-handler-scope-check.mjs).

import * as _qrData from './quick-replies-data.js';
import { openQuickRepliesDialog as _qrOpenEditor, openSaveChooser as _qrSaveChooser } from './quick-replies-edit.js';
import { clearTierFallback as _qrClearTierFallback } from './tier-fallback-card.js';
import { timelineComposerFor } from './agent-timeline-composer.js';

const _qrMAX_IN_ROW = 6;
const _qrHOLD_MS = 500;
const _qrMOVE_PX = 10;
const _qrREPEAT_MS = 800;

const _qrScroll = new Map();   // composer id -> row scrollLeft, kept across rebuilds
let _qrHold = null;            // {timer, x, y}
let _qrHeldAt = 0;             // when a hold or right-click last inserted
let _qrLastSend = { key: '', at: 0 };
let _qrMenu = null;

function _qrButton(cls, text, targetId) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  b.textContent = text;
  b.dataset.target = targetId;
  return b;
}

function _qrChip(text, targetId) {
  const b = _qrButton('qr-chip', text, targetId);
  b.dir = 'auto';
  b.title = `${text}\nTap to send. Hold or right-click to edit first.`;
  return b;
}

// ── The row ────────────────────────────────────────────────────────────────

function _qrBuild(targetId, list, signature) {
  const bar = document.createElement('div');
  bar.className = 'qr-row';
  bar.setAttribute('role', 'toolbar');
  bar.setAttribute('aria-label', 'Quick replies');
  bar.dataset.sig = signature;
  bar.dataset.target = targetId;
  const strip = document.createElement('div');
  strip.className = 'qr-strip';
  for (const text of list.slice(0, _qrMAX_IN_ROW)) strip.appendChild(_qrChip(text, targetId));
  // "+" sits outside the scrolling strip so a narrow row never hides it.
  const more = _qrButton('qr-more', '+', targetId);
  more.title = 'More quick replies';
  more.setAttribute('aria-label', 'More quick replies');
  more.setAttribute('aria-haspopup', 'true');
  strip.addEventListener('scroll', () => _qrScroll.set(targetId, strip.scrollLeft), { passive: true });
  bar.append(strip, more);
  return bar;
}

// Change the composer's height without losing the reader's place at the bottom
// of the thread. Three-pane lets CSS flex size the thread; the phone layout has
// explicit heights, so sizeAgentChat has to run again.
function _qrResizeAround(composer, change) {
  const out = composer.closest('.agent-chat')?.querySelector('.agent-output');
  const flexed = out && out.closest('.agent-3pane');
  const atBottom = flexed && out.scrollHeight - out.scrollTop - out.clientHeight <= 8;
  change();
  if (!out) return;
  if (atBottom) out.scrollTop = out.scrollHeight;
  const win = out.closest('.modal-window');
  if (!flexed && win && typeof window.sizeAgentChat === 'function') {
    window.sizeAgentChat(win, out.id.slice('agent-output-'.length));
  }
}

function _qrPaintRow(composer, textarea) {
  const pid = textarea.dataset.project;
  if (!pid) return;
  const data = _qrData.peek(pid);
  if (!data) { _qrData.load(pid); return; }
  const list = _qrData.visible(data);
  const old = composer.previousElementSibling?.classList.contains('qr-row') ? composer.previousElementSibling : null;
  const signature = JSON.stringify([textarea.id, list]);
  if (old && list.length && old.dataset.sig === signature) return;
  if (!old && !list.length) return;
  _qrResizeAround(composer, () => {
    old?.remove();
    if (!list.length) return;
    const bar = _qrBuild(textarea.id, list, signature);
    composer.parentNode.insertBefore(bar, composer);
    bar.firstChild.scrollLeft = _qrScroll.get(textarea.id) || 0;
  });
}

// ── "Save as quick reply" on a message the person sent ─────────────────────

const _qrOWN_BUBBLE = '.agent-chat .agent-line-prompt:not(.agent-line-cmd):not(.agent-line-triggered):not(.agent-line-queued):not(.agent-echo-failed)';

// The button has no text of its own (CSS draws it), so nothing that reads the
// bubble's textContent sees it.
function _qrDecorateBubbles() {
  for (const line of document.querySelectorAll(_qrOWN_BUBBLE)) {
    if (line.querySelector(':scope > .msg-qr-btn')) continue;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'msg-qr-btn';
    b.title = 'Save as quick reply';
    b.setAttribute('aria-label', 'Save as quick reply');
    // Before the time tag, which is a block of its own.
    line.insertBefore(b, line.querySelector(':scope > .agent-time-tag'));
  }
}

function _qrBubbleText(line) {
  const copy = line.cloneNode(true);
  copy.querySelectorAll('button, time, .agent-time-tag, .agent-img-wrap').forEach((n) => n.remove());
  const blocks = [...copy.children].filter((n) => n.tagName === 'DIV');
  let text = blocks.length ? blocks.map((n) => n.textContent).join(' ') : copy.textContent;
  text = text.replace(/\s+/g, ' ').trim().replace(/^>\s?/, '');
  // The first message of a new chat is echoed as "> Name: task".
  const cfg = typeof _globalConfig !== 'undefined' ? _globalConfig : {};
  for (const label of [cfg.user_name, cfg.user_display_name, 'User']) {
    if (label && text.startsWith(`${label}: `)) { text = text.slice(label.length + 2); break; }
  }
  return text.replace(/^\[resuming prior session\]\s*/, '')
    .replace(/\[(?:Screenshot|Attachment): [^\]]*\]/g, '').trim();
}

// ── Send and insert ────────────────────────────────────────────────────────

// A chip sends its own text only. Whatever is typed or attached in the box
// stays there for the person's next message.
async function _qrSend(textarea, text) {
  const key = `${textarea.id}\u0000${text}`;
  if (_qrLastSend.key === key && Date.now() - _qrLastSend.at < _qrREPEAT_MS) return;
  _qrLastSend = { key, at: Date.now() };
  const timeline = timelineComposerFor(textarea);
  if (timeline) return timeline.send(text);
  const pid = textarea.dataset.project;
  if (textarea.id.startsWith('agent-followup-')) {
    const sid = textarea.id.slice('agent-followup-'.length);
    _qrClearTierFallback(sid);
    // The Send button's own function. Its 4th argument is "send exactly this,
    // leave the composer and its attachments alone".
    await window.sendFollowup(pid, sid, undefined,
      { message: text, answeringQuestion: null, body: { message: text } });
    return;
  }
  // The new-chat composer: dispatchAgent reads the box and the staged files, so
  // set both aside around the call.
  const draft = textarea.value;
  const files = agentPendingImages[pid];
  delete agentPendingImages[pid];
  textarea.value = text;
  const sent = window.dispatchAgent(pid);   // reads and clears before its first await
  if (draft) {
    textareaValues[textarea.id] = draft;
    const node = document.getElementById(textarea.id);
    if (node) node.value = draft;
  }
  try {
    await sent;
  } finally {
    if (files) agentPendingImages[pid] = [...files, ...(agentPendingImages[pid] || [])];
  }
}

function _qrInsert(textarea, text) {
  const draft = textarea.value.replace(/\s+$/, '');
  textarea.value = draft ? `${draft} ${text}` : text;
  textarea.focus();
  textarea.setSelectionRange(textarea.value.length, textarea.value.length);
  // The composers auto-size and cache their draft on `input`.
  textarea.dispatchEvent(new Event('input', { bubbles: true }));
}

// ── The "+" menu ───────────────────────────────────────────────────────────

function _qrCloseMenu() {
  if (_qrMenu) { _qrMenu.remove(); _qrMenu = null; }
}

function _qrOpenMenu(anchor) {
  const targetId = anchor.dataset.target;
  const textarea = document.getElementById(targetId);
  if (!textarea) return;
  const pid = textarea.dataset.project;
  const menu = document.createElement('div');
  menu.className = 'qr-menu';
  menu.dataset.target = targetId;
  // Overflow is what the row does not show in full: past the cap, or clipped.
  // A mouse cannot drag the row sideways, so clipped chips must be here too.
  const strip = anchor.parentElement.querySelector('.qr-strip');
  const view = strip.getBoundingClientRect();
  const clipped = [...strip.children].filter((c) => {
    const r = c.getBoundingClientRect();
    return r.left < view.left - 1 || r.right > view.right + 1;
  }).map((c) => c.textContent);
  for (const text of [...clipped, ..._qrData.visible(_qrData.peek(pid)).slice(_qrMAX_IN_ROW)]) {
    menu.appendChild(_qrChip(text, targetId));
  }
  const edit = _qrButton('qr-edit', 'Edit quick replies…', targetId);
  edit.addEventListener('click', () => { _qrCloseMenu(); _qrOpenEditor(pid); });
  menu.appendChild(edit);
  document.body.appendChild(menu);
  const r = anchor.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - menu.offsetWidth - 8))}px`;
  menu.style.top = `${Math.max(8, r.top - menu.offsetHeight - 6)}px`;
  _qrMenu = menu;
}

// ── Delegated gestures ─────────────────────────────────────────────────────

const _qrClosest = (e, selector) => (e.target instanceof Element ? e.target.closest(selector) : null);

function _qrCancelHold() {
  if (_qrHold) { clearTimeout(_qrHold.timer); _qrHold = null; }
}

function _qrHeld(chip) {
  const textarea = document.getElementById(chip.dataset.target);
  _qrHeldAt = Date.now();
  _qrCloseMenu();
  if (textarea) _qrInsert(textarea, chip.textContent);
}

document.addEventListener('pointerdown', (e) => {
  _qrCancelHold();
  const chip = _qrClosest(e, '.qr-chip');
  if (!chip || e.button !== 0) return;
  _qrHeldAt = 0;
  _qrHold = { x: e.clientX, y: e.clientY, timer: setTimeout(() => { _qrHold = null; _qrHeld(chip); }, _qrHOLD_MS) };
});
document.addEventListener('pointermove', (e) => {
  if (_qrHold && Math.hypot(e.clientX - _qrHold.x, e.clientY - _qrHold.y) > _qrMOVE_PX) _qrCancelHold();
});
document.addEventListener('pointerup', _qrCancelHold);
document.addEventListener('pointercancel', _qrCancelHold);   // the row started scrolling

// A press on the row must not take focus from the box: on a phone that closes
// the keyboard and moves the chip out from under the finger.
document.addEventListener('mousedown', (e) => {
  if (_qrClosest(e, '.qr-row, .qr-menu')) e.preventDefault();
});

document.addEventListener('contextmenu', (e) => {
  const chip = _qrClosest(e, '.qr-chip');
  if (!chip) return;
  e.preventDefault();
  _qrCancelHold();
  // Android fires this at the end of a long-press that already inserted.
  if (Date.now() - _qrHeldAt > 1000) _qrHeld(chip);
});

document.addEventListener('click', (e) => {
  const save = _qrClosest(e, '.msg-qr-btn');
  if (save) {
    const line = save.parentElement;
    const out = line.closest('.agent-output');
    const sid = out ? out.id.slice('agent-output-'.length) : '';
    const pid = line.closest('.agent-chat')?.querySelector('textarea.agent-task-input')?.dataset.project
      || agentStatusCache[sid]?.projectId;
    e.stopPropagation();
    _qrCloseMenu();
    if (pid) _qrSaveChooser(pid, _qrBubbleText(line), save);
    return;
  }
  const more = _qrClosest(e, '.qr-more');
  if (more) {
    const wasOpen = _qrMenu && _qrMenu.dataset.target === more.dataset.target;
    _qrCloseMenu();
    if (!wasOpen) _qrOpenMenu(more);
    return;
  }
  const chip = _qrClosest(e, '.qr-chip');
  if (!chip) {
    if (!_qrClosest(e, '.qr-menu')) _qrCloseMenu();
    return;
  }
  // The click that ends a hold is not a tap.
  if (_qrHeldAt && Date.now() - _qrHeldAt < 1000) { _qrHeldAt = 0; return; }
  const textarea = document.getElementById(chip.dataset.target);
  const text = chip.textContent;
  _qrCloseMenu();
  if (textarea) _qrSend(textarea, text).catch((err) => console.error('[quick-replies] send failed', err));
});

document.addEventListener('keydown', (e) => { if (e.key === 'Escape') _qrCloseMenu(); });
window.addEventListener('resize', _qrCloseMenu);

// ── Keep the rows on screen ────────────────────────────────────────────────

function _qrSync() {
  for (const textarea of document.querySelectorAll('textarea.agent-task-input[id^="agent-followup-"], textarea.agent-task-input[id^="agent-task-"], mc-agent-timeline textarea')) {
    const composer = textarea.closest('.agent-chat-input-row, .agent-input-row, .timeline-input');
    if (composer) _qrPaintRow(composer, textarea);
  }
  _qrDecorateBubbles();
  if (_qrMenu && !document.getElementById(_qrMenu.dataset.target)) _qrCloseMenu();
}

function _qrSafeSync() {
  try { _qrSync(); } catch (e) { console.error('[quick-replies] repaint failed', e); }
}

// Observer callbacks run before the next paint, so a rebuilt composer never
// shows without its row. A pass that changes nothing mutates nothing.
new MutationObserver(_qrSafeSync).observe(document.body, { childList: true, subtree: true });
_qrData.onChange(_qrSafeSync);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') _qrData.reloadAll();
});
_qrSafeSync();

window.mcQuickReplies = { reload: _qrData.reloadAll };
