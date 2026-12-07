// ── One test flow as one row: a segmented bar and grouped units ──────────────
// Draws a flow record from the server (mc/test_run_flows.py); it computes no
// numbers of its own. `<test-run-flow>` is used by the chat card and the project
// panel; the Floor reuses the wording helpers. It updates in place, so an open
// group and keyboard focus survive the 1s poll. Every dynamic string enters the
// DOM through textContent / setAttribute.
//
// A row is one thin line (count, bar, percent, failed mark) until it is tapped.
// The choice is kept per place and flow for the browser-tab session, so a poll,
// a rebuild or a reload never re-expands or re-collapses it.

const VERDICTS = {
  running: 'Running', passed: 'Passed', failed: 'Failed', error: 'Error',
  timeout: 'Timed out', cancelled: 'Cancelled', no_tests: 'No tests ran',
  lost: 'Lost: no exit record',
};
const MARKS = { failed: 'Failed', error: 'Error', timeout: 'Timed out', lost: 'Lost',
                cancelled: 'Cancelled', no_tests: 'No tests ran' };
const BAD = ['failed', 'error', 'timeout', 'lost'];
const _open = new Map();   // "place|flow|group" -> the user's open/closed choice
const STORE = 'mc.testFlowExpanded';
const MAX_REMEMBERED = 100;

// Storage can be absent or refuse (private mode, sandboxed frame): the choice
// then lives for this page only.
function _stored() {
  try { return JSON.parse(globalThis.sessionStorage?.getItem(STORE) || '[]'); } catch (e) { return []; }
}
const _expanded = new Set(_stored());

export const isExpanded = (key) => _expanded.has(key);

export function setExpanded(key, on) {
  if (on) _expanded.add(key); else _expanded.delete(key);
  try {
    globalThis.sessionStorage?.setItem(STORE, JSON.stringify([..._expanded].slice(-MAX_REMEMBERED)));
  } catch (e) { console.warn('[test-run-flow-row] could not remember the row state', e); }
}

const _int = (v) => Number.isSafeInteger(v) && v >= 0;
const _scripts = (n) => (n === 1 ? 'script' : 'scripts');

