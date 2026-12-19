// ── Workflow run panel: the live run, the approval step, the last run ────────
//
// Everything drawn in `#wfb-live-run-slot` above the canvas, plus the poll that
// keeps it fresh and the node badges that mirror it (split out of
// workflow-builder.js, which owns the canvas and calls in here).
//
// Three rules hold it together:
//  - A decision is human-only. It goes through humanProofFetch (retyped
//    dashboard passcode), one POST per press, never stored.
//  - A poll tick must not disturb the reader: the slot is rewritten only when
//    its markup actually changes, and open sections, scroll positions and
//    focus are carried across a rewrite (st.runUi).
//  - Step output is model or tool text. It is only ever escaped text.

export const WF_LIVE_RUN_STATUSES = ['running', 'waiting'];

// GET every few seconds rather than one more SSE stream: Chromium allows 6
// connections per origin and the chat pane already holds one.
const POLL_MS = 4000;
let _pollTimer = null;
let _host = null; // {getState, syncThenRender, focusNode, statusBadge}

export function wfRunPanelInit(host) { _host = host; }

// ── Run state on the builder's `st` ──────────────────────────────────────────
// st.liveRun: the run that is still going. st.lastRun: the newest finished one,
// shown only while nothing is live. st.runGen drops a read that started before
// a newer write (a slow poll must not bring back an answered step).

export function wfSetRun(st, run) {
  if (!st || !run || !run.id) return;
  st.runGen = (st.runGen || 0) + 1;
  st.runNotice = '';
  if (WF_LIVE_RUN_STATUSES.includes(run.status)) {
    st.liveRun = run;
  } else {
    st.liveRun = null;
    st.lastRun = run;
  }
}

// A failed read leaves what is on screen alone: one dropped request must not
// take the approval buttons away or stop the poll.
export async function wfLoadRuns(st) {
  if (!st || !st.workflowId) { if (st) { st.liveRun = null; st.lastRun = null; } return; }
  const gen = st.runGen || 0;
  let runs;
  try {
    const res = await fetch(`${API_BASE}/api/workflows/${encodeURIComponent(st.workflowId)}/runs?limit=5`);
    if (!res.ok) return;
    runs = await res.json();
  } catch (e) {
    console.warn('[workflow-run-panel] could not read runs:', e);
    return;
  }
  if ((st.runGen || 0) !== gen || !Array.isArray(runs)) return;
  st.liveRun = runs.find(r => WF_LIVE_RUN_STATUSES.includes(r.status)) || null;
  st.lastRun = st.liveRun ? null : (runs[0] || null);
}

export function wfStopLivePoll() {
  if (_pollTimer) { clearInterval(_pollTimer); _pollTimer = null; }
}

export function wfStartLivePollIfNeeded(st) {
  if (!st || !st.liveRun) { wfStopLivePoll(); return; }
  if (!_pollTimer) _pollTimer = setInterval(_pollTick, POLL_MS);
}

// Stops itself when the canvas is off screen or the run is over.
async function _pollTick() {
  const st = _host.getState();
  if (!st || !st.liveRun || !document.getElementById('wfb-live-run-slot')) { wfStopLivePoll(); return; }
  await wfLoadRuns(st);
  if (!document.getElementById('wfb-live-run-slot')) { wfStopLivePoll(); return; }
  wfApplyLiveRunToDom(st);
  if (!st.liveRun) wfStopLivePoll();
}

// ── Painting ─────────────────────────────────────────────────────────────────

const NODE_LIVE_CLASSES = ['running', 'waiting', 'completed', 'failed', 'cancelled', 'skipped']
  .map(s => `wfb-node-live-${s}`);

// Patches the panel and the node badges in place. Never a full canvas render: a
// poll fires while someone may be typing in a card.
export function wfApplyLiveRunToDom(st) {
  wfRunPanelMount(st);
  document.querySelectorAll('#wfb-world .wfb-node[data-name]').forEach((el) => {
    const name = el.dataset.name;
    el.classList.remove(...NODE_LIVE_CLASSES);
    const oldBadge = el.querySelector('.wfb-node-head > .wfb-node-live-badge');
    if (oldBadge) oldBadge.remove();
    const liveStep = (st.liveRun && st.liveRun.steps) ? st.liveRun.steps[name] : null;
    const status = liveStep ? liveStep.status : null;
    if (status && status !== 'pending') {
      el.classList.add(`wfb-node-live-${status}`);
      const head = el.querySelector('.wfb-node-head');
      if (head) head.insertAdjacentHTML('afterbegin', _host.statusBadge(status));
    }
  });
}

