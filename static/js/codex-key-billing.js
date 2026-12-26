// ── Codex on an OpenAI API key: chat badge, usage block, settings card ───────
// docs/CODEX_KEY_BILLING_SPEC.md section 9. Data: GET /api/codex-key/status
// (mc/blueprints/codex_key_routes.py). The backend decides everything about
// spending; this file shows its answer and sends a person's choices.
//
// No key value ever reaches this page: the settings hold a vault entry's NAME.
// Changes that can lead to more spending go through humanProofFetch, the shared
// passcode prompt. The server checks again, so `passcodeFor` below only decides
// whether to ask before sending.
//
// Every figure is Clayrune's own count, so each place that shows one says so.
(function () {
  const URL_STATUS = '/api/codex-key/status';
  const COUNT_NOTE = "Every dollar figure is Clayrune's own count (tokens x price), not OpenAI's bill.";
  const NEAR_CAP = 0.8;
  const MAX_CAP = 10000;
  const MAX_RUNS = 10;
  const DEFAULTS = { enabled: false, cap_usd: 25, secret_name: '', max_runs: 2 };

  const el = (id) => document.getElementById(id);
  const usd = (n) => (n > 0 && n < 0.01 ? 'under $0.01' : '$' + Number(n || 0).toFixed(2));
  const when = (iso) => (iso ? new Date(iso).toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const sentence = (s) => { const t = String(s || '').trim().replace(/\.$/, ''); return t ? t[0].toUpperCase() + t.slice(1) + '.' : ''; };

  async function getStatus(sid) {
    const r = await fetch(API_BASE + URL_STATUS + (sid ? '?session_id=' + encodeURIComponent(sid) : ''));
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }

  // The spend of the window that is still open. A window that ended belongs to
  // the past, so nothing in it counts against today's cap.
  function spend(st) {
    const w = st.window && !st.window.ended ? st.window : null;
    const cap = st.settings ? st.settings.cap_usd : 0;
    const used = w ? w.spent_usd + w.live_usd : 0;
    const part = cap > 0 ? used / cap : (used > 0 ? 1 : 0);
    return { w, cap, used, part, tone: part >= 1 ? 'red' : part >= NEAR_CAP ? 'amber' : '' };
  }

  function stateText(st) {
    const { w, tone } = spend(st);
    const reset = w ? ` until ${when(w.resets_at)}` : '';
    switch (st.state) {
      case 'off': return { tone: '', text: 'Off. When the weekly allowance runs out, Codex waits for it to come back.' };
      case 'needs_setup': return { tone: 'amber', text: 'On, but no vault entry is chosen, so nothing can run on the key yet.' };
      case 'cap_reached': return { tone: 'red', text: `Cap reached. No new runs on the key${reset}, unless you raise the cap.` };
      case 'halted': return { tone: 'red', text: `Stopped: ${sentence(st.reason).replace(/^The /, 'the ')} Nothing runs on the key until you fix this and press Try again.` };
      case 'unreadable': return { tone: 'red', text: `Stopped: ${st.reason}. Nothing can run on the key.` };
      case 'not_applicable': return { tone: 'amber', text: sentence(st.reason) };
      default: return tone === 'amber'
        ? { tone, text: 'On, and close to the cap. When it is reached, runs on the key stop.' }
        : { tone: 'green', text: 'On. Codex uses your ChatGPT subscription first, and the key only after the weekly allowance runs out.' };
    }
  }

  // With an unreadable record the spend is unknown, and $0.00 would be a claim.
  const showSpend = (st) => !!st.settings && st.state !== 'unreadable' && !!(st.settings.enabled || st.window);

  function barHTML(st) {
    const { w, cap, used, part, tone } = spend(st);
    const pct = Math.min(100, Math.round(part * 100));
    return `<div class="ckb-spend" data-tone="${tone}">
      <div class="ckb-spend-line"><b>${usd(used)}</b> of ${usd(cap)} used${w ? '' : ' (no runs counted this week)'}</div>
      <div class="ckb-bar" role="progressbar" aria-label="Spent against the weekly cap" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><span style="width:${pct}%"></span></div>
      ${w ? `<div class="ckb-dim">${plural(w.runs, 'run', 'runs')} on the key. Resets ${esc(when(w.resets_at))}.</div>` : ''}
    </div>`;
  }

  // ── chat: badge in the header row, and a strip for the folded phone header ──
  // On a phone the header row is hidden by default (mobile-chat-header.css), so
  // the same words also sit on a thin line above the chat, shown only then.
  const chats = new Map();    // session id -> { cost, running, at, busy }
  const POLL_RUNNING_MS = 8000;
  const POLL_IDLE_MS = 60000;

  function chatHTML(sid) {
    const c = chats.get(sid);
    if (!c || (!c.running && c.cost === 0)) return '';      // never used the key
    const cost = c.cost == null ? 'cost unknown' : usd(c.cost);
    // An unknown cost is also unknown use: such a chat may never have run on the key.
    const used = !c.running && c.cost != null;
    const title = `${c.running ? 'This run is billed to your OpenAI API key. ' : used ? 'This chat has used your OpenAI API key. ' : ''}`
      + `${c.cost == null ? 'What this chat spent on the key is unknown, because the spend record is missing or damaged. See Settings > Agent Providers > Codex.' : `Total for this chat: ${cost}, by Clayrune's count, not OpenAI's bill.`}`;
    return `<span class="provider-badge codex-key-badge" data-running="${!!c.running}" title="${esc(title)}">OpenAI API key${used ? ' used' : ''} · ${cost}</span>`;
  }

  function chatSlot(kind, session, sid) {
    if (!sid || (session && session.provider) !== 'codex') return '';
    refreshChat(sid);
    return `<span class="ckb-${kind}" data-ckb-chat="${esc(sid)}">${chatHTML(sid)}</span>`;
  }

  function paintChat(sid) {
    const html = chatHTML(sid);
    let changed = false;
    document.querySelectorAll('[data-ckb-chat]').forEach((slot) => {
      if (slot.dataset.ckbChat !== sid || slot._ckbHtml === html) return;
      changed = changed || !slot.innerHTML !== !html;
      slot.innerHTML = html;
      slot._ckbHtml = html;
    });
    // A line appeared or went away: the thread's height is computed, not flexed.
    if (!changed || typeof window.sizeAgentChat !== 'function') return;
    const win = el('agent-output-' + sid)?.closest('.modal-window');
    if (win) window.sizeAgentChat(win, sid);
  }

  async function refreshChat(sid) {
    const c = chats.get(sid) || { cost: 0, running: false, at: 0, busy: false };
    const due = c.running || agentStatusCache[sid]?.status === 'running' ? POLL_RUNNING_MS : POLL_IDLE_MS;
    if (c.busy || Date.now() - c.at < due - 500) return;
    c.busy = true;
    chats.set(sid, c);
    try {
      const s = (await getStatus(sid)).session || {};
      c.cost = s.cost_usd === undefined ? 0 : s.cost_usd;
      c.running = !!s.running;
    } catch (e) { console.warn('[codex-key] chat cost not loaded', e); }
    c.busy = false;
    c.at = Date.now();
    paintChat(sid);
  }

  setInterval(() => {
    if (document.hidden) return;
    new Set([...document.querySelectorAll('[data-ckb-chat]')].map((s) => s.dataset.ckbChat)).forEach(refreshChat);
  }, POLL_RUNNING_MS);

  // ── Usage report block ─────────────────────────────────────────────────────
  let usage = null;
  let usageFailed = false;
  let usageBusy = false;

  function runsHTML(st) {
    const row = (name, cost, note) => `<div class="ckb-run"><span class="ckb-run-name">${esc(name)}</span><span class="ckb-run-cost">${cost}</span><span class="ckb-run-note">${esc(note)}</span></div>`;
    const live = st.running.map((r) => row(r.model, usd(r.live_usd) + ' so far', `Running since ${when(r.started_at)}`));
    const done = st.recent.map((r) => row(r.model, usd(r.usd),
      `${r.kind === 'oneshot' ? 'Background call' : 'Chat turn'}, ${when(r.settled_at)}${/^reserve/.test(r.how || '') ? '. Real cost unknown, so the amount set aside was counted' : ''}`));
    if (!live.length && !done.length) return '<div class="ssp-empty">No runs counted on the key yet.</div>';
    return live.join('') + (done.length
      ? `<details class="ckb-more"${live.length ? '' : ' open'}><summary>Last ${plural(done.length, 'finished run', 'finished runs')}</summary>${done.join('')}</details>` : '');
  }

  function paintUsage() {
    const box = el('usage-codex-key-surface');
    if (!box) return;
    const head = `<div class="ssp-section-head">Codex on your OpenAI API key</div>`;
    if (!usage) {
      box.innerHTML = head + `<div class="ssp-empty">${usageFailed ? 'Spending on the key could not be loaded. Refresh to try again.' : 'Loading…'}</div>`
        + (usageFailed ? refreshButton() : '');
      return;
    }
    const s = stateText(usage);
    const open = box.querySelector('.ckb-more')?.open;
    box.innerHTML = `${head}
      ${usageFailed ? '<div class="ssp-hint-line">Last refresh failed. This is the previous result.</div>' : ''}
      <div class="ckb-state" data-tone="${s.tone}">${esc(s.text)}</div>
      ${showSpend(usage) ? barHTML(usage) + runsHTML(usage) : ''}
      <div class="ssp-hint-line">${COUNT_NOTE} Change this in Settings &gt; Agent Providers &gt; Codex.</div>
      ${refreshButton()}`;
    if (open !== undefined && box.querySelector('.ckb-more')) box.querySelector('.ckb-more').open = open;
  }
  const refreshButton = () => `<button type="button" class="ssp-refresh" onclick="CodexKeyBilling.loadUsage()" ${usageBusy ? 'disabled' : ''}>${usageBusy ? 'Refreshing…' : 'Refresh'}</button>`;

  async function loadUsage() {
    if (usageBusy) return;
    usageBusy = true;
    queueMicrotask(paintUsage);       // the report window is built right after this call
    try { usage = await getStatus(); usageFailed = false; }
    catch (e) { usageFailed = true; console.warn('[codex-key] usage not loaded', e); }
    usageBusy = false;
    paintUsage();
  }

  // ── Settings > Agent Providers > Codex ─────────────────────────────────────
  let status = null;
  let vault = null;          // GET /api/secrets: names and flags only
  let edits = {};            // fields the person changed and has not saved
  let loadError = '';
  let loading = false;
  let loadedAt = 0;
  let busy = false;
  let message = null;        // { text, kind: ok | bad | pending }

  const saved = () => Object.assign({}, DEFAULTS, status && status.settings);
  const shown = () => Object.assign(saved(), edits);

  async function load() {
    if (loading) return;
    loading = true;
    try {
      const [st, sec] = await Promise.all([
        getStatus(),
        fetch(API_BASE + '/api/secrets').then((r) => (r.ok ? r.json() : null)).catch(() => null),
      ]);
      status = st; vault = sec; loadError = '';
    } catch (e) { loadError = (e && e.message) || 'could not load'; }
    loading = false;
    loadedAt = Date.now();
    repaint();
  }

  /** Only what differs from the stored settings. */
  function changes() {
    const was = saved(); const out = {};
    for (const k of Object.keys(edits)) if (edits[k] !== was[k]) out[k] = edits[k];
    return out;
  }

  function problem(c) {
    if ('cap_usd' in c && !(c.cap_usd !== null && c.cap_usd >= 0 && c.cap_usd <= MAX_CAP)) return `The weekly cap must be a number from 0 to ${MAX_CAP.toLocaleString()}.`;
    if ('max_runs' in c && !(Number.isInteger(c.max_runs) && c.max_runs >= 1 && c.max_runs <= MAX_RUNS)) return `Runs at once must be a whole number from 1 to ${MAX_RUNS}.`;
    return '';
  }

  /** What in this change needs the passcode, in words. Mirrors
      codex_key_budget.passcode_reasons; the server has the last word. */
  function passcodeFor(c) {
    if (!status.settings) return ['replace settings that cannot be read'];
    const was = saved(); const out = [];
    if (c.enabled) out.push('turn this on');
    if ('cap_usd' in c && c.cap_usd > was.cap_usd) out.push('raise the cap');
    if ('max_runs' in c && c.max_runs > was.max_runs) out.push('allow more runs at once');
    if ('secret_name' in c) out.push('change the vault entry');
    return out;
  }

  function vaultOptions(name) {
    const rows = ((vault && vault.secrets) || []).filter((s) => s.scope === 'global' && s.kind !== 'totp');
    const opts = [`<option value="">Choose an entry</option>`];
    for (const s of rows) {
      const note = s.readable === false ? ' (cannot be opened)' : s.allow_unattended === false ? ' (only for chats you start)' : '';
      opts.push(`<option value="${esc(s.name)}"${s.name === name ? ' selected' : ''}${s.readable === false ? ' disabled' : ''}>${esc(s.name)}${note}</option>`);
    }
    if (name && !rows.some((s) => s.name === name)) opts.push(`<option value="${esc(name)}" selected>${esc(name)} (${vault ? 'not in the vault' : 'vault list not loaded'})</option>`);
    return opts.join('');
  }

  function overshootHTML(runs) {
    const n = Number.isInteger(runs) && runs >= 1 && runs <= MAX_RUNS ? runs : saved().max_runs;
    const rows = Object.entries(status.models || {}).map(([m, r]) => [m, r.overshoot_per_run_usd]).sort((a, b) => b[1] - a[1]);
    if (!rows.length) return '';
    return `<div class="settings-label">How far spending can pass the cap</div>
      <div class="settings-hint">Clayrune learns what a request cost only when it finishes, so a running request can go past the cap. Worst case: <b>${usd(rows[0][1] * n)}</b> over, with ${plural(n, 'run', 'runs')} on ${esc(rows[0][0])}. Most runs stop much closer.</div>
      <details class="ckb-more"><summary>Worst case for each model</summary>
        <table class="ckb-table"><thead><tr><th>Model</th><th>1 run</th>${n > 1 ? `<th>${n} runs</th>` : ''}</tr></thead>
        <tbody>${rows.map(([m, v]) => `<tr><td>${esc(m)}</td><td>${usd(v)}</td>${n > 1 ? `<td>${usd(v * n)}</td>` : ''}</tr>`).join('')}</tbody></table>
        <div class="settings-hint">A model that is not in this list cannot run on the key, because Clayrune has no price for it.</div>
      </details>`;
  }

  // The spend record is missing or damaged, so nothing can run on the key until a
  // person starts a new one. That forgets this week's spend: said here, next to
  // the button, and again in the passcode prompt.
  const restartWarning = () => 'What Codex already spent on the key this week stops counting, so up to the full '
    + `${status.settings ? usd(status.settings.cap_usd) + ' ' : ''}cap can be spent again.`;

  function repairHTML(off) {
    if (!status.can_restart_count) return '';
    return `<div class="ckb-repair" id="ckb-repair">
        <div class="settings-label">Start a new spend count at $0.00</div>
        <div class="settings-hint">The record of what Codex spent on the key is missing or damaged. Nothing can run on the key without one. A damaged record is kept, not deleted.</div>
        <div class="ckb-repair-warn">${esc(restartWarning())}</div>
        <button type="button" class="btn-secondary" id="ckb-restart" ${off} onclick="CodexKeyBilling.restartCount()">Start a new count</button>
      </div>`;
  }

  function saveHint() {
    const c = changes();
    if (!Object.keys(c).length) return '';
    const bad = problem(c);
    if (bad) return bad;
    const why = passcodeFor(c);
    return why.length ? `Saving asks for your passcode, to ${why.join(' and ')}.` : 'Saving needs no passcode.';
  }

  function cardHTML() {
    if (loadError && !status) return `<div class="settings-hint">OpenAI API key billing could not be loaded (${esc(loadError)}). <button type="button" class="btn-secondary" onclick="CodexKeyBilling.reload()">Retry</button></div>`;
    if (!status) return '<div class="settings-hint">Loading OpenAI API key billing…</div>';
    const v = shown();
    const s = stateText(status);
    const off = busy ? 'disabled' : '';
    return `
      <div class="ckb-head">
        <div>
          <label class="ckb-title" for="ckb-enabled">Use an OpenAI API key when the weekly allowance runs out</label>
          <div class="settings-hint">Codex runs on your ChatGPT subscription. When its weekly allowance is used up, runs can continue on your own OpenAI API key, up to a cap you set. When the allowance comes back, so does the subscription.</div>
        </div>
        <input type="checkbox" class="settings-switch" id="ckb-enabled" ${saved().enabled ? 'checked' : ''} ${off} onchange="CodexKeyBilling.toggle(this)">
      </div>
      <div class="ckb-state" id="ckb-state" data-tone="${s.tone}" role="status">
        <span>${esc(s.text)}</span>
        ${status.state === 'halted' ? `<button type="button" class="btn-secondary" id="ckb-retry" ${off} onclick="CodexKeyBilling.retry()">Try again</button>` : ''}
      </div>
      ${repairHTML(off)}
      ${showSpend(status) ? barHTML(status) : ''}

      <div class="settings-row ckb-row">
        <div><label class="settings-label" for="ckb-secret">OpenAI API key</label>
          <div class="settings-hint">Which vault entry holds the key. Add one in Settings &gt; Secrets. The key itself is never shown here.${vault && vault.locked ? ' <b>The vault is locked. Unlock it in Settings &gt; Secrets.</b>' : ''}</div></div>
        <select class="settings-select" id="ckb-secret" ${off} onchange="CodexKeyBilling.edit('secret_name', this.value)">${vaultOptions(v.secret_name)}</select>
      </div>
      <div class="settings-row ckb-row">
        <div><label class="settings-label" for="ckb-cap">Weekly cap in dollars</label>
          <div class="settings-hint">The most to spend on the key before the weekly allowance resets. 0 means spend nothing.</div></div>
        <input type="number" class="settings-input" id="ckb-cap" min="0" max="${MAX_CAP}" step="1" inputmode="decimal" value="${v.cap_usd ?? ''}" ${off} oninput="CodexKeyBilling.edit('cap_usd', this.value)">
      </div>
      <div class="settings-row ckb-row">
        <div><label class="settings-label" for="ckb-runs">Most runs at once</label>
          <div class="settings-hint">How many Codex runs may use the key at the same time, 1 to ${MAX_RUNS}.</div></div>
        <input type="number" class="settings-input" id="ckb-runs" min="1" max="${MAX_RUNS}" step="1" inputmode="numeric" value="${v.max_runs ?? ''}" ${off} oninput="CodexKeyBilling.edit('max_runs', this.value)">
      </div>
      <div class="ckb-actions">
        <button type="button" class="btn-add" id="ckb-save" onclick="CodexKeyBilling.save()">Save</button>
        <span class="settings-hint" id="ckb-save-hint"></span>
      </div>
      <div class="ckb-msg" id="ckb-msg" role="status" data-kind="${message ? message.kind : ''}">${message ? esc(message.text) : ''}</div>

      <div class="ckb-block" id="ckb-overshoot">${overshootHTML(v.max_runs)}</div>
      <div class="ckb-block">
        <div class="settings-label">What is different on the key</div>
        <ul class="ckb-list settings-hint">
          <li>Runs use OpenAI's standard speed, never the faster and dearer one.</li>
          <li>Sub-agents, web search, image generation and ChatGPT connectors are off.</li>
        </ul>
        <div class="settings-hint">${COUNT_NOTE} Prices were read from OpenAI's page on ${esc(status.prices_read_on || '')}. For a hard limit, also set a budget in your OpenAI account.</div>
      </div>`;
  }

  function syncSave() {
    const btn = el('ckb-save');
    if (!btn) return;
    const c = changes();
    btn.disabled = busy || !Object.keys(c).length || !!problem(c);
    el('ckb-save-hint').textContent = saveHint();
  }

  function render() {
    if (Date.now() - loadedAt > 10000) setTimeout(load, 0);
    setTimeout(syncSave, 0);
    return `<div id="codex-key-card" class="ckb-card">${cardHTML()}</div>`;
  }

  function repaint() {
    const card = el('codex-key-card');
    if (!card) return;
    const focused = card.contains(document.activeElement) ? document.activeElement.id : '';
    const open = card.querySelector('.ckb-more')?.open;
    card.innerHTML = cardHTML();
    if (open && card.querySelector('.ckb-more')) card.querySelector('.ckb-more').open = true;
    if (focused && el(focused)) el(focused).focus();
    syncSave();
  }

  function edit(key, value) {
    edits[key] = key === 'secret_name' ? value : value.trim() === '' ? null : Number(value);
    message = null;
    if (el('ckb-msg')) el('ckb-msg').textContent = '';
    if (key === 'max_runs') {
      const more = el('ckb-overshoot').querySelector('.ckb-more')?.open;
      el('ckb-overshoot').innerHTML = overshootHTML(edits.max_runs);
      if (more) el('ckb-overshoot').querySelector('.ckb-more').open = true;
    }
    syncSave();
  }

  // One request, with the passcode prompt when it is needed. If this page's copy
  // of the settings was old and the server asks after all, prompt then.
  // -> null when the person cancelled.
  async function send(method, path, body, reasons, ask) {
    const opts = { method, body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } };
    const prompt = () => window.humanProofFetch(API_BASE + path, opts, {
      title: 'OpenAI API key billing',
      description: ask || (reasons.length ? `Enter your dashboard passcode to ${reasons.join(' and ')}.` : 'Enter your dashboard passcode to save this change.'),
      busyText: 'Saving…',
    });
    if (reasons.length) return prompt();
    const r = await fetch(API_BASE + path, opts);
    const out = { ok: r.ok, status: r.status, body: await r.json().catch(() => ({})) };
    return r.status === 403 && out.body.error === 'passcode_required' ? prompt() : out;
  }

  // `done` is what to say afterwards; without it the server's own message is shown.
  // `ask` replaces the prompt's text, `failed` the start of an error line.
  async function apply(method, path, body, reasons, done, { ask = '', failed = 'Not saved.' } = {}) {
    if (busy) return;
    busy = true; message = { text: reasons.length ? 'Waiting for your passcode…' : 'Saving…', kind: 'pending' };
    let stale = false;
    repaint();
    try {
      const res = await send(method, path, body, reasons, ask);
      if (res === null) message = { text: 'Cancelled. Nothing was changed.', kind: 'bad' };
      else if (!res.ok) {
        message = { text: `${failed} ${sentence(res.body.message || res.body.error || 'HTTP ' + res.status)}`, kind: 'bad' };
        stale = res.status === 409;      // things are not as this page shows them
      } else {
        status = res.body; loadedAt = Date.now();
        for (const k of Object.keys(body)) delete edits[k];
        message = { text: done || res.body.message || 'Done.', kind: 'ok' };
      }
    } catch (e) { message = { text: `${failed} ${sentence((e && e.message) || 'The server did not answer')}`, kind: 'bad' }; }
    busy = false;
    repaint();
    if (stale) await load();
    // The answer sits under Save, which can be a screen away from the button used.
    el('ckb-msg')?.scrollIntoView({ block: 'nearest' });
  }

  function save() {
    const c = changes();
    if (!Object.keys(c).length || problem(c)) return;
    apply('PUT', '/api/codex-key/settings', c, passcodeFor(c), 'Saved.');
  }

  // Off is one tap and never held up by another field. On takes the other
  // unsaved fields with it, so one passcode covers the whole setup.
  function toggle(box) {
    if (!box.checked) { apply('PUT', '/api/codex-key/settings', { enabled: false }, status.settings ? [] : passcodeFor({}), 'Turned off.'); return; }
    const c = Object.assign(changes(), { enabled: true });
    const stop = problem(c) || (shown().secret_name ? '' : 'Choose the vault entry that holds your OpenAI API key first.');
    if (stop) { message = { text: stop, kind: 'bad' }; repaint(); return; }
    apply('PUT', '/api/codex-key/settings', c, passcodeFor(c), 'Turned on.');
  }

  const retry = () => apply('POST', '/api/codex-key/retry', {}, ['let runs use the key again'], 'Cleared. The next run will try the key again.');

  const restartCount = () => apply('POST', '/api/codex-key/restart-count', {}, ['start a new count'], '', {
    ask: `${restartWarning()} Enter your dashboard passcode to start a new count.`,
    failed: 'No new count was started.',
  });

  window.CodexKeyBilling = {
    badge: (session, sid) => chatSlot('badge', session, sid),
    strip: (session, sid) => chatSlot('strip', session, sid),
    loadUsage, render, edit, save, toggle, retry, restartCount, reload: load,
  };
})();
