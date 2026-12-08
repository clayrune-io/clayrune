// ── Running background work, docked above the composer (MC-1236) ─────────────
// One strip per open chat holds a row for everything still running for that
// session: background jobs (background-job-row.js) and test flows
// (test-run-flow-row.js). It cannot scroll away. When something ends it leaves
// the strip and its row in the thread shows again.
//
// The strip alone decides what is hidden in the thread: a thread row is hidden
// only while the strip is showing the same work, so work is never shown twice
// and never nowhere. On a phone several rows fold into one line with a count.
//
// Fetching: job rows come from background-jobs-data.js. Test flows come from
// window.TestRunData, subscribed only while this session has one to follow.

import * as jobs from './background-jobs-data.js';
import { paintJobMount } from './background-job-thread.js';
import './test-run-flow-row.js';
import { el, isExpanded, setExpanded } from './thin-row.js';

const TICK_MS = 1000;
const subs = new Map();       // "project\0session" -> unsubscribe
let queued = false;

function projectOf(sessionId, rows) {
  const cached = typeof agentStatusCache !== 'undefined' ? agentStatusCache[sessionId] : null;
  return cached?.projectId || rows[0]?.project_id || '';
}

/** What is running for one chat, and the test-data subscription it needs. */
function running(out, sessionId, wanted) {
  const own = jobs.runningFor(sessionId);
  const covered = jobs.coveredFor(sessionId);
  const projectId = projectOf(sessionId, [...own, ...covered]);
  const tests = window.TestRunData;
  const flows = (tests && projectId && tests.flows(projectId, sessionId)) || [];
  const active = flows.filter((f) => f.active);
  if (tests && projectId && (active.length || covered.length
      || out.querySelector('test-run-flow[aria-busy="true"]'))) {
    wanted.set(`${projectId}\u0000${sessionId}`, [projectId, sessionId]);
  }
  // A covered job whose flow this page cannot draw yet still gets its own row.
  const stand = covered.filter((j) => !flows.some((f) => f.job_id === j.job_id));
  return [
    ...[...own, ...stand].map((job) => ({ key: `job:${job.job_id}`, job })),
    ...active.map((flow) => ({ key: `flow:${flow.flow_id}`, flow, projectId })),
  ];
}

function build(sessionId) {
  const strip = el('div', 'bg-strip');
  strip.setAttribute('role', 'region');
  strip.setAttribute('aria-label', 'Running in the background');
  const summary = el('button', 'bg-strip-summary');
  summary.type = 'button';
  const text = el('span', 'bg-strip-count');
  const chevron = el('span', 'trf-chevron');
  chevron.setAttribute('aria-hidden', 'true');
  summary.append(el('span', 'bg-strip-dot'), text, chevron);
  const list = el('div', 'bg-strip-rows');
  strip.append(summary, list);
  const key = `strip|${sessionId}`;
  const apply = () => {
    const open = isExpanded(key);
    strip.dataset.open = open ? 'true' : 'false';
    summary.setAttribute('aria-expanded', open ? 'true' : 'false');
    chevron.textContent = open ? '▾' : '▸';
  };
  summary.addEventListener('click', () => { setExpanded(key, !isExpanded(key)); apply(); });
  apply();
  strip._dom = { text, list };
  // The thread above is sized around the strip (sizeAgentChat, index.html).
  // Watch the CONTENT: a squashed strip's own box does not change when a row
  // opens inside it.
  strip._naturalHeight = () => naturalHeight(strip);
  let height = 0;
  const observer = new ResizeObserver(() => {
    const now = strip.isConnected ? naturalHeight(strip) : 0;
    if (!now || now === height) return;
    keepPinned(sessionId, now - height);
    height = now;
    resize(sessionId);
  });
  for (const node of [strip, summary, list]) observer.observe(node);
  return strip;
}

/** The height the strip wants: its content, within the CSS min and cap. Its
 * offsetHeight is only what the chat column has left it. */