export function wfRunPanelMount(st) {
  const slot = document.getElementById('wfb-live-run-slot');
  if (!slot || !st) return;
  const html = _panelHTML(st);
  if (slot._wfrpHtml === html) return;
  const ui = st.runUi || (st.runUi = { open: {}, scroll: {} });
  const active = document.activeElement;
  const focusKey = active && slot.contains(active) ? active.dataset.wfrpKey : '';
  slot.innerHTML = html;
  slot._wfrpHtml = html;
  const scrollers = [...slot.querySelectorAll('[data-wfrp-scroll]')];
  const restoreScroll = () => scrollers.forEach((el) => { el.scrollTop = ui.scroll[el.dataset.wfrpScroll] || 0; });
  slot.querySelectorAll('details[data-wfrp-open]').forEach((d) => {
    d.open = !!ui.open[d.dataset.wfrpOpen];
    // Recorded on the press itself: `toggle` is queued, and a redraw can land
    // before it does.
    d.querySelector('summary').addEventListener('click', () => { ui.open[d.dataset.wfrpOpen] = !d.open; });
    d.addEventListener('toggle', () => {
      ui.open[d.dataset.wfrpOpen] = d.open;
      if (d.open) restoreScroll();
    });
  });
  restoreScroll();
  scrollers.forEach((el) => el.addEventListener('scroll', () => {
    ui.scroll[el.dataset.wfrpScroll] = el.scrollTop;
  }, { passive: true }));
  if (focusKey) {
    const again = slot.querySelector(`[data-wfrp-key="${CSS.escape(focusKey)}"]`);
    if (again) again.focus({ preventScroll: true });
  }
}

function _panelHTML(st) {
  const notice = st.runNotice ? `<div class="wfrp-notice" role="alert">${esc(st.runNotice)}</div>` : '';
  if (st.liveRun) return notice + _stripHTML(st) + _approvalHTML(st);
  return notice + _lastRunHTML(st);
}

// The run's own frozen definition: the canvas may have been edited since.
function _runNodes(st, run) {
  const def = run.definition || st.def || {};
  return { nodes: def.nodes || [], edges: def.edges || [] };
}

function _waitingStepName(run) {
  return Object.keys(run.steps || {}).find(n => run.steps[n].status === 'waiting') || null;
}

function _waitingApproval(st, run) {
  if (run.status !== 'waiting') return null;
  const name = _waitingStepName(run);
  const node = name && _runNodes(st, run).nodes.find(n => n.name === name);
  return node && node.type === 'approval' ? node : null;
}

function _when(iso) {
  return iso ? new Date(iso).toLocaleString() : '';
}

function _stripHTML(st) {
  const run = st.liveRun;
  const inFlight = Object.entries(run.steps || {})
    .filter(([, s]) => WF_LIVE_RUN_STATUSES.includes(s.status)).map(([n]) => n);
  const since = _when((run.trigger && run.trigger.fired_at) || run.created);
  // A real <button> so the step is reachable by keyboard; it pans to the node.
  const steps = inFlight
    .map(n => `<button type="button" class="wfb-live-run-step-link" data-wfrp-key="link:${esc(n)}" onclick="_wfFocusLiveNode('${window.jsAttr(n)}')">${esc(n)}</button>`)
    .join(', ');
  const waitStep = run.steps && run.steps[_waitingStepName(run)];
  let state;
  if (_waitingApproval(st, run)) state = `is waiting for you at ${steps}`;
  else if (waitStep && waitStep.resume_at) state = `is paused at ${steps} until ${esc(_when(waitStep.resume_at))}`;
  else state = `is ${esc(run.status)}${steps ? ` on ${steps}` : ''}`;
  return `<div class="wfb-live-run" data-run-id="${esc(run.id)}">
      <span class="wfb-live-run-dot"></span>
      <span class="wfb-live-run-text">Run <code>${esc(run.id)}</code> ${state}${since ? ` · started ${esc(since)}` : ''}. A new run can't start until it ends.</span>
      <button type="button" class="wfb-toolbar-btn wfb-live-run-cancel" data-wfrp-key="cancel" onclick="_wfCancelRun()" ${st.cancellingRun ? 'disabled' : ''}
        title="Stop this run from advancing. Any agent already working keeps going; stop it from its own chat.">${st.cancellingRun ? 'Cancelling…' : 'Cancel run'}</button>
    </div>`;
}

