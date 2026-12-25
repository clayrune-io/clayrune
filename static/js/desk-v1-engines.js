// Desk v1 (MC-1019 = R1-W S9b) — generation engines on the page. Window-bridged
// module; the render price-confirmation helpers are imported separately.
//
// Three surfaces share this file because they share one server (mc/desk_engines.py)
// and one rule: nothing here ever holds a credential. The page only learns, per
// engine, whether it is connected (`connected.ready`); how to connect is the guided
// flow in desk-v1-guides.js (sign in, or paste a key step by step).
//
//   tileState / rowHTML / bindConnections   Connections' engines: a connected engine
//        (or one that needs signing in again) is a tile in the one grid, and the
//        Add service panel offers every other engine. Both show rowHTML: the
//        engine with its guided Connect, and the per-job limit the user sets for
//        it, in dollars or (Higgsfield sign-in) plan credits (human-only + the
//        retyped passcode: raising it loosens a spending gate).
//   mountVideoRender(host, {owner})     Studio's New video and the T5 director:
//        engine + model picker, the estimate BEFORE Render, Render (passcode),
//        job progress polled, the refusal reason when over a cap, the result.
//   mountImageGenerate(host, {...})     Studio's New image: prompt + engine +
//        model, estimate, Generate, the picture drawn from the library.
//
// Live only. Demo mode never reaches this file: the callers gate on
// `DeskV1Store.live()`, so the fixtures never spend and never claim to.
//
// Output is downloaded server-side into the Material library on `ready`; what the
// page paints is the library path the server answers with, never a vendor URL.
import { confirmationMatches, priceConfirmation, heldPriceConfirmation, renderStatusWord, dismissedPriceHold, dismissPriceHold } from './desk-v1-render-price.js';
import { coalesceVaultPrompts, watchEngineVault } from './desk-v1-engine-vault.js';
import { watchPaneEngine } from './desk-v1-engine-pane-watch.js';
import { ConnectionWords as W } from './desk-v1-connection-words.js';
import { ConnectionRemoval as Remove } from './desk-v1-connection-remove.js';
import { submissionHeld, renderNeedsPolling, recoveryActionHTML, bindRenderRecovery } from './desk-v1-render-recovery.js';
import { wireSceneRenderPanel, sceneResultNote } from './desk-v1-render-scenes.js';
import { freeQuote } from './desk-v1-free-quote.js';
import { pictureModels, panelRefusalText } from './desk-v1-render-refusal.js';
import { studioModels, discoveryNote, discoveryPrice, discoveryBlocksRender, readContract } from './desk-v1-model-discovery.js';
import { pickResolution, resolutionPickerHTML } from './desk-v1-engine-resolution.js';
import { modelMark, disabledReason, reasonHTML, startModel } from './desk-v1-engine-readiness.js';
import { renderPanelAccess } from './desk-v1-render-pick.js';
import { wireModelSuggestions, SUGGEST_ENGINE } from './desk-v1-model-suggestions.js';

