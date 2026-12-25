// Developer harness panel (DH-M6, docs/DEV_HARNESS_SPEC.md sections 9 and 10.1):
// the dialog itself. Opened from the project window menu.
//
// One `session` object per opening. A later opening replaces it, so a slow answer
// for another project, or for an earlier run, finds itself no longer current and
// is dropped before it touches the screen.

import { makeDraft, profileDraft, cannotEnforce, nextStep } from './dev-harness-model.js';
import { headerHtml, bodyHtml, footerHtml } from './dev-harness-view.js';
import * as act from './dev-harness-actions.js';

const OVERLAY_ID = 'dev-harness-overlay';
const POLL_MS = 1500;
let current = null;
let opener = null;

const projectName = (pid) => {
  const p = (typeof allProjects === 'undefined' ? [] : allProjects).find((x) => x.id === pid);
  return p ? (p.name || p.id) : pid;
};

function overlay() {
  let ov = document.getElementById(OVERLAY_ID);
  if (ov) return ov;
  ov = document.createElement('div');
  ov.id = OVERLAY_ID;
  ov.className = 'mc-dialog-overlay';
  ov.innerHTML = `<div class="mc-dialog dh-dialog" role="dialog" aria-modal="true" aria-labelledby="dh-heading" tabindex="-1">
    <div class="dh-head"></div><div class="dh-scroll"></div><div class="dh-foot"></div></div>`;
  ov.addEventListener('click', (ev) => { if (ev.target === ov) close(); else onClick(ev); });
  ov.addEventListener('change', onChange);
  ov.addEventListener('input', onInput);
  ov.addEventListener('keydown', onKey);
  ov.addEventListener('toggle', onToggle, true);
  document.body.appendChild(ov);
  return ov;
}

const part = (name) => overlay().querySelector('.dh-' + name);

// Redraw, keeping the keyboard where it was and the scroll where it was.
function render(session) {
  if (!session.alive()) return;
  const state = session.state;
  const scroller = part('scroll');
  const top = scroller.scrollTop;
  const focused = document.activeElement;
  const hadFocus = overlay().contains(focused);
  const id = hadFocus ? focused.id : '';
  part('head').innerHTML = headerHtml(projectName(session.pid));
  if (!state.overview) {
    scroller.innerHTML = state.message
      ? `<div class="dh-next" data-dh-next="load-failed"><span class="dh-next-label">Next step</span><span>${esc(state.message.text)}</span></div>
         <button type="button" class="btn-secondary" id="dh-retry" data-dh="retry">Try again</button>`
      : '<p class="settings-hint">Loading...</p>';
    part('foot').innerHTML = '';
  } else {
    scroller.innerHTML = bodyHtml(state);
    part('foot').innerHTML = footerHtml(state);
  }
  scroller.scrollTop = top;
  if (hadFocus) {
    const next = id && document.getElementById(id);
    if (next && !next.disabled) next.focus({ preventScroll: true });
    else overlay().querySelector('.dh-dialog').focus({ preventScroll: true });
  }
}

function say(session, text, error) {
  session.state.message = text ? { text, error: !!error } : null;
  render(session);
}

// keepDraft: a reload after an install or a run must not throw away edits.
async function load(session, keepDraft) {
  const ticket = ++session.ticket;
  let overview;
  let catalogue;
  try {
    [overview, catalogue] = await Promise.all([
      act.request(act.api(session.pid, '/overview')),
      session.state.catalogue || act.request(act.api(session.pid, '/catalogue')),
    ]);
  } catch (err) {
    if (session.alive() && ticket === session.ticket) say(session, err.message, true);
    return;
  }
  if (!session.alive() || ticket !== session.ticket) return;
  const state = session.state;
  const revisionMoved = !state.overview || state.overview.revision !== overview.revision;
  state.overview = overview;
  state.catalogue = catalogue;
  if (revisionMoved || !keepDraft) {
    state.draft = makeDraft(overview);
    state.mode = overview.mode || 'preview';
    state.confirm = null;
  }
  if (!overview.chats.some((c) => c.session_id === state.chat)) {
    state.chat = overview.chats.length ? overview.chats[0].session_id : '';
  }
  if (!state.opened) {
    state.opened = true;
    const section = nextStep(overview, catalogue, state.draft).section;
    if (section) state.open.add(section);
  }
  const pending = overview.runs.find((r) => r.status === 'pending');
  render(session);
  if (pending) watch(session, pending.run_id);
}

// Poll one run. Only the run being watched may report.
async function watch(session, runId) {
  if (session.watching === runId) return;
  session.watching = runId;
  session.state.watching = runId;
  render(session);
  while (session.alive() && session.watching === runId) {
    await new Promise((done) => setTimeout(done, POLL_MS));
    if (!session.alive() || session.watching !== runId) return;
    let run;
    try { run = await act.request(act.api(session.pid, '/runs/' + runId)); }
    catch (err) {
      if (!session.alive() || session.watching !== runId) return;
      session.watching = null;
      session.state.watching = null;
      say(session, err.message, true);
      return;
    }
    if (!session.alive() || session.watching !== runId) return;
    if (run.status !== 'pending') {
      session.watching = null;
      session.state.watching = null;
      session.state.open.add('runs');
      session.state.message = run.status === 'pass'
        ? { text: 'The run passed.', error: false }
        : { text: 'The run did not pass. See Results.', error: true };
      await load(session, true);
      return;
    }
  }
}

async function working(session, fn) {
  if (session.state.busy) return;
  session.state.busy = true;
  session.state.message = null;
  render(session);
  try {
    await fn();
  } catch (err) {
    if (session.alive()) session.state.message = { text: err.message, error: true };
  }
  session.state.busy = false;
  render(session);
}