function _textBlock(key, text) {
  return `<pre class="wfrp-text" tabindex="0" data-wfrp-key="${esc(key)}" data-wfrp-scroll="${esc(key)}">${esc(text)}</pre>`;
}

function _approvalHTML(st) {
  const run = st.liveRun;
  const node = _waitingApproval(st, run);
  if (!node) return '';
  const parents = _runNodes(st, run).edges
    .filter(e => e.to === node.name && (run.steps[e.from] || {}).status === 'completed')
    .map(e => e.from);
  const shown = parents.map((name) => {
    const text = String(run.steps[name].output || '');
    return text.trim()
      ? `<div class="wfrp-from">What the step "${esc(name)}" produced:</div>${_textBlock(`${run.id}:prev:${name}`, text)}`
      : `<div class="wfrp-from">The step "${esc(name)}" produced no text.</div>`;
  }).join('') || '<div class="wfrp-from">No step ran before this one.</div>';
  const sending = st.deciding && st.deciding.step === node.name ? st.deciding.choice : null;
  const buttons = (node.options || []).map((opt, i) =>
    `<button type="button" class="wfb-toolbar-btn wfrp-option" data-wfrp-key="opt:${i}" data-run="${esc(run.id)}" data-step="${esc(node.name)}" data-choice="${esc(opt)}"
      onclick="_wfDecide(this)" ${st.deciding ? 'disabled' : ''}>${sending === opt ? 'Sending…' : esc(opt)}</button>`).join('');
  return `<section class="wfrp-approval" aria-label="Your answer is needed">
      <div class="wfrp-title">Waiting for you: the step "${esc(node.name)}"</div>
      <div class="wfrp-body" data-wfrp-scroll="${esc(run.id)}:body">${shown}</div>
      <div class="wfrp-ask">Choose one to continue the run. You will be asked for your dashboard passcode.</div>
      <div class="wfrp-options">${buttons}</div>
    </section>`;
}

const RUN_WORDS = { completed: 'Finished', failed: 'Failed', cancelled: 'Cancelled', interrupted: 'Interrupted' };
const STEP_WORDS = { completed: 'Done', failed: 'Failed', cancelled: 'Cancelled', skipped: 'Skipped',
  pending: 'Did not run', running: 'Did not finish', waiting: 'Not answered' };

// Step names in the order they run (the server sorts the steps object by key).
function _stepOrder(st, run) {
  const { nodes, edges } = _runNodes(st, run);
  const names = nodes.map(n => n.name).filter(n => run.steps && run.steps[n]);
  const left = new Set(names);
  const order = [];
  while (left.size) {
    const next = names.find(n => left.has(n) && !edges.some(e => e.to === n && left.has(e.from)))
      || [...left][0];
    order.push(next);
    left.delete(next);
  }
  Object.keys(run.steps || {}).forEach((n) => { if (!order.includes(n)) order.push(n); });
  return order;
}

function _lastRunHTML(st) {
  const run = st.lastRun;
  if (!run) return '';
  const { nodes } = _runNodes(st, run);
  const rows = _stepOrder(st, run).map((name) => {
    const step = run.steps[name];
    const node = nodes.find(n => n.name === name);
    let text = String(step.error || step.output || '');
    if (!step.error && text && node && node.type === 'approval') text = `Answered: ${text}`;
    const key = `${run.id}:step:${name}`;
    return `<details class="wfrp-step wfrp-step-${esc(step.status)}" data-wfrp-open="${esc(key)}">
        <summary data-wfrp-key="${esc(key)}:sum"><span class="wfrp-state">${esc(STEP_WORDS[step.status] || step.status)}</span> <span class="wfrp-name">${esc(name)}</span></summary>
        ${text ? _textBlock(key, text) : '<div class="wfrp-from">No output.</div>'}
      </details>`;
  }).join('');
  const at = _when(run.cancelled_at || run.updated || run.created);
  // A cancel's "cancelled by operator" repeats the headline.
  const error = run.error && run.status !== 'cancelled'
    ? `<div class="wfrp-run-error">${esc(run.error)}</div>` : '';
  return `<section class="wfrp-last wfrp-last-${esc(run.status)}" aria-label="Last run">
      <div class="wfrp-title">Last run: ${esc(RUN_WORDS[run.status] || run.status)}${at ? ` · ${esc(at)}` : ''}</div>
      <div class="wfrp-body" data-wfrp-scroll="${esc(run.id)}:body">${error}${rows}</div>
    </section>`;
}

