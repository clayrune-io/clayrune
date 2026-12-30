// ── Phone chat header: one line by default (Ron, 2026-12-07) ────────────────
// At <=960px an open chat spent about a third of the screen on its header: the
// title row, the status/model/agent row, Stop/Find/Browser and the "X is
// working in Y" banner. Collapsed (the default) all of that is hidden by
// mobile-chat-header.css and one line stands in for it. Tapping the line shows
// the full layout again; the chevron, or a tap on empty header space,
// collapses it. The choice is per device (localStorage).
//
// The line holds no state of its own. It is read from the hidden header, which
// the app keeps patching in place, and its buttons click the real ones. So
// Stop, Back and Close behave exactly as in the full layout.

import { paintProjectAccent } from './project-chat-identity.js';
import { projectBrowserButtonHTML } from './project-browser-button.js';

const PHONE = window.matchMedia('(max-width: 960px)');
const KEY = 'mc_chat_header';

// status class on the header's dot -> what the 1-character ticker says
const GLYPH = {
  running: '▶', recovering: '↻', 'needs-attention': '!', error: '!',
  stopped: '■', completed: '✓', idle: '✓',
};
const LIVE = new Set(['running', 'recovering', 'needs-attention']);

let expanded = false;
try { expanded = localStorage.getItem(KEY) === 'expanded'; } catch (_) {}

/** The open chat of a project window, only where the header may collapse. */
function chatOutput(win) {
  if (!PHONE.matches || document.documentElement.classList.contains('mc-popout')) return null;
  if ((win.dataset.modalId || '__').startsWith('__')) return null;
  return win.querySelector('.modal-scroll-body.agent-active .agent-panel:not(.agent-3pane) .agent-chat > .agent-output');
}

const sessionOf = out => out.id.slice('agent-output-'.length);

function shortModel(row) {
  const el = row.querySelector('.model-switch .cms-val') || row.querySelector('.provider-badge[class*="prov-"]');
  // "Codex · Default" must not shrink to a bare "Default": the vendor is the news.
  const text = (el?.firstChild?.textContent || '').replace(/ · Default$/, '').split('·').pop().trim();
  return text.match(/opus|sonnet|haiku|fable/i)?.[0].toLowerCase() || text;
}

function read(win, out) {
  const sid = sessionOf(out);
  const row = out.closest('.agent-panel').querySelector('.agent-chat-statusrow');
  const cached = agentStatusCache[sid] || {};
  const dot = row?.querySelector(':scope > .agent-status-dot');
  const status = dot?.className.replace('agent-status-dot', '').trim() || 'idle';
  const asking = !!(cached.waitingForPlanApproval || cached.waitingForQuestion);
  // A turn that ended while a background job holds the callback still runs.
  const bgWait = !!row?.querySelector('.agent-activity[data-bg-wait]');
  const live = LIVE.has(status) || cached.status === 'running' || bgWait;
  const children = [...(out.parentElement.querySelectorAll(':scope > .children-running-notice .children-running-row'))];
  const who = cached.character;
  const header = win.querySelector('.modal-header');
  return {
    sid,
    title: header?.querySelector('.name-edit')?.value || '',
    accent: header?.style.getPropertyValue('--project-accent') || '',
    icon: header?.querySelector('.project-chat-icon')?.outerHTML || '',
    tone: asking ? 'needs-attention' : bgWait ? 'running' : status,
    glyph: asking ? '?' : bgWait ? '…' : GLYPH[status] || '•',
    label: row?.querySelector('.agent-status-label')?.textContent || status,
    agent: who ? (who.agent_name || who.display_name || who.name || '') : '',
    face: who?.avatar || '',
    model: row ? shortModel(row) : '',
    bg: children.length,
    bgAsking: children.some(c => c.dataset.state === 'asking'),
    unlocked: !!row?.querySelector('.attend-pill.attended'),
    stop: live && !!document.getElementById(`stop-btn-${sid}`)?.querySelector('.btn-stop'),
  };
}

function button(cls, label, text) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  b.setAttribute('aria-label', label);
  b.title = label;
  b.textContent = text;
  return b;
}

function build(win) {
  const bar = document.createElement('div');
  bar.className = 'mch-bar';
  bar.dataset.projectIdentity = win.querySelector('.modal-header')?.dataset.projectIdentity || '';
  const open = button('mch-expand', 'Show the full header', '');
  open.setAttribute('aria-expanded', 'false');
  open.innerHTML =
    '<span class="mch-icon"></span><span class="mch-title"></span><span class="mch-chevron" aria-hidden="true">▾</span>' +
    '<span class="mch-status"><span class="mch-dot" aria-hidden="true"></span><span class="mch-glyph"></span></span>' +
    '<span class="mch-avatar"></span><span class="mch-model"></span>' +
    '<span class="mch-bg"></span><span class="mch-unlocked">\u{1F513}</span>';
  const stop = button('mch-stop', 'Stop the agent', '■');
  const back = button('mch-back', 'Back', '←');
  const close = button('mch-close', 'Close', '✕');
  bar.append(open, stop);
  bar.insertAdjacentHTML('beforeend', projectBrowserButtonHTML(win.dataset.modalId));
  bar.append(back, close);
  open.addEventListener('click', () => setExpanded(true));
  stop.addEventListener('click', () => {
    const out = chatOutput(win);
    if (out) document.getElementById(`stop-btn-${sessionOf(out)}`)?.querySelector('.btn-stop')?.click();
  });
  back.addEventListener('click', () => win.querySelector('.modal-header .modal-minimize')?.click());
  close.addEventListener('click', () => win.querySelector('.modal-header .modal-close')?.click());
  return bar;
}

