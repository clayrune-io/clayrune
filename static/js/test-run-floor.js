// Floor-only display of the P11 projection. Never fetches or mutates a run.
// A launcher suite arrives rolled up (summary.flows, mc/test_run_flows.py); the
// wording and the thin/expanded choice are shared with the chat card and project
// panel.
import { duration, isExpanded, partsText, progressText, runningText, setExpanded, thinParts }
  from './test-run-flow-row.js';

const MAX_FLOWS_SHOWN = 3;
const flowList = summary => (summary.available !== false && Array.isArray(summary.flows) ? summary.flows : []);
const number = value => Number.isSafeInteger(value) && value >= 0 ? value : null;
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));
const active = summary => summary && (summary.available === false || number(summary.active_count) > 0);

function measurement(summary) {
  const total = number(summary.selected_total), done = number(summary.completed);
  if (summary.capture !== 'complete' || total === null || done === null || done > total) return null;
  return { total, done, percent: total > 0 ? Math.floor(100 * done / total) : null };
}

export function testRunFloorLine(summary) {
  if (!active(summary)) return '';
  if (summary.available === false) return 'testing unavailable';
  const flows = flowList(summary);
  if (flows.length) {
    const more = flows.length + (number(summary.other_count) || 0);
    const runs = more > 1 ? ` · ${more} runs` : '';
    if (more > 1) return `testing, multiple${runs}`;
    const { percent, done, total } = flows[0];
    if (number(percent) !== null) return `testing ${percent}%`;
    return number(total) === null ? 'testing, total unknown' : `testing ${done}/${total}`;
  }
  const measured = measurement(summary);
  const runs = summary.active_count > 1 ? ` · ${summary.active_count} runs` : '';
  if (measured) {
    if (measured.total > 0 && measured.done === measured.total) return `testing, finalizing${runs}`;
    return `testing ${measured.percent === null ? `${measured.done}/${measured.total}` : `${measured.percent}%`}${runs}`;
  }
  if (summary.phase === 'collecting') return 'testing, collecting';
  if (summary.active_count > 1) return `testing, multiple · ${summary.active_count} runs`;
  return 'testing, total unknown';
}

function countsHTML(counts) {
  if (!counts || typeof counts !== 'object') return '';
  return ['pass', 'fail', 'skip', 'error', 'xfail', 'xpass'].map(key => {
    const count = number(counts[key]);
    const alert = count > 0 && (key === 'fail' || key === 'error') ? ' fl-test-alert' : '';
    return count === null ? '' : `<span class="fl-test-${key}${alert}">${count} ${key}</span>`;
  }).join(' ');
}

// The figure card opens its chat on click and drags on pointer-down: the toggle
// keeps both to itself. The board is rewritten each poll, so the choice is read
// from the shared store on every render.
function toggleFloorFlow(button) {
  const on = !isExpanded(button.dataset.flowKey);
  setExpanded(button.dataset.flowKey, on);
  button.setAttribute('aria-expanded', on ? 'true' : 'false');
  button.nextElementSibling.hidden = !on;
}
if (typeof window !== 'undefined') window.toggleFloorTestFlow = toggleFloorFlow;