(function () {
  function esc(s) { return window.esc ? window.esc(s) : String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
  function _api(method, url, body) { return window.DeskV1Store.api(method, url, body); }
  function _toast(msg) { if (window.DeskV1Kit && window.DeskV1Kit.toast) window.DeskV1Kit.toast(msg); }
  function _errorHTML(error) {
    const message = error && error.message ? error.message : typeof error === 'object' ? JSON.stringify(error) : error;
    const html = esc(message) + (window.VaultUnlockUI ? window.VaultUnlockUI.buttonHTML(error) : '');
    return window.VaultUnlockUI && window.VaultUnlockUI.locked(error) ? `<span data-eng-vault-message>${html}</span>` : html;
  }
  function _usd(n) { return n == null || isNaN(n) ? '—' : '$' + Number(n).toFixed(Number(n) < 1 ? 4 : 2).replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1'); }
  function _uid() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 8); }

  // A plan-credit engine (Higgsfield sign-in) is priced in credits, every other in dollars.
  function _credits(n) { return n == null || isNaN(n) ? '—' : Number(n).toFixed(2).replace(/\.?0+$/, '') + ' credits'; }
  function _isCredits(e) { return !!e && e.currency === 'credits'; }
  function _fmt(e, n) { return _isCredits(e) ? _credits(n) : _usd(n); }
  // The number a render is priced at, in the engine's own unit.
  function _amount(e, est) { return !est ? null : (_isCredits(e) ? est.credits : est.usd); }

  const POLL_MS = 3000;
  const RATIOS = ['16:9', '9:16', '1:1'];

  // A human-only POST: the dashboard passcode is retyped for each call. Resolves to
  // the parsed body; rejects with the SERVER's reason so the panel can show it.
  async function _humanPost(method, url, body, proof) {
    if (typeof window.humanProofFetch !== 'function') throw new Error('the passcode prompt is not available');
    const res = await window.humanProofFetch(url, { method, body: JSON.stringify(body || {}) }, proof);
    if (res === null) { const e = new Error('the dashboard passcode was not entered, so nothing was sent'); e.cancelled = true; throw e; }
    if (!res.ok) {
      const e = new Error((res.body && (res.body.error || res.body.message)) || `HTTP ${res.status}`);
      e.status = res.status; e.body = res.body;
      throw e;
    }
    return res.body;
  }

  let _engines = null;
  function list(projectId, opts) {
    if (_engines && !(opts && opts.force)) return Promise.resolve(_engines);
    const q = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
    return _api('GET', '/api/desk/engines' + q).then((b) => { _engines = (b && b.engines) || []; return _engines; });
  }

  // ── Connections ──────────────────────────────────────────────────────────
  // One card per service. Higgsfield has two routes: signing in (the default; it
  // spends the plan's credits) and an API key (Advanced; it spends dollars).
  const _openGuides = new Set();      // engine ids whose guide is expanded; survives a repaint

  function _stateWord(e) {
    const c = e.connected || {};
    if (c.state === 'needs_signin') return { key: 'reauth', word: W.status.signin };
    if (c.state === 'connection_unreadable') return { key: 'reauth', word: W.status.broken };
    if (c.state === 'vault_locked') return { key: 'locked', word: W.status.broken };   // the sign-in is saved; unlock, do not sign in again
    if (c.ready) return window.DeskV1ConnectSavedCheck?.readiness(e.id) || W.state('ready');
    return { key: 'off', word: W.status.unchecked };
  }

  function _limitHTML(e) {
    const credits = _isCredits(e);
    const lim = credits ? e.job_limit_credits : e.job_limit_usd;
    return `<div class="desk-v1-engine-limit">
          <label>${credits ? 'Most one job may spend (credits)' : 'Most one job may spend (USD)'}
            <input type="number" min="0" step="${credits ? '1' : '0.5'}" class="desk-v1-sb-edit-input" data-engine-limit-input
              value="${lim == null ? '' : esc(lim)}" placeholder="not set" aria-label="Per-job limit in ${credits ? 'credits' : 'USD'} for ${esc(e.label)}">
          </label>
          <button type="button" class="btn-secondary" data-engine-limit-save>${W.buttons.saveLimit}</button>
          <span class="desk-v1-engine-limit-note" data-engine-limit-note>${lim == null
            ? 'Not set: a Studio render is refused until you set one (nothing else caps it).'
            : `A render over ${_fmt(e, lim)} is refused before anything is sent.`}</span>
        </div>`;
  }

  function _engineRowHTML(e) {
    const c = e.connected || {};
    const st = _stateWord(e);
    const kinds = kindsOf(e);
    const oauth = e.auth && e.auth.kind === 'oauth';
    const guide = window.DeskV1Guides && window.DeskV1Guides.keyGuideFor(e.id);
    const open = _openGuides.has(e.id);
    let action = '';
    if (st.key === 'locked') {
      action = '<button type="button" class="desk-v1-conn-btn" data-engine-unlock>Unlock the vault</button>';
    } else if (oauth) {
      action = c.ready
        ? `<button type="button" class="desk-v1-conn-btn desk-v1-conn-btn-inline" data-engine-signin>${W.buttons.signin}</button>`
        : `<button type="button" class="desk-v1-conn-btn" data-engine-signin>${st.key === 'reauth' ? W.buttons.signin : 'Sign in with Higgsfield'}</button>`;
    } else if (guide) {
      action = `<button type="button" class="desk-v1-conn-btn${c.ready ? ' desk-v1-conn-btn-inline' : ''}" data-engine-guide aria-expanded="${open}">${open ? 'Hide steps' : (c.ready ? 'Replace key' : 'Connect')}</button>`;
    }
    return `<div class="desk-v1-conn-row desk-v1-engine-row" data-conn-engine="${esc(e.id)}" data-currency="${_isCredits(e) ? 'credits' : 'usd'}">
      <div class="desk-v1-conn-main">
        <strong>${esc(e.label)}</strong> <span class="desk-v1-conn-kind">${esc(kinds)}</span>
        <div class="desk-v1-conn-status" data-engine-status data-ready="${c.ready ? 'true' : 'false'}" data-state="${st.key}">
          ${esc(st.word)}
        </div>
        ${st.key === 'locked' ? `<div class="desk-v1-rules-hint" data-engine-locked-note>${esc(c.reason || '')}</div>` : oauth ? `<div class="desk-v1-rules-hint">${c.ready ? 'Signed in. Renders use the credits in your Higgsfield plan.' : 'Uses the credits in your Higgsfield plan. Nothing is charged in dollars.'}</div>` : ''}
        <div class="desk-v1-guide-status" data-guide-status role="status"></div>
        ${e.advanced && e.group === 'higgsfield' ? '<div class="desk-v1-rules-hint">An API key is billed in dollars on your Higgsfield developer account, not from your plan credits.</div>' : ''}
        ${_limitHTML(e)}
        ${guide && open ? window.DeskV1Guides.keyGuideHTML(e.id, !!c.ready) : ''}
      </div>
      <div class="desk-v1-conn-actions">${action}${tileState(e) ? Remove.html(e.label) : ''}</div>
    </div>`;
  }

  // The tile an engine gets, or null: only an engine that is connected, or that was
  // connected and needs signing in again, is on the grid. Every other engine is
  // offered by the Add service panel, not shown as an unconnected placeholder.
  function tileState(e) {
    const st = _stateWord(e);
    return st.key === 'off' && !e.connected?.ready ? null : st;
  }

  function kindsOf(e) { return Array.from(new Set((e.models || []).map((m) => m.kind))).join(' + '); }

  // One engine's whole connect card: status, the guided Connect, the limit.
  function rowHTML(e) { return _engineRowHTML(e); }

  function bindConnections(el, engines, repaint) {
    const G = window.DeskV1Guides;
    (engines || []).forEach((e) => {
      const row = el.querySelector(`[data-conn-engine="${CSS.escape(e.id)}"]`);
      if (!row) return;
      Remove.bind(row, {name:e.label, key:`engine:${e.id}`, url:`/api/desk/engines/${encodeURIComponent(e.id)}/connection`, passcode:true,
        onRemoved:async () => { e.connected = {ready:false,state:'disconnected'}; window.DeskV1ConnTiles.select(null); repaint(); }});
      const note = row.querySelector('[data-engine-limit-note]');
      const status = row.querySelector('[data-guide-status]');
      const reload = () => list(null, { force: true }).then(() => repaint()).catch(() => repaint());
      const gateAt = row.querySelector('.desk-v1-conn-main');
      if (gateAt && window.DeskV1VaultGate && (e.auth && e.auth.kind === 'oauth' || (G && G.keyGuideFor(e.id)) || _stateWord(e).key === 'locked')) window.DeskV1VaultGate.attach(gateAt, _stateWord(e).key === 'locked' ? { onUnlocked: reload } : undefined);   // a sign-in or a pasted key ends in a vault write; after an unlock the card re-reads and is ready, no new sign-in
      const unlock = row.querySelector('[data-engine-unlock]');
      if (unlock) unlock.onclick = async () => {
        window.addEventListener('vault-unlocked', reload, { once: true });   // re-read the card once the popup unlocks, as the inline gate did
        window.openVaultUnlock();
      };
      const signin = row.querySelector('[data-engine-signin]');
      if (signin) signin.onclick = async () => {
        signin.disabled = true;
        const out = await G.signIn(e.auth.service, { say: (t) => { status.textContent = t; status.dataset.state = 'pending'; }, alive: () => row.isConnected });
        if (!row.isConnected) return;
        if (out.ok) { _toast('Higgsfield is connected'); reload(); return; }
        status.textContent = out.message || ''; status.dataset.state = 'bad';
        if (out.code === 'vault_locked' && gateAt && window.DeskV1VaultGate) window.DeskV1VaultGate.attach(gateAt);
        signin.disabled = false;
      };
      const gbtn = row.querySelector('[data-engine-guide]');
      if (gbtn) gbtn.onclick = () => { if (_openGuides.has(e.id)) _openGuides.delete(e.id); else _openGuides.add(e.id); repaint(); };
      if (G && G.keyGuideFor(e.id) && _openGuides.has(e.id)) {
        // A saved key flips the card to ready in place (the guide stays open for the test).
        G.bindKeyGuide(row, e.id, { onSaved: () => list(null, { force: true }).then((fresh) => {
          Object.assign(e, fresh.find((x) => x.id === e.id) || {});
          const s = row.querySelector('[data-engine-status]');
          if (s) { s.textContent = (e.connected && e.connected.ready) ? W.status.ready : W.status.unchecked; s.dataset.ready = String(!!(e.connected && e.connected.ready)); s.dataset.state = (e.connected && e.connected.ready) ? 'ok' : 'off'; }
        }).catch(() => {}) });
      }
      const save = row.querySelector('[data-engine-limit-save]');
      save.onclick = async () => {
        const raw = row.querySelector('[data-engine-limit-input]').value.trim();
        const val = raw === '' ? null : Number(raw);
        if (val !== null && !(val > 0)) { note.textContent = 'Enter an amount above 0, or leave it empty to clear the limit.'; return; }
        save.disabled = true;
        try {
          const out = await _humanPost('PUT', `/api/desk/engines/${encodeURIComponent(e.id)}/limit`, { job_limit_usd: val }, {
            title: val == null ? 'Clear the per-job limit' : 'Set the per-job limit',
            description: `Re-enter your dashboard passcode to ${val == null ? 'clear' : 'set'} the per-job limit for ${e.label}${val == null ? '' : ' to ' + _fmt(e, val)}. Renders over it are refused before anything is sent.`,
          });
          const now = _isCredits(e) ? out.job_limit_credits : out.job_limit_usd;
          if (_isCredits(e)) e.job_limit_credits = now; else e.job_limit_usd = now;
          _toast(now == null ? `Cleared the ${e.label} limit` : `${e.label}: renders over ${_fmt(e, now)} are refused`);
          repaint();
        } catch (err) {
          note.textContent = err && err.message ? err.message : String(err);
          save.disabled = false;
        }
      };
    });
  }

  // ── shared panel state, kept per owner so a repaint of the host keeps the pick ─
  const _panels = new Map();

  function _pick(engines, kind, st) {
    const usable = engines.filter((e) => (e.models || []).some((m) => m.kind === kind));
    if (!usable.length) return { usable, engine: null, model: null };
    const engine = usable.find((e) => e.id === st.engineId) || usable.find((e) => e.connected && e.connected.ready) || usable[0];
    st.engineId = engine.id;
    const models = engine.models.filter((m) => m.kind === kind);
    const model = startModel(models, st.modelId);
    st.modelId = model.model_id;
    if (kind === 'image') st.resolution = pickResolution(model, st.resolution);
    return { usable, engine, model, models };
  }

  function _pickersHTML(p, st, kind) {
    const ratios = RATIOS;
    return `<div class="desk-v1-engine-pickers">
      <label>Engine <select class="desk-v1-cap-select" data-eng-engine>${p.usable.map((e) =>
        `<option value="${esc(e.id)}"${e.id === p.engine.id ? ' selected' : ''}>${esc(e.label)}${e.connected && e.connected.ready ? '' : ' (not connected)'}</option>`).join('')}</select></label>
      <label>Model <select class="desk-v1-cap-select" data-eng-model>${p.models.map((m) =>
        `<option value="${esc(m.model_id)}"${m.model_id === p.model.model_id ? ' selected' : ''}>${esc(m.label)}${m.status === 'preview' ? ' · preview' : ''}${esc(modelMark(m))}</option>`).join('')}</select></label>
      <label>Shape <select class="desk-v1-cap-select" data-eng-ratio>${ratios.map((r) =>
        `<option value="${esc(r)}"${r === st.ratio ? ' selected' : ''}>${esc(r)}</option>`).join('')}</select></label>
      ${kind === 'image' ? resolutionPickerHTML(p.model, st.resolution, esc) : ''}
    </div>${discoveryNote(p.engine, esc)}`;
  }

  // The picture strip on New image: library pictures to start from or refer to. A
  // model that takes none says so, and keeps whatever was picked (switching back
  // brings it back); the server refuses a request that has more than a model takes.
  function _refsOpts(p, st, onChange) {
    const max = ((p.model && p.model.inputs) || {}).reference_images_max || 0;
    st.refsMax = max;
    return {
      head: 'Start or reference pictures (optional)',
      hint: max ? `The engine starts from these or uses them as reference. This model takes up to ${max}.` : '',
      max,
      blocked: max ? '' : `${p.model.label} takes no start or reference picture. Choose another model to use one.`,
      attr: 'data-eng-refs', onChange,
    };
  }
  function _refsHTML(p, st) {
    return window.DeskV1LibraryRefs ? window.DeskV1LibraryRefs.html(st.refs, _refsOpts(p, st)) : '';
  }

  function _estimateHTML(st, eng, modelName) {
    if (st.estimating) return '<div class="desk-v1-engine-est" data-eng-estimate data-state="pricing">Pricing this render…</div>';
    if (st.estimateError) return `<div class="desk-v1-engine-est" data-eng-estimate data-state="refused"><span data-eng-reason>${panelRefusalText(st.estimateError, modelName) ? esc(panelRefusalText(st.estimateError, modelName)) : _errorHTML(st.estimateError)}</span></div>`;
    const e = st.estimate;
    if (!e) return '<div class="desk-v1-engine-est" data-eng-estimate data-state="none"></div>';
    if (e.price_unknown) return `<div class="desk-v1-engine-est" data-eng-estimate data-state="unknown">${esc(e.note || 'Price unknown.')}</div>`;
    const lines = [];
    if (e.estimate && e.estimate.note) lines.push(e.estimate.note);
    if (e.plan) lines.push(`${e.plan.clips} clip${e.plan.clips === 1 ? '' : 's'}${e.plan.crop ? ', then cropped to 1:1' : ''}${e.plan.clips > 1 && !e.plan.crop ? ', then joined' : ''}`);
    if (_isCredits(eng) ? e.job_limit_credits != null : e.job_limit_usd != null) lines.push(`limit ${_fmt(eng, _isCredits(eng) ? e.job_limit_credits : e.job_limit_usd)} per job`);
    if (e.estimate && e.estimate.adjustments) {
      Object.keys(e.estimate.adjustments).forEach((k) => lines.push(`${eng ? eng.label : 'The engine'} changed ${k}: ${typeof e.estimate.adjustments[k] === 'object' ? JSON.stringify(e.estimate.adjustments[k]) : e.estimate.adjustments[k]}`));
    }
    if (e.budget) lines.push(`campaign budget left ${_usd(e.budget.remaining)}`);
    if (e.plan && e.plan.needs_ffmpeg && e.plan.ffmpeg_available === false) lines.push('ffmpeg is not installed on this machine: the clips are made and kept, and the render is held until you install it');
    return `<div class="desk-v1-engine-est" data-eng-estimate data-state="${e.refusal ? 'refused' : 'ok'}">
      <div>Estimate <strong data-eng-usd>${esc(_fmt(eng, _amount(eng, e.estimate)))}</strong>${e.estimate && e.estimate.approximate ? ' (approximate)' : ''}</div>
      ${lines.length ? `<div class="desk-v1-engine-est-detail">${esc(lines.join(' · '))}</div>` : ''}
      ${e.estimate && e.estimate.changes ? `<div class="desk-v1-engine-est-detail" data-eng-changes>${e.estimate.changes.map((c) => `<div>${esc(c)}</div>`).join('')}</div>` : ''}
      ${e.refusal ? `<div class="desk-v1-engine-refusal" data-eng-reason>${_errorHTML(e.refusal)}</div>` : ''}
    </div>`;
  }

  // ── Video: render a storyboard ───────────────────────────────────────────
  function _renderResultHTML(r) {
    if (!r) return '';
    const word = renderStatusWord(r);
    const p = r.progress || { ready: 0, total: 0 };
    const bits = [`<div data-eng-render-status data-status="${esc(r.status)}">${r.status === 'rendering' || r.status === 'queued' ? '⟳ ' : ''}${esc(word)} · ${p.ready}/${p.total} clips${r.cost_credits ? ` · ${esc(_credits(r.cost_credits))} spent` : (r.cost_usd ? ` · ${esc(_usd(r.cost_usd))} spent` : '')}</div>`];
    bits.push(sceneResultNote(r));
    if (r.hold) bits.push(`<div class="desk-v1-engine-refusal" data-eng-hold>${_errorHTML(r.hold)}</div>`);
    if (r.failure) bits.push(`<div class="desk-v1-engine-refusal" data-eng-failure>${_errorHTML(r.failure)}</div>`);
    (r.scenes || []).filter((s) => s.failure).forEach((s) => bits.push(`<div class="desk-v1-engine-refusal">Scene “${esc(s.label)}”: ${esc(typeof s.failure === 'string' ? s.failure : (s.failure.message || ''))}</div>`));
    const outs = (r.outputs && r.outputs.length ? r.outputs : (r.status === 'held'
      || (r.failure || {}).kind === 'submission_acknowledged' ? r.clips : [])) || [];
    if (outs.length) {
      bits.push(`<ul class="desk-v1-engine-outputs" data-eng-outputs>${outs.map((o) =>
        `<li data-eng-output data-path="${esc(o.path)}">${_playerHTML(o)}${esc(String(o.path).split('/').pop())}${o.duration_sec ? ` · ${esc(o.duration_sec)}s` : ''}<span class="desk-v1-engine-saved"> · saved to the Material library${o.attached_to ? ' and attached' : ''}</span></li>`).join('')}</ul>`);
    }
    return `<div class="desk-v1-engine-result" data-eng-render>${bits.join('')}</div>`;
  }

  // Watch a finished video where it was rendered, streamed like the library viewer does.
  function _playerHTML(o) {
    if (!o.local_path || !/^video\//.test(o.mime || '')) return '';
    const src = '/api/serve-file?inline=1&path=' + encodeURIComponent(o.local_path);
    return `<video class="desk-v1-engine-video" data-eng-video src="${esc(src)}" controls playsinline preload="metadata"></video>`;
  }

  const _TERMINAL = ['ready', 'held', 'failed'];

  function mountVideoRender(host, opts) {
    const owner = opts.owner;
    const key = `v:${owner.kind}:${owner.id}`;
    const st = _panels.get(key) || { ratio: '16:9', render: null, estimate: null };
    if (!st.dismissedHold) st.dismissedHold = dismissedPriceHold(key);
    _panels.set(key, st);
    const mine = Symbol('mount');
    st.mount = mine;
    const alive = () => st.mount === mine && host.isConnected;
    let currentEngines = null;
    let sceneControls = null;
    let suggestions = null;
    st.access = renderPanelAccess(st, host, () => currentEngines);

    const paint = (engines) => {
      if (!alive()) return;
      engines = currentEngines || engines;
      const p = _pick(engines, 'video', st);
      if (!p.engine) { host.innerHTML = '<div class="desk-v1-engine-panel" data-eng-panel><div class="desk-v1-stub-empty">No video engines are available.</div></div>'; return; }
      const running = st.render && !_TERMINAL.includes(st.render.status);
      const busy = running || st.submitting || st.scenesSubmitting;
      const conn = p.engine.connected || {};
      const canRender = conn.ready && !discoveryBlocksRender(p) && !busy && !submissionHeld(st.render) && !st.acknowledging && !st.estimating && st.estimate && st.estimate.estimate && !st.estimate.refusal && !st.estimateError;
      host.innerHTML = `<div class="desk-v1-engine-panel" data-eng-panel data-kind="video">
        <div class="desk-v1-engine-head">Render with an engine</div>
        ${_pickersHTML(p, st, 'video')}
        ${conn.ready ? '' : `<div class="desk-v1-engine-refusal" data-eng-not-connected>${window.VaultUnlockUI && window.VaultUnlockUI.locked(conn) ? _errorHTML({ ...conn, message: conn.reason || 'Your vault is locked.' }) : esc(p.engine.label) + ' is not connected yet. Open Connections in the Desk header to set it up.'}</div>`}
        ${_estimateHTML(st, p.engine, p.model.label)}
        ${st.error ? `<div class="desk-v1-engine-refusal" data-eng-error>${_errorHTML(st.error)}</div>` : ''}
        ${reasonHTML(canRender ? null : disabledReason(p, { busy: busy || submissionHeld(st.render) || st.acknowledging,
          estimating: st.estimating, estimate: st.estimate, estimateError: st.estimateError }), esc)}
        <div class="desk-v1-engine-actions">
          <button type="button" class="btn-add" data-eng-render-btn${canRender ? '' : ' disabled'}>${busy ? 'Rendering…' : 'Render'}${st.estimate && st.estimate.estimate && !busy ? ` · ${esc(_fmt(p.engine, _amount(p.engine, st.estimate.estimate)))}` : ''}</button>
          <button type="button" class="btn-secondary" data-eng-reprice${busy || st.estimating ? ' disabled' : ''}>Price again</button>
        </div>
        ${_renderResultHTML(st.render)}
        ${recoveryActionHTML(st.render, st.acknowledging)}
      </div>`;
      coalesceVaultPrompts(host);
      host.querySelector('[data-eng-engine]').onchange = (ev) => { st.engineId = ev.target.value; st.modelId = null; st.estimate = null; paint(engines); estimate(engines); };
      host.querySelector('[data-eng-model]').onchange = (ev) => { st.modelId = ev.target.value; st.estimate = null; paint(engines); estimate(engines); };
      host.querySelector('[data-eng-ratio]').onchange = (ev) => { st.ratio = ev.target.value; st.estimate = null; paint(engines); estimate(engines); };
      host.querySelector('[data-eng-reprice]').onclick = () => estimate(engines);
      host.querySelector('[data-eng-render-btn]').onclick = () => submit(engines);
      bindRenderRecovery(host, { state: st, api: _api, alive, paint: () => paint(engines),
        estimate: () => estimate(engines), poll: () => poll(engines) });
      if (sceneControls) sceneControls.sync();
      suggestions?.sync();
    };

    const body = (extra) => Object.assign({ owner, engine_id: st.engineId, model_id: st.modelId, aspect_ratio: st.ratio, project_id: opts.projectId || undefined }, extra || {});

    let _timer = null;
    const adoptHeldPrice = (fresh) => {
      if (!st.render || st.dismissedHold === st.render.render_id) return;
      const confirmation = heldPriceConfirmation(st.render, body(), fresh);
      if (confirmation) {
        st.priceConfirmation = confirmation;
        st.estimate = confirmation.quote;
        st.error = null; // The held record paints the explanation once.
      }
    };

    const estimate = (engines, restoreHeld = false) => {
      if (sceneControls && !restoreHeld) sceneControls.refresh();
      clearTimeout(_timer);
      const seq = (st.seq = (st.seq || 0) + 1);
      st.priceConfirmation = null;
      if (!restoreHeld && st.render) {
        st.dismissedHold = st.render.render_id;
        dismissPriceHold(key, st.dismissedHold);
      }
      st.estimating = true; st.estimateError = null; st.error = null;
      _timer = setTimeout(async () => {
        try {
          await readContract(_api, _pick(currentEngines || engines, 'video', st), opts.projectId);
          if (st.seq !== seq || !alive()) return;
          const out = await discoveryPrice(_api, _pick(currentEngines || engines, 'video', st), body(), 'video')
            || await freeQuote(_api, body());
          if (st.seq !== seq || !alive()) return;
          st.estimate = out; st.estimateError = null;
          st.priceBase = out;
          if (restoreHeld) adoptHeldPrice(out);
        } catch (e) {
          if (st.seq !== seq || !alive()) return;
          st.estimate = null; st.estimateError = e;
        }
        st.estimating = false;
        paint(engines);
      }, 150);
      paint(engines);
    };

    watchEngineVault(host, { alive, state: st, paint, estimate,
      clearTimer: () => clearTimeout(_timer), getEngines: () => currentEngines,
      loadEngines: () => list(opts.projectId, { force: true }).then(es => studioModels(_api, es, 'video', opts.projectId)),
      setEngines: (engines) => { currentEngines = engines; _pick(engines, 'video', st); },
    });

    let pollTimer = null;
    const poll = (engines) => {
      clearTimeout(pollTimer);
      if (!renderNeedsPolling(st.render) || st.acknowledging) return;
      const id = st.render.render_id;
      pollTimer = setTimeout(async () => {
        if (!alive() || !st.render || st.render.render_id !== id || st.acknowledging) return;
        const seq = st.renderReadSeq || 0;
        try {
          const out = await _api('GET', `/api/desk/engines/renders/${encodeURIComponent(id)}`);
          if (!alive() || !st.render || st.render.render_id !== id || seq !== (st.renderReadSeq || 0)) return;
          st.render = out.render;
          adoptHeldPrice(st.priceBase);
          if (typeof opts.onChange === 'function') opts.onChange(st.render);
        } catch (e) {
          if (!alive() || !st.render || st.render.render_id !== id || seq !== (st.renderReadSeq || 0)) return;
          st.error = `Could not read the render's progress: ${e && e.message ? e.message : e}`;
        }
        paint(engines);
        poll(engines);
      }, POLL_MS);
    };

    const submit = async (engines) => {
      if (opts.canSubmit && !opts.canSubmit()) return;
      const p = _pick(engines, 'video', st);
      const usd = st.estimate && st.estimate.estimate ? _amount(p.engine, st.estimate.estimate) : null;
      let fresh = null;
      st.submitting = true; st.error = null; paint(engines);
      try {
        // The scenes may have changed since the price on screen was worked out:
        // price them again, and if the number moved, show it and stop. The user
        // approves a price they have seen.
        fresh = await freeQuote(_api, body());
        const confirmed = confirmationMatches(st.priceConfirmation, body(), fresh);
        const quote = confirmed ? st.priceConfirmation.quote : fresh;
        if (!confirmed) st.priceConfirmation = null;
        const now = quote.estimate ? _amount(p.engine, quote.estimate) : null;
        st.estimate = quote;
        if (fresh.refusal) throw new Error(fresh.refusal.message);
        if (now !== usd) {
          st.submitting = false;
          st.error = `The price changed to ${_fmt(p.engine, now)} because the storyboard changed. Check it, then press Render again.`;
          paint(engines);
          return;
        }
        const changed = quote.estimate && quote.estimate.changes ? ` ${quote.estimate.changes.join('. ')}.` : '';
        const out = await _humanPost('POST', '/api/desk/engines/renders', body({ idempotency_key: _uid(), shown_total: usd }), {
          title: 'Render this video',
          description: quote.estimate && quote.estimate.picture_pending
            ? `Re-enter your dashboard passcode to render this storyboard with ${p.engine.label} (${p.model.label}). The text-only estimate is ${_fmt(p.engine, usd)}. Your pictures are uploaded and priced after you approve Render; a higher full price is shown for you to accept with another Render click before generation. Your configured limit still applies. The clips are saved to your Material library.${changed}`
            : `Re-enter your dashboard passcode to render this storyboard with ${p.engine.label} (${p.model.label}). It spends about ${_fmt(p.engine, usd)} of ${_isCredits(p.engine) ? 'the credits in your plan' : 'your account'} with them, and the clips are saved to your Material library.${changed}`,
        });
        st.render = out.render;
        st.priceBase = fresh;
        st.dismissedHold = null;
        dismissPriceHold(key, null);
        st.priceConfirmation = null;
        adoptHeldPrice(fresh);
        opts.onChange?.(st.render);
        _toast(st.render.status === 'held' ? 'Render held' : 'Render started');
      } catch (e) {
        const confirmation = priceConfirmation(e, body(), fresh);
        if (confirmation) { st.priceConfirmation = confirmation; st.estimate = confirmation.quote; }
        st.error = e;
      }
      st.submitting = false;
      paint(engines);
      poll(engines);
    };

    host.innerHTML = '<div class="desk-v1-engine-panel" data-eng-panel><div class="desk-v1-stub-empty">Loading engines…</div></div>';
    list(opts.projectId).then(es => studioModels(_api, es, 'video', opts.projectId)).then(async (engines) => {
      if (!alive()) return;
      // What this owner last rendered survives a reload: show it (and keep polling a running one).
      if (!st.render && !st.loadedRender) {
        st.loadedRender = true;
        try {
          const b = await _api('GET', `/api/desk/engines/renders?owner_kind=${encodeURIComponent(owner.kind)}&owner_id=${encodeURIComponent(owner.id)}`);
          if (b && b.render) {
            st.render = b.render;
            st.engineId = b.render.engine_id; st.modelId = b.render.model_id; st.ratio = b.render.aspect_ratio;
          }
        } catch (e) { st.error = `Could not read the earlier render: ${e && e.message ? e.message : e}`; }
      }
      if (!alive()) return;
      _pick(engines, 'video', st);
      if (st.render) opts.onChange?.(st.render);
      currentEngines = engines;
      sceneControls = wireSceneRenderPanel(host, { root: opts.sceneRoot, state: st.sceneState ||= {}, alive,
        request: (scene_ids) => body({ scene_ids }), getRender: () => st.render,
        busy: () => !!(st.submitting || st.acknowledging || submissionHeld(st.render)
          || st.render && !_TERMINAL.includes(st.render.status)
          || !(_pick(currentEngines, 'video', st).engine?.connected?.ready)
          || discoveryBlocksRender(_pick(currentEngines, 'video', st))),
        // Why the scene buttons are off, in words: a silent disabled button is a bug.
        blocked: () => {
          if (st.render && !_TERMINAL.includes(st.render.status)) return 'A render is already running. Scene renders turn on when it finishes.';
          if (submissionHeld(st.render) || st.acknowledging) return 'The last render needs attention in the panel above before another can start.';
          const why = disabledReason(_pick(currentEngines, 'video', st), { busy: false });
          return why && ['not_connected', 'not_renderable', 'no_price'].includes(why.code) ? why.text : null;
        },
        model: () => _pick(currentEngines, 'video', st).model?.label,
        alternatives: () => pictureModels(currentEngines, st),
        switchModel: (engineId, modelId) => {
          st.engineId = engineId; st.modelId = modelId; st.estimate = null; paint(currentEngines); estimate(currentEngines);
        },
        onBusy: (on) => { st.scenesSubmitting = on; paint(currentEngines); },
        onRender: (render) => { st.render = render; if (opts.onChange) opts.onChange(render); paint(currentEngines); poll(currentEngines); },
      });
      const suggested = () => currentEngines.find((e) => e.id === SUGGEST_ENGINE);
      suggestions = wireModelSuggestions(host, { state: st.suggestState ||= {}, owner, projectId: opts.projectId, root: opts.sceneRoot, api: _api,
        ready: () => !!suggested()?.connected?.ready, ratio: () => st.ratio, selected: () => st.sceneState?.selected,
        picked: () => (st.engineId === SUGGEST_ENGINE ? st.modelId : null),
        pick: (modelId) => {
          if (!(suggested()?.models || []).some((m) => m.model_id === modelId)) return false;
          st.engineId = SUGGEST_ENGINE; st.modelId = modelId; st.estimate = null; paint(currentEngines); estimate(currentEngines);
          return true;
        } });
      host.__engRefresh = () => { if (alive()) { st.estimate = null; estimate(currentEngines); } };
      paint(engines);
      poll(engines);
      estimate(engines, true);
    }).catch((e) => {
      if (alive()) host.innerHTML = `<div class="desk-v1-engine-panel" data-eng-panel><div class="desk-v1-engine-refusal">Could not load the engines: ${esc(e && e.message ? e.message : e)}</div></div>`;
    });
  }

  // ── Image: generate one ──────────────────────────────────────────────────
  function mountImageGenerate(host, opts) {
    const key = `i:${opts.key || 'studio'}`;
    const st = _panels.get(key) || { ratio: '1:1', prompt: opts.prompt || '', job: null, estimate: null };
    _panels.set(key, st);
    if (!st.refs) st.refs = []; // library pictures to start from / refer to (Pick from library)
    const mine = Symbol('mount');
    st.mount = mine;
    const alive = () => st.mount === mine && host.isConnected;
    let currentEngines = null;

    const paint = (engines) => {
      if (!alive()) return;
      engines = currentEngines || engines;
      const p = _pick(engines, 'image', st);
      if (!p.engine) { host.innerHTML = '<div class="desk-v1-engine-panel" data-eng-panel><div class="desk-v1-stub-empty">No image engines are available.</div></div>'; return; }
      const j = st.job;
      const running = j && !_TERMINAL.includes(j.status) && j.status !== 'failed';
      const busy = running || st.submitting;
      const conn = p.engine.connected || {};
      const canGo = conn.ready && !discoveryBlocksRender(p) && !busy && !st.estimating && st.estimate && st.estimate.estimate && !st.estimate.refusal && !st.estimateError && st.prompt.trim();
      const outs = (j && j.outputs) || [];
      // Replacing a focused textarea can fire change while innerHTML is removing
      // it. oninput already saved its draft; avoid a nested paint during recovery.
      const previousPrompt = host.querySelector('[data-eng-prompt]');
      if (previousPrompt) previousPrompt.onchange = null;
      host.innerHTML = `<div class="desk-v1-engine-panel" data-eng-panel data-kind="image">
        <div class="desk-v1-engine-head">Generate with an engine</div>
        <label class="desk-v1-sc-label" for="eng-prompt">Describe the picture</label>
        <textarea class="desk-v1-sb-edit-input" id="eng-prompt" rows="3" data-eng-prompt placeholder="What should the picture show?">${esc(st.prompt)}</textarea>
        ${_refsHTML(p, st)}
        ${_pickersHTML(p, st, 'image')}
        ${conn.ready ? '' : `<div class="desk-v1-engine-refusal" data-eng-not-connected>${window.VaultUnlockUI && window.VaultUnlockUI.locked(conn) ? _errorHTML({ ...conn, message: conn.reason || 'Your vault is locked.' }) : (p.engine.auth && p.engine.auth.kind === 'browser_pane' && conn.reason ? esc(conn.reason) : esc(p.engine.label) + ' is not connected yet. Open Connections in the Desk header to set it up.')}</div>`}
        ${st.prompt.trim() ? _estimateHTML(st, p.engine) : '<div class="desk-v1-engine-est" data-eng-estimate data-state="none">Type a description to see the price.</div>'}
        ${st.error ? `<div class="desk-v1-engine-refusal" data-eng-error>${_errorHTML(st.error)}</div>` : ''}
        ${reasonHTML(canGo ? null : disabledReason(p, { busy, estimating: st.estimating, estimate: st.estimate,
          estimateError: st.estimateError, prompt: st.prompt }), esc)}
        <div class="desk-v1-engine-actions">
          <button type="button" class="btn-add" data-eng-render-btn${canGo ? '' : ' disabled'}>${busy ? 'Generating…' : 'Generate'}${st.estimate && st.estimate.estimate && !busy ? ` · ${esc(_fmt(p.engine, _amount(p.engine, st.estimate.estimate)))}` : ''}</button>
        </div>
        ${j ? `<div class="desk-v1-engine-result" data-eng-render>
          <div data-eng-render-status data-status="${esc(j.status)}">${running ? '⟳ ' : ''}${esc(j.status === 'ready' ? 'Ready' : j.status === 'failed' ? 'Failed' : 'Generating')}${j.cost_credits ? ` · ${esc(_credits(j.cost_credits))} spent` : (j.cost_usd ? ` · ${esc(_usd(j.cost_usd))} spent` : '')}</div>
          ${j.failure ? `<div class="desk-v1-engine-refusal" data-eng-failure>${_errorHTML(j.failure)}</div>` : ''}
          ${outs.map((o) => `<div data-eng-output data-path="${esc(o.path)}">${o.src ? `<img class="desk-v1-engine-img" src="${esc(o.src)}" alt="Generated picture">` : ''}<div class="desk-v1-engine-saved">Saved to the Material library: ${esc(o.path)}</div></div>`).join('')}
        </div>` : ''}
      </div>`;
      coalesceVaultPrompts(host);
      const ta = host.querySelector('[data-eng-prompt]');
      ta.oninput = () => { st.prompt = ta.value; };
      ta.onchange = () => { st.prompt = ta.value; st.estimate = null; paint(engines); estimate(engines); };
      host.querySelector('[data-eng-engine]').onchange = (ev) => { st.engineId = ev.target.value; st.modelId = null; st.estimate = null; paint(engines); estimate(engines); };
      host.querySelector('[data-eng-model]').onchange = (ev) => { st.modelId = ev.target.value; st.estimate = null; paint(engines); estimate(engines); };
      host.querySelector('[data-eng-ratio]').onchange = (ev) => { st.ratio = ev.target.value; st.estimate = null; paint(engines); estimate(engines); };
      const resPick = host.querySelector('[data-eng-resolution]');
      if (resPick) resPick.onchange = (ev) => { st.resolution = ev.target.value; st.estimate = null; paint(engines); estimate(engines); };
      host.querySelector('[data-eng-render-btn]').onclick = () => submit(engines);
      if (window.DeskV1LibraryRefs) window.DeskV1LibraryRefs.wire(host, st.refs, _refsOpts(p, st, (refs, what, it) => {
        if (what === 'add') window.DeskV1Kit.toast(it.provenance ? `Using “${it.title}”. A copy is saved in the library.` : `Using “${it.title}” from the library. The engine reads that file; nothing was copied.`);
        st.estimate = null; paint(engines); estimate(engines);
      }));
    };

    const body = (extra) => Object.assign({
      engine_id: st.engineId, model_id: st.modelId, kind: 'image', prompt: st.prompt.trim(), aspect_ratio: st.ratio,
      resolution: st.resolution || undefined,
      project_id: opts.projectId || undefined,
      desk: opts.pieceId ? { piece_id: opts.pieceId } : undefined,
      reference_images: st.refs.length && st.refsMax ? st.refs.map((r) => ({ path: r.path })) : undefined,
    }, extra || {});

    let _timer = null;
    const estimate = (engines) => {
      clearTimeout(_timer);
      const seq = (st.seq = (st.seq || 0) + 1);
      if (!st.prompt.trim()) { st.estimate = null; st.estimating = false; return; }
      st.estimating = true; st.estimateError = null; st.error = null;
      _timer = setTimeout(async () => {
        try {
          const out = await discoveryPrice(_api, _pick(currentEngines || engines, 'image', st), body(), 'image')
            || await _api('POST', '/api/desk/engines/estimate', body());
          if (st.seq !== seq || !alive()) return;
          st.estimate = out; st.estimateError = null;
        } catch (e) {
          if (st.seq !== seq || !alive()) return;
          st.estimate = null; st.estimateError = e;
        }
        st.estimating = false;
        paint(engines);
      }, 150);
      paint(engines);
    };

    watchEngineVault(host, { alive, state: st, paint, estimate,
      clearTimer: () => clearTimeout(_timer), getEngines: () => currentEngines,
      loadEngines: () => list(opts.projectId, { force: true }).then(es => studioModels(_api, es, 'image', opts.projectId)),
      setEngines: (engines) => { currentEngines = engines; _pick(engines, 'image', st); },
    });
    // A browser-pane engine (Gemini on your plan) turns ready when the person opens and signs in
    // to the pane, which happens after this panel read the engine list: keep asking until it does.
    watchPaneEngine(host, { alive, getEngines: () => currentEngines,
      loadEngines: () => list(opts.projectId, { force: true }).then(es => studioModels(_api, es, 'image', opts.projectId)),
      selected: (engines) => (engines ? _pick(engines, 'image', st).engine : null),
      onChange: (engines) => { currentEngines = engines; _pick(engines, 'image', st); paint(engines); estimate(engines); },
    });

    const poll = (engines) => {
      if (!st.job || _TERMINAL.includes(st.job.status)) return;
      const id = st.job.job_id;
      setTimeout(async () => {
        if (!alive() || !st.job || st.job.job_id !== id) return;
        try { st.job = (await _api('GET', `/api/desk/engines/jobs/${encodeURIComponent(id)}`)).job; } catch (e) { st.error = `Could not read the job's progress: ${e && e.message ? e.message : e}`; }
        paint(engines);
        if (st.job) opts.onChange?.(st.job);
        if (st.job && st.job.status === 'ready' && typeof opts.onReady === 'function') opts.onReady(st.job);
        poll(engines);
      }, POLL_MS);
    };

    const submit = async (engines) => {
      if (opts.canSubmit && !opts.canSubmit()) return;
      const p = _pick(engines, 'image', st);
      const usd = st.estimate && st.estimate.estimate ? _amount(p.engine, st.estimate.estimate) : null;
      st.submitting = true; st.error = null; paint(engines);
      try {
        const out = await _humanPost('POST', '/api/desk/engines/jobs', body({
          desk: { piece_id: opts.pieceId, idempotency_key: _uid() }, shown_total: opts.pieceId ? usd : undefined,
        }), {
          title: 'Generate this picture',
          description: `Re-enter your dashboard passcode to generate this picture with ${p.engine.label} (${p.model.label}). It spends about ${_fmt(p.engine, usd)} of ${_isCredits(p.engine) ? 'the credits in your plan' : 'your account'} with them, and the picture is saved to your Material library.`,
        });
        st.job = out.job;
        opts.onChange?.(st.job);
        if (st.job.status === 'ready' && typeof opts.onReady === 'function') opts.onReady(st.job);
      } catch (e) {
        st.error = e;
        if (opts.pieceId && e.status === 409 && e.body?.code === 'render_price_changed') st.estimate = e.body;
      }
      st.submitting = false;
      paint(engines);
      poll(engines);
    };

    host.innerHTML = '<div class="desk-v1-engine-panel" data-eng-panel><div class="desk-v1-stub-empty">Loading engines…</div></div>';
    list(opts.projectId).then(es => studioModels(_api, es, 'image', opts.projectId)).then(async (engines) => {
      if (!alive()) return;
      if (!st.job && opts.jobId) {
        try { st.job = (await _api('GET', `/api/desk/engines/jobs/${encodeURIComponent(opts.jobId)}`)).job; }
        catch (e) { st.error = e; }
      }
      if (!alive()) return;
      _pick(engines, 'image', st);
      currentEngines = engines;
      paint(engines);
      if (st.job) opts.onChange?.(st.job);
      poll(engines);
      estimate(engines);
    }).catch((e) => {
      if (alive()) host.innerHTML = `<div class="desk-v1-engine-panel" data-eng-panel><div class="desk-v1-engine-refusal">Could not load the engines: ${esc(e && e.message ? e.message : e)}</div></div>`;
    });
  }

  // The mounted video panel of one storyboard, as the Desk agent's place sees it.
  const videoPanel = (owner) => _panels.get(`v:${owner.kind}:${owner.id}`)?.access || null;

  window.DeskV1Engines = { list, tileState, kindsOf, rowHTML, bindConnections, mountVideoRender, mountImageGenerate, videoPanel };
})();