export function duration(sec) {
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`;
}

/** The flow that holds a run, or null. */
export const flowForRun = (flows, runId) =>
  (Array.isArray(flows) ? flows.find((f) => f.run_ids.includes(runId)) : null) || null;

export function partsText(flow) {
  const n = flow.parts.length;
  if (n < 2) return '';
  return flow.part_index ? `part ${flow.part_index} of ${n}` : `${n} parts`;
}

export function progressText(flow) {
  const { total, done, percent } = flow;
  if (!_int(total)) return `${done} ${_scripts(done)} done, total not announced`;
  if (_int(percent)) return `${percent}% · ${done} of ${total} ${_scripts(total)}`;
  return `${done} of ${total} ${_scripts(total)} (not a verified percentage)`;
}

/** What the thin line says. `status` is the poller's state, when there is one. */
export function thinParts(flow, status) {
  const { total, done, percent } = flow;
  const count = _int(total) ? `${done}/${total} ${_scripts(total)}` : `${done} ${_scripts(done)}`;
  let mark = '';
  if (flow.failed > 0) mark = `✕ ${flow.failed} failed`;
  else if (flow.running?.some((u) => u.failed > 0)) mark = '✕ failing';
  else if (BAD.includes(flow.state)) mark = `✕ ${MARKS[flow.state]}`;
  else if (status === 'stale' || status === 'error') mark = 'delayed';
  else if (!flow.active) mark = flow.state === 'passed' ? '✓ Passed' : (MARKS[flow.state] || 'Status unknown');
  return { count, percent: _int(percent) ? `${percent}%` : '', mark };
}

export function runningText(unit) {
  let text = unit.name;
  const notes = [];
  if (unit.unit === 'test' && _int(unit.total)) notes.push(`${unit.completed} of ${unit.total} tests`);
  if (unit.failed > 0) notes.push(`${unit.failed} failed`);
  if (notes.length) text += ` (${notes.join(', ')})`;
  return text;
}

const _el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};

function _group(cls, summaryTag) {
  const box = _el(summaryTag ? 'details' : 'div', `trf-group ${cls}`);
  const head = _el(summaryTag ? 'summary' : 'div', 'trf-group-head');
  const list = _el('ul', 'trf-list');
  box.append(head, list);
  return { box, head, list, sig: null };
}

function _fill(group, title, count, items) {
  group.box.hidden = count === 0;
  group.head.textContent = `${title} (${count})`;
  const sig = JSON.stringify(items);
  if (sig === group.sig) return;
  group.sig = sig;
  group.list.replaceChildren(...items.map(({ name, detail }) => {
    const li = _el('li');
    li.append(_el('code', 'trf-name', name));
    if (detail) li.append(_el('div', 'trf-detail', detail));
    return li;
  }));
}

function _remember(details, key) {
  details.open = _open.get(key) === true;
  details.addEventListener('toggle', () => _open.set(key, details.open));
}

function _applyView(dom) {
  const full = isExpanded(dom.key);
  dom.root.dataset.view = full ? 'full' : 'thin';
  dom.body.hidden = !full;
  dom.toggle.setAttribute('aria-expanded', full ? 'true' : 'false');
  dom.chevron.textContent = full ? '\u25be' : '\u25b8';
}

function _build(root, flowId) {
  // The head line is the toggle in both views.
  const toggle = _el('button', 'trf-toggle');
  toggle.type = 'button';
  const title = _el('span', 'trf-title');
  const verdict = _el('span', 'trf-verdict');
  const short = _el('span', 'trf-short');
  const mini = _el('span', 'trf-mini');
  const pct = _el('span', 'trf-pct');
  const mark = _el('span', 'trf-mark');
  const chevron = _el('span', 'trf-chevron');
  mini.setAttribute('aria-hidden', 'true');
  chevron.setAttribute('aria-hidden', 'true');
  toggle.append(_el('span', 'trf-kicker', 'Test run'), title, short, mini, pct, mark, verdict, chevron);
  const bar = _el('div', 'trf-bar');
  bar.setAttribute('role', 'progressbar');
  bar.setAttribute('aria-valuemin', '0');
  const line = _el('div', 'trf-line');
  const counts = _el('div', 'trf-counts');
  const passed = _el('span', 'trf-count');
  const failed = _el('span', 'trf-count trf-count-failed');
  counts.append(passed, failed);
  const now = _el('div', 'trf-now');
  const meta = _el('div', 'trf-meta');
  const note = _el('div', 'trf-note');
  const units = _el('details', 'trf-units');
  const unitsHead = _el('summary', 'trf-units-head', 'Show scripts');
  const bad = _group('trf-failed');
  const running = _group('trf-running');
  const waiting = _el('div', 'trf-group-head trf-waiting');
  const notRun = _el('div', 'trf-group-head trf-not-run');
  const good = _group('trf-passed', true);
  units.append(unitsHead, bad.box, running.box, waiting, notRun, good.box);
  // Opening a row in one chat or the panel does not open it elsewhere.
  const key = `${root.dataset.scope || ''}|${flowId}`;
  _remember(units, `${key}|units`);
  _remember(good.box, `${key}|passed`);
  const live = _el('div', 'trf-live');
  live.setAttribute('role', 'status');
  live.setAttribute('aria-live', 'polite');
  const body = _el('div', 'trf-body');
  body.append(bar, line, counts, now, meta, note, units);
  root.replaceChildren(toggle, body, live);
  const dom = { root, key, toggle, body, chevron, title, verdict, short, mini, pct, mark,
                bar, line, passed, failed, now, meta, note, units, bad, running,
                waiting, notRun, good, live, wasActive: null };
  toggle.addEventListener('click', () => {
    setExpanded(key, !isExpanded(key));
    _applyView(dom);
    // The row is often the last line of a chat: keep what was just opened in view.
    root.scrollIntoView?.({ block: 'nearest' });
  });
  return dom;
}

function _paintSegments(bar, flow) {
  const sig = flow.parts.map((p) => p.run_id).join(',');
  if (sig !== bar._sig) {
    bar._sig = sig;
    bar.replaceChildren(...flow.parts.map(() => {
      const seg = _el('span', 'trf-seg');
      seg.append(_el('i', 'trf-seg-done'), _el('i', 'trf-seg-failed'));
      return seg;
    }));
  }
  flow.parts.forEach((part, i) => {
    const seg = bar.children[i];
    const total = _int(part.total) ? part.total : 0;
    const share = (n) => (total ? `${Math.min(100, (100 * n) / total)}%` : '0%');
    seg.style.flexGrow = String(total || 1);
    seg.children[0].style.width = share(Math.max(0, part.done - part.failed));
    seg.children[1].style.width = share(part.failed);
    seg.title = `Part ${i + 1}: ${part.done} of ${total || '?'}`;
  });
}

function _paintBar(bar, flow) {
  _paintSegments(bar, flow);
  if (_int(flow.percent)) bar.setAttribute('aria-valuenow', String(flow.percent));
  else bar.removeAttribute('aria-valuenow');
  bar.setAttribute('aria-valuemax', '100');
  bar.setAttribute('aria-label', [progressText(flow), partsText(flow)].filter(Boolean).join(', '));
}

function _paint(root, flow, status) {
  if (!root._trf) root._trf = _build(root, flow.flow_id);
  const d = root._trf;
  const sofar = flow.job_running && flow.state === 'passed';
  const verdict = sofar ? 'Passed so far' : (VERDICTS[flow.state] || 'Status unknown');
  const failing = flow.failed > 0 || flow.running.some((u) => u.failed > 0)
    || BAD.includes(flow.state);
  root.dataset.flowId = flow.flow_id;
  root.dataset.state = flow.state;
  root.dataset.tone = failing ? 'bad' : flow.state === 'running' || sofar ? 'run'
    : flow.state === 'passed' ? 'ok' : 'warn';
  d.title.textContent = flow.label;
  d.verdict.textContent = verdict;
  _paintBar(d.bar, flow);
  _paintSegments(d.mini, flow);
  const thin = thinParts(flow, status);
  d.short.textContent = thin.count;
  d.pct.textContent = thin.percent;
  d.mark.textContent = thin.mark;
  // The thin line's drawn parts are not read out by a button, so name it.
  d.toggle.setAttribute('aria-label',
    [`Test run ${flow.label}: ${verdict}`, thin.count, thin.percent, thin.mark].filter(Boolean).join(', '));
  _applyView(d);
  d.line.textContent = [progressText(flow), partsText(flow)].filter(Boolean).join(' · ');
  d.passed.textContent = `${flow.passed} passed`;
  d.failed.textContent = `${flow.failed} failed`;
  d.failed.classList.toggle('is-alert', flow.failed > 0);

  d.now.textContent = flow.running.length ? `Running: ${flow.running.map(runningText).join(', ')}` : '';
  d.now.hidden = !flow.running.length;
  const meta = [`${duration(flow.elapsed_seconds)} elapsed`];
  if (_int(flow.eta_seconds)) meta.push(`about ${duration(flow.eta_seconds)} left`);
  d.meta.textContent = meta.join(' · ');

  const notes = [];
  if (status === 'stale' || status === 'error') notes.push('Updates are delayed; showing the last known state.');
  if (flow.job_running) notes.push('The background job is still running; more parts may follow.');
  if (!flow.capture_complete) notes.push('Capture was incomplete; counts may be low.');
  d.note.textContent = notes.join(' ');
  d.note.hidden = !notes.length;

  _fill(d.bad, 'Failed', flow.failed_units.length, flow.failed_units.map((u) => {
    const more = u.test_total - u.tests.length;
    return { name: u.name, detail: u.tests.join(', ') + (more > 0 ? `, +${more} more` : '') };
  }));
  _fill(d.running, 'Running', flow.running.length, flow.running.map((u) => ({ name: runningText(u) })));
  d.waiting.textContent = `Waiting (${flow.waiting})`;
  d.waiting.hidden = !flow.waiting;
  d.notRun.textContent = `Not run (${flow.not_run})`;
  d.notRun.hidden = !flow.not_run;
  _fill(d.good, 'Passed', flow.passed_units.length, flow.passed_units.map((name) => ({ name })));

  // One announcement, only when a flow we watched run finishes.
  if (d.wasActive === true && !flow.active) {
    d.live.textContent = `Test run ${verdict}${flow.failed ? `, ${flow.failed} failed` : ''}.`;
  }
  d.wasActive = flow.active;
}

if (typeof customElements !== 'undefined' && !customElements.get('test-run-flow')) {
  customElements.define('test-run-flow', class extends HTMLElement {
    connectedCallback() {
      // A string-built host (project panel) paints from the shared cache at once.
      if (this._trf || !this.dataset.project) return;
      const flow = (window.TestRunData?.flows?.(this.dataset.project) || [])
        .find((f) => f.flow_id === this.dataset.flowId);
      if (flow) this.show(flow, 'ok');
    }
    show(flow, status) { _paint(this, flow, status); }
  });
}