function flowRows(flow, place) {
  const key = `${place}|${flow.flow_id}`, open = isExpanded(key);
  const thin = thinParts(flow);
  const bad = thin.mark.startsWith('\u2715') ? ' fl-test-alert' : '';
  const bar = number(flow.total)
    ? `<progress max="${flow.total}" value="${number(flow.done) || 0}" aria-label="${escape(progressText(flow))}"></progress>` : '';
  const head = `<button type="button" class="fl-flow-toggle" data-flow-key="${escape(key)}" aria-expanded="${open}"
      onpointerdown="event.stopPropagation()" onclick="event.stopPropagation();toggleFloorTestFlow(this)"
    ><span>${escape(thin.count)}</span>${bar}<span>${escape(thin.percent)}</span><span class="fl-flow-mark${bad}">${escape(thin.mark)}</span></button>`;
  const rows = [`<span class="fl-flow-line">${escape([progressText(flow), partsText(flow)].filter(Boolean).join(' · '))}</span>`];
  const alert = flow.failed > 0 ? ' fl-test-alert' : '';
  rows.push(`<span class="fl-test-counts"><span>${number(flow.passed) || 0} passed</span> <span class="fl-test-fail${alert}">${number(flow.failed) || 0} failed</span></span>`);
  if (flow.running?.length) rows.push(`<span class="fl-flow-now">Running: ${escape(flow.running.map(runningText).join(', '))}</span>`);
  const time = [`${duration(flow.elapsed_seconds)} elapsed`];
  if (number(flow.eta_seconds) !== null) time.push(`about ${duration(flow.eta_seconds)} left`);
  rows.push(`<span>${escape(time.join(' · '))}</span>`);
  if (flow.capture_complete === false) rows.push('<span>partial capture</span>');
  return `<div class="fl-flow">${head}<div class="fl-flow-body"${open ? '' : ' hidden'}>${rows.join('')}</div></div>`;
}

function flowsHTML(summary, flows, place) {
  const rows = flows.slice(0, MAX_FLOWS_SHOWN).map(flow => flowRows(flow, place));
  if (flows.length > MAX_FLOWS_SHOWN) rows.push(`<span>+${flows.length - MAX_FLOWS_SHOWN} more suites</span>`);
  const other = number(summary.other_count);
  if (other) rows.push(`<span>+${other} other ${other === 1 ? 'run' : 'runs'}</span>`);
  return rows;
}

export function testRunFloorHTML(summary, { room = false, secondary = false } = {}) {
  if (!active(summary)) return '';
  const line = testRunFloorLine(summary);
  const measured = measurement(summary);
  const rows = [];
  const flows = flowList(summary);
  // A flow's thin line already says this, so the room does not spend a line on it.
  if (!flows.length && (room || secondary || summary.available === false)) rows.push(`<strong>${escape(line)}</strong>`);
  if (summary.available !== false) {
    if (flows.length) rows.push(...flowsHTML(summary, flows, room ? 'floor-room' : 'floor'));
    else if (measured) {
      const unit = summary.unit === 'script' ? 'scripts' : summary.unit === 'test' ? 'tests' : 'units';
      rows.push(`<span>${measured.done}/${measured.total} ${unit} done</span>`);
      if (measured.percent !== null) rows.push(`<progress max="${measured.total}" value="${measured.done}" aria-label="${escape(line)}"></progress>`);
    }
    const counts = flows.length ? '' : countsHTML(summary.counts);
    if (counts) rows.push(`<span class="fl-test-counts">${counts}</span>`);
    // Indeterminate summaries have no aggregate counts. Show observed outcomes
    // per run, never add incompatible units or imply complete capture.
    if (!flows.length && !counts && Array.isArray(summary.runs)) {
      for (const run of summary.runs.slice(0, 3)) {
        if (!run || typeof run !== 'object') continue;
        rows.push(`<span class="fl-test-run" title="${escape(run.run_id)}">${escape(run.runner || 'run')} · observed ${countsHTML(run.counts) || 'counts unknown'}</span>`);
      }
      const omitted = Math.max(0, (number(summary.active_count) || 0) - 3);
      if (omitted) rows.push(`<span>+${omitted} more runs</span>`);
    }
    if (!flows.length && summary.capture !== 'complete') rows.push('<span>partial capture</span>');
    if (summary.total_recalculated) rows.push('<span>total recalculated</span>');
    if (room) {
      for (const [key, label] of [['ownerless_count', 'ownerless'], ['unavailable_owner_count', 'owner unavailable']]) {
        const count = number(summary[key]);
        if (count) rows.push(`<span>${count} ${label}</span>`);
      }
    }
  }
  return `<div class="fl-test${room ? ' fl-test-room' : ''}${secondary ? ' fl-test-secondary' : ''}">${rows.join('')}</div>`;
}
