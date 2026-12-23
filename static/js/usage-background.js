// Usage report: "Unexplained use" and "Background calls" (dac7c0e5).
// Data: GET /api/system/usage/background (mc/run_ledger_report.py). Loaded when
// the report opens, and again by its own controls. system-status.js owns the
// report window and only calls load().
let _data = null;
let _days = 7;
let _busy = false;
let _failed = false;
let _seq = 0;

const VENDORS = { claude: 'Claude', codex: 'Codex', gemini: 'Gemini', gemini_api: 'Gemini API',
                  anthropic_api: 'Claude API', openai: 'OpenAI API', qwen: 'Qwen' };
const vendor = (v) => VENDORS[v] || v;
const count = (n) => Number(n).toLocaleString();
const tokens = (n) => n == null ? 'unknown' : n >= 1e6 ? (n / 1e6).toFixed(2) + 'M' : n >= 1e3 ? (n / 1e3).toFixed(1) + 'k' : String(n);
const when = (iso) => !iso ? '' : new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
const hours = (min) => min >= 90 ? `${(min / 60).toFixed(1)} hours` : `${Math.round(min)} minutes`;
const STATUS = { ok: 'finished', failed: 'failed', running: 'running', stopped: 'stopped',
                 seen: 'started, end not seen', end_unknown: 'end not seen', not_started: 'did not start' };

function gapHTML(g) {
  const noEnd = g.runs_without_end
    ? ` ${g.runs_without_end} recorded run(s) in this time have no known end and may have used some of it.` : '';
  return `<div class="ubg-gap">
    <b>${esc(vendor(g.provider))}: ${g.unexplained_points} points of the weekly limit</b>
    <div>${esc(g.label)}.${noEnd}</div>
    <div class="ubg-when">${esc(when(g.started_at))} to ${esc(when(g.ended_at))}. Meter ${g.from_points}% to ${g.to_points}%. Clayrune recorded ${esc(hours(g.recorded_minutes))} of work in ${esc(hours(g.interval_minutes))}.</div>
  </div>`;
}

function groupName(g) {
  return esc(g.feature) + (g.wrapped ? '' : ' <span class="ubg-off" title="Clayrune saw this program start, but the code that started it does not report its end.">(start only)</span>');
}
const groupTokens = (g, n) => !g.uses_model ? 'none' : n == null ? 'unknown'
  : tokens(n) + (g.tokens_unknown ? ` <span class="ubg-off">+ ${count(g.tokens_unknown)} unknown</span>` : '');

function groupsHTML(groups) {
  if (!groups.length) return '<div class="ssp-empty">No background calls recorded in this time.</div>';
  return `<div class="ub-table-wrap"><table class="ub-table">
      <thead><tr><th>What</th><th>Engine</th><th>Calls</th><th>Read</th><th>Written</th><th>Failed</th><th>Last</th></tr></thead>
      <tbody>${groups.map(g => `<tr><td>${groupName(g)}</td><td>${esc(vendor(g.provider))}</td><td>${count(g.calls)}</td><td>${groupTokens(g, g.tokens_in)}</td><td>${groupTokens(g, g.tokens_out)}</td><td>${count(g.failed)}</td><td>${esc(when(g.last_at))}</td></tr>`).join('')}</tbody>
    </table></div>
    <div class="ub-cards">${groups.map(g => `<div class="ub-card">
        <div class="ub-card-label">${groupName(g)}</div>
        <div class="ub-card-row"><span>${esc(vendor(g.provider))}</span><span>${count(g.calls)} call(s)${g.failed ? `, ${count(g.failed)} failed` : ''}</span></div>
        <div class="ub-card-row"><span>Tokens read</span><span>${groupTokens(g, g.tokens_in)}</span></div>
        <div class="ub-card-row"><span>Tokens written</span><span>${groupTokens(g, g.tokens_out)}</span></div>
        <div class="ub-card-row"><span>Last</span><span>${esc(when(g.last_at))}</span></div>
      </div>`).join('')}</div>`;
}

function recentHTML(runs) {
  if (!runs.length) return '';
  return `<details class="ubg-recent"><summary>Latest ${runs.length} calls</summary>${runs.map(r => `
    <div class="ubg-gap"><b>${esc(r.feature)}</b> · ${esc(vendor(r.provider))}${r.model ? ' · ' + esc(r.model) : ''} · ${esc(STATUS[r.status] || r.status)}
      <div class="ubg-when">${esc(when(r.started_at))}${r.ended_at ? ' to ' + esc(when(r.ended_at)) : ''}${r.project_id ? ' · ' + esc(r.project_id) : ''}${r.cause ? ' · because of ' + esc(r.cause) : ''} · read ${tokens(r.tokens_in)}, written ${tokens(r.tokens_out)}</div>
    </div>`).join('')}</details>`;
}

function render() {
  const el = document.getElementById('usage-background-surface');
  if (!el) return;
  // A reload must not close the list the reader has open.
  const wasOpen = !!el.querySelector('.ubg-recent')?.open;
  const controls = `<div class="ub-controls">
      <select class="ub-select" id="ubg-days" aria-label="Time range">${[1, 7, 30, 90].map(d => `<option value="${d}" ${d === _days ? 'selected' : ''}>${d === 1 ? 'Last day' : `Last ${d} days`}</option>`).join('')}</select>
      <button class="ssp-refresh" id="ubg-refresh" ${_busy ? 'disabled' : ''}>${_busy ? 'Refreshing…' : 'Refresh'}</button>
    </div>`;
  const d = _data;
  const body = !d
    ? `<div class="ssp-empty">${_failed ? 'Background calls failed to load. Try again.' : 'Loading background calls…'}</div>`
    : `${_failed ? '<div class="ssp-hint-line">Last refresh failed. This is the previous result.</div>' : ''}
      ${window.UsageVendorDays?.html(d.vendor_days) || ''}
      <div class="ssp-section-head">Unexplained use</div>
      ${d.unexplained.length ? d.unexplained.map(gapHTML).join('') : '<div class="ssp-empty">No unexplained rise of the Claude or Codex weekly limit in this time.</div>'}
      <div class="ssp-hint-line">The weekly limit covers your whole account: other apps, devices and cloud tasks use it too. Rises under 3 points are not listed.</div>
      <div class="ssp-section-head">Background calls</div>
      ${groupsHTML(d.groups)}
      ${recentHTML(d.recent)}
      <div class="ssp-hint-line">${d.recorded_since ? `Recorded since ${esc(when(d.recorded_since))}.` : 'Nothing recorded yet.'} Chats you have open are in the breakdown above.</div>`;
  el.innerHTML = controls + body;
  const list = el.querySelector('.ubg-recent');
  if (list && wasOpen) list.open = true;
  el.querySelector('#ubg-days').onchange = (ev) => { _days = Number(ev.target.value); _data = null; load(); };
  el.querySelector('#ubg-refresh').onclick = () => load();
}

async function load() {
  const seq = ++_seq;
  _busy = true;
  // The report window is built right after this call returns.
  queueMicrotask(render);
  let data = null;
  try {
    const res = await fetch(API_BASE + '/api/system/usage/background?days=' + _days);
    if (res.ok) data = await res.json();
  } catch (e) { console.warn('[usage-background] load failed', e); }
  if (seq !== _seq) return;            // a newer selection is on its way
  _busy = false;
  _failed = !data;
  if (data) _data = data;
  render();
}

window.UsageBackground = { load };