const actions = {
  close: () => close(),
  retry: (s) => { s.state.message = null; render(s); load(s, true); },
  refresh: (s) => load(s, true),
  relax: (s) => {
    for (const id of cannotEnforce(s.state.catalogue, s.state.draft.practices)) {
      s.state.draft.practices[id].severity = 'warning';
    }
    s.state.confirm = null;
    render(s);
  },
  activate: (s) => working(s, async () => {
    const pending = await act.prepare(s);
    if (!s.alive()) return;
    s.state.confirm = pending;
    s.state.busy = false;
    render(s);
    const box = document.getElementById('dh-confirm');
    if (box) box.focus();
  }),
  cancel: (s) => { s.state.confirm = null; render(s); document.getElementById('dh-activate')?.focus(); },
  confirm: (s) => working(s, async () => {
    const pending = s.state.confirm;
    if (!pending) return;
    const done = await act.activate(s, pending);
    if (!done || !s.alive()) return;
    s.state.confirm = null;
    s.state.message = { text: `Saved. Now in ${done.mode}.`, error: false };
    await load(s, false);
  }),
  run: (s) => working(s, async () => {
    const started = await act.startRun(s);
    if (!s.alive()) return;
    if (!started.run_id) {
      s.state.message = { text: 'Nothing was run: this setup has no runnable checks for this code.', error: true };
      return;
    }
    s.state.message = { text: 'The run started as a job in the chat you picked.', error: false };
    s.state.busy = false;
    watch(s, started.run_id);
  }),
  fetch: (s) => working(s, async () => {
    const plan = await act.fetchPlan(s);
    if (plan && s.alive()) s.state.install = plan;
  }),
  install: (s) => working(s, async () => {
    const job = await act.install(s);
    if (job && s.alive()) {
      s.state.message = { text: 'The install is running as a job in that chat. Press Check again when it finishes.', error: false };
    }
  }),
};

function onClick(ev) {
  const el = ev.target.closest('[data-dh]');
  if (!el || !current || el.tagName !== 'BUTTON' || el.disabled) return;
  const run = actions[el.dataset.dh];
  if (run) run(current);
}

function edit(el) {
  const state = current.state;
  const { dh, id, key } = el.dataset;
  if (dh === 'enabled') state.draft.practices[id].enabled = el.checked;
  else if (dh === 'severity') state.draft.practices[id].severity = el.value;
  else if (dh === 'cap') {
    const caps = state.draft.practices[id].caps;
    if (el.value === '' || !Number.isFinite(Number(el.value))) delete caps[key];
    else caps[key] = Number(el.value);
  } else if (dh === 'commands') state.draft.commandsText = el.value;
  else return false;
  return true;
}

function onInput(ev) {
  const el = ev.target;
  // Typing updates the draft without a redraw, so the cursor never moves.
  if (current && current.state.overview && (el.dataset.dh === 'cap' || el.dataset.dh === 'commands')) {
    edit(el);
    if (current.state.confirm) { current.state.confirm = null; part('foot').innerHTML = footerHtml(current.state); }
  }
}

function onChange(ev) {
  const el = ev.target;
  if (!current || !current.state.overview) return;
  const state = current.state;
  const dh = el.dataset.dh;
  if (dh === 'chat') { state.chat = el.value; return; }
  if (dh === 'ack') { state.confirm.ack = el.checked; render(current); return; }
  if (dh === 'mode') { state.mode = el.value; state.confirm = null; state.message = null; }
  else if (dh === 'profile') { state.draft = profileDraft(state.catalogue, el.value, state.draft); state.confirm = null; state.install = null; }
  else if (dh === 'cap' || dh === 'commands') return;
  else if (edit(el)) { state.confirm = null; if (dh === 'enabled') state.install = null; }
  else return;
  render(current);
}

function onToggle(ev) {
  const id = ev.target.dataset && ev.target.dataset.dhSection;
  if (!id || !current) return;
  if (ev.target.open) current.state.open.add(id);
  else current.state.open.delete(id);
}

function onKey(ev) {
  if (ev.key === 'Escape') {
    ev.preventDefault();
    ev.stopPropagation();
    close();
    return;
  }
  if (ev.key !== 'Tab') return;
  const items = [...overlay().querySelectorAll('button, input, select, textarea, summary')]
    .filter((el) => !el.disabled && el.getClientRects().length);
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (ev.shiftKey && (document.activeElement === first || !items.includes(document.activeElement))) {
    ev.preventDefault(); last.focus();
  } else if (!ev.shiftKey && document.activeElement === last) {
    ev.preventDefault(); first.focus();
  }
}

function open(projectId) {
  if (!opener || !document.getElementById(OVERLAY_ID)?.classList.contains('visible')) {
    opener = document.activeElement;
  }
  const session = {
    pid: projectId, ticket: 0, watching: null,
    state: {
      overview: null, catalogue: null, draft: null, mode: 'preview', chat: '', confirm: null,
      install: null, message: null, busy: false, watching: null, open: new Set(), opened: false,
    },
  };
  session.alive = () => current === session;
  current = session;
  const ov = overlay();
  ov.classList.add('visible');
  part('scroll').scrollTop = 0;
  render(session);
  ov.querySelector('.dh-dialog').focus({ preventScroll: true });
  load(session, false);
}

function close() {
  current = null;
  const ov = document.getElementById(OVERLAY_ID);
  if (!ov) return;
  ov.classList.remove('visible');
  for (const name of ['head', 'scroll', 'foot']) ov.querySelector('.dh-' + name).innerHTML = '';
  if (opener && opener.isConnected) opener.focus();
  opener = null;
}

window.DevHarnessPanel = { open, close };
window.openDevHarnessPanel = open;