function naturalHeight(strip) {
  const css = getComputedStyle(strip);
  const content = strip.scrollHeight + strip.offsetHeight - strip.clientHeight;
  return Math.max(parseFloat(css.minHeight) || 0, Math.min(content, parseFloat(css.maxHeight) || content));
}

/** Three-pane: CSS has already shrunk the thread and sizeAgentChat bails, so a
 * thread that was read at the bottom is put back there. */
function keepPinned(sessionId, grown) {
  const out = document.getElementById(`agent-output-${sessionId}`);
  if (!out || grown <= 0 || !out.closest('.agent-3pane')) return;
  if (out.scrollHeight - out.scrollTop - out.clientHeight <= grown + 8) out.scrollTop = out.scrollHeight;
}

function resize(sessionId) {
  const out = document.getElementById(`agent-output-${sessionId}`);
  const win = out?.closest('.modal-window');
  if (win && typeof window.sizeAgentChat === 'function') window.sizeAgentChat(win, sessionId);
}

function rowFor(item, sessionId) {
  const row = document.createElement(item.job ? 'background-job-row' : 'test-run-flow');
  row.classList.add('bg-strip-row');
  row.dataset.work = item.key;
  // Same scope as the thread's card, so expanding follows the flow.
  if (item.flow) row.dataset.scope = sessionId;
  return row;
}

function paintStrip(chat, sessionId, items) {
  let strip = chat.querySelector(':scope > .bg-strip');
  if (!items.length) {
    if (strip) { strip.remove(); resize(sessionId); }
    return;
  }
  const fresh = !strip;
  if (fresh) {
    strip = build(sessionId);
    // Before the drag handle: it takes the element after it to be the composer.
    const before = chat.querySelector(':scope > .agent-chat-separator')
      || chat.querySelector(':scope > .agent-chat-input');
    chat.insertBefore(strip, before);
  }
  const { list, text } = strip._dom;
  const have = new Map([...list.children].map((r) => [r.dataset.work, r]));
  items.forEach((item, i) => {
    const row = have.get(item.key) || rowFor(item, sessionId);
    have.delete(item.key);
    if (list.children[i] !== row) list.insertBefore(row, list.children[i] || null);
    if (item.job) row.show(item.job, jobs.elapsed(item.job), jobs.state());
    else row.show(item.flow, window.TestRunData.status(item.projectId)?.state || 'ok');
  });
  for (const row of have.values()) row.remove();
  strip.dataset.count = items.length > 1 ? 'many' : 'one';
  const count = `${items.length} things running in the background`;
  if (text.textContent !== count) text.textContent = count;
  if (fresh) resize(sessionId);
}

function sync() {
  const wanted = new Map();
  for (const out of document.querySelectorAll('[id^="agent-output-"]')) {
    const chat = out.closest('.agent-chat');
    if (!chat) continue;
    const sessionId = out.id.slice('agent-output-'.length);
    const items = running(out, sessionId, wanted);
    paintStrip(chat, sessionId, items);
    const docked = new Set(items.map((i) => i.key));
    for (const mount of out.querySelectorAll('.background-job-mount')) {
      paintJobMount(mount);
      mount.toggleAttribute('data-docked', docked.has(`job:${mount.dataset.jobId}`));
    }
    for (const mount of out.querySelectorAll('.test-run-card-mount')) {
      mount.toggleAttribute('data-docked', docked.has(`flow:${mount.dataset.trcFlow}`));
    }
  }
  for (const [key, unsubscribe] of [...subs]) {
    if (!wanted.has(key)) { unsubscribe(); subs.delete(key); }
  }
  for (const [key, [projectId, sessionId]] of wanted) {
    if (!subs.has(key)) subs.set(key, window.TestRunData.subscribe(projectId, sessionId, queue));
  }
}

function queue() {
  if (queued) return;
  queued = true;
  queueMicrotask(() => {
    queued = false;
    try { sync(); } catch (e) { console.error('[background-strip] repaint failed', e); }
  });
}

jobs.subscribe(queue);
setInterval(() => { if (document.visibilityState !== 'hidden') queue(); }, TICK_MS);
window.syncBackgroundStrips = queue;     // index.html calls it after a modal rebuild