// ── Actions ──────────────────────────────────────────────────────────────────

async function _wfDecide(btn) {
  const st = _host.getState();
  const run = st && st.liveRun;
  const { step, choice } = btn.dataset;
  // st.deciding is set before the first await: one press, one POST.
  if (!run || st.deciding || btn.dataset.run !== run.id) return;
  st.deciding = { step, choice };
  st.runNotice = '';
  wfRunPanelMount(st);
  try {
    const result = await humanProofFetch(`${API_BASE}/api/workflow-runs/${encodeURIComponent(run.id)}/decision`, {
      method: 'POST', body: JSON.stringify({ choice, step }),
    }, {
      title: 'Answer this step',
      description: `You are choosing "${choice}" for the step "${step}". Re-enter your dashboard passcode to confirm it is you.`,
    });
    if (result === null) return; // closed the passcode prompt: nothing was sent
    if (result.ok && result.body && result.body.ok) {
      wfSetRun(st, result.body.run);
      showToast(`Answered "${choice}".`, 3000);
      return;
    }
    const why = (result.body && result.body.error) || `HTTP ${result.status}`;
    await wfLoadRuns(st); // re-read rather than guess from the error text
    const still = st.liveRun && st.liveRun.id === run.id && _waitingStepName(st.liveRun) === step;
    st.runNotice = still
      ? `Your answer was not saved: ${why}`
      : `Your answer was not used: the step "${step}" was already answered, or the run ended. This is the run as it is now.`;
  } catch (e) {
    st.runNotice = `Your answer was not saved: ${e.message}`;
  } finally {
    st.deciding = null;
    wfStartLivePollIfNeeded(st);
    wfApplyLiveRunToDom(st);
  }
}

// Cancel marks the RUN cancelled and deliberately leaves any in-flight agent
// session running (its chat's Stop owns that), so the toast names what is still
// going.
async function _wfCancelRun() {
  const st = _host.getState();
  const run = st && st.liveRun;
  if (!run || st.cancellingRun) return;
  if (!confirm(`Cancel run ${run.id}? Its remaining steps will not run. An agent already working on a step keeps going until you stop it from its chat.`)) return;
  st.cancellingRun = true;
  _host.syncThenRender();
  try {
    const result = await humanProofFetch(`${API_BASE}/api/workflow-runs/${encodeURIComponent(run.id)}/cancel`, {
      method: 'POST',
    }, {
      title: 'Cancel run',
      description: 'Re-enter your dashboard passcode to cancel this run.',
    });
    if (result === null) return;
    const data = result.body;
    if (!result.ok || !data || !data.ok) {
      // Only the cancel route's OWN JSON answer proves the run is no longer
      // live. A 404 with no JSON body is the server saying the route does not
      // exist -- a server process older than the route. 2026-09-14: Ron's
      // Cancel of run-5de9dfa5 got exactly that; this branch cleared the strip
      // and toasted "already ended" while the run stayed live and kept
      // refusing every new run.
      const err = data && data.error;
      if (err && (result.status === 409 || result.status === 404)) {
        await wfLoadRuns(st); // re-read the truth rather than assume it
        showToast('That run had already ended: ' + err, 5000);
      } else {
        showToast('Cancel failed: ' + (err || ('HTTP ' + result.status +
          (data ? '' : ' — the server did not recognise the cancel request; it may be running older code and need a restart'))), 9000);
      }
      return;
    }
    if (data.run) wfSetRun(st, data.run);
    else st.liveRun = null;
    const left = (data.run && data.run.left_running) || [];
    showToast(left.length
      ? `Run cancelled. Still working: ${left.map(l => `${l.step} (session ${l.session_id})`).join(', ')}. Stop it from its chat if you need to.`
      : 'Run cancelled.', left.length ? 8000 : 3000);
  } catch (e) {
    showToast('Cancel failed: ' + e.message, 6000);
  } finally {
    st.cancellingRun = false;
    // Stops the timer once nothing is live; a network failure leaves liveRun
    // set and the poll running.
    wfStartLivePollIfNeeded(st);
    _host.syncThenRender();
  }
}

function _wfFocusLiveNode(name) {
  const st = _host.getState();
  if (st) _host.focusNode(st, name);
}

window._wfDecide = _wfDecide;
window._wfCancelRun = _wfCancelRun;
window._wfFocusLiveNode = _wfFocusLiveNode;