function paint(bar, s) {
  // Only on change: every write here is itself a mutation the observer sees.
  const signature = JSON.stringify(s);
  if (bar._signature === signature) return;
  bar._signature = signature;
  const part = name => bar.querySelector(`.mch-${name}`);
  paintProjectAccent(bar, s.accent);
  part('icon').innerHTML = s.icon;
  part('title').textContent = s.title;
  part('title').title = s.title;
  part('status').dataset.tone = s.tone;
  part('status').setAttribute('aria-label', s.label);
  part('glyph').textContent = s.glyph;
  const face = part('avatar');
  face.hidden = !s.agent;
  face.title = s.agent;
  if (s.face && window.avatarHTML) face.innerHTML = window.avatarHTML(s.face, 24);
  else face.textContent = s.agent.slice(0, 1).toUpperCase();
  part('model').textContent = s.model;
  part('model').hidden = !s.model;
  const bg = part('bg');
  bg.hidden = !s.bg;
  bg.textContent = `${s.bgAsking ? '?' : '⚙'}${s.bg}`;
  bg.dataset.asking = String(s.bgAsking);
  bg.setAttribute('aria-label', `${s.bg} agent${s.bg === 1 ? '' : 's'} working for this chat${s.bgAsking ? ', one has a question' : ''}`);
  part('unlocked').hidden = !s.unlocked;
  part('stop').hidden = !s.stop;
}

function syncWindow(win) {
  const content = win.querySelector(':scope > .modal-content');
  if (!content) return;
  const out = chatOutput(win);
  const collapsed = !!out && !expanded;
  let bar = content.querySelector(':scope > .mch-bar');
  const changed = win.classList.contains('mch-collapsed') !== collapsed || (collapsed && !bar);
  win.classList.toggle('mch-collapsed', collapsed);

  if (collapsed) {
    if (!bar) { bar = build(win); content.prepend(bar); }
    paint(bar, read(win, out));
  } else bar?.remove();

  const controls = content.querySelector(':scope > .modal-header .modal-window-controls');
  const chevron = controls?.querySelector('.mch-collapse');
  if (out && expanded && controls && !chevron) {
    const b = button('mch-collapse', 'Collapse the header to one line', '▴');
    b.setAttribute('aria-expanded', 'true');
    b.addEventListener('click', e => { e.stopPropagation(); setExpanded(false); });
    controls.prepend(b);
  } else if (!(out && expanded)) chevron?.remove();

  // The thread's height is computed, not flexed: the header just changed size.
  if (changed && out && typeof window.sizeAgentChat === 'function') window.sizeAgentChat(win, sessionOf(out));
}

function syncAll() {
  for (const win of document.querySelectorAll('#modal-layer > .modal-window')) {
    try { syncWindow(win); } catch (e) { console.error('[mobile-chat-header] sync failed', e); }
  }
}

function setExpanded(value) {
  expanded = value;
  try { localStorage.setItem(KEY, value ? 'expanded' : 'collapsed'); } catch (e) {
    console.warn('[mobile-chat-header] could not save the choice', e);
  }
  const before = new Map([...document.querySelectorAll('#modal-layer > .modal-window')]
    .map(win => [win, chatOutput(win)]));
  syncAll();
  // Expanding resizes too; syncWindow only sees the collapsed side change.
  for (const [win, out] of before) {
    if (out && typeof window.sizeAgentChat === 'function') window.sizeAgentChat(win, sessionOf(out));
  }
}

// Expanded: a tap on empty header space collapses. Controls keep their own
// meaning, and a tap that only dismisses an open menu does nothing else.
// Read on pointerdown: the menu's own closer has run by the time click bubbles.
let dismissing = false;
document.addEventListener('pointerdown', () => {
  dismissing = !!document.querySelector('.modal-menu-dropdown.open, .chat-model-menu');
}, true);
document.addEventListener('click', event => {
  if (!expanded || dismissing || !(event.target instanceof Element)) return;
  const area = event.target.closest('.modal-header, .agent-chat-statusrow');
  const win = area?.closest('.modal-window');
  if (!win || !chatOutput(win)) return;
  if (event.target.closest('button, input, textarea, select, a, label, .modal-menu-dropdown, .attend-pill')) return;
  if (String(window.getSelection())) return;
  setExpanded(false);
});

const layer = document.getElementById('modal-layer');
if (layer) {
  new MutationObserver(syncAll).observe(layer,
    { subtree: true, childList: true, attributes: true, attributeFilter: ['class'] });
}
PHONE.addEventListener('change', syncAll);
// The choice, for a caller that has to put it back (a Learn lesson has the user
// unfold the header in practice).
window.mobileChatHeader = { get expanded() { return expanded; }, set: setExpanded };
// refreshModalById calls this before it measures the thread (index.html).
window.syncMobileChatHeader = syncWindow;
syncAll();
