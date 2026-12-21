// ── Answer in place ─────────────────────────────────────────────────────────
// Answer a waiting agent's question, or approve its plan, from the overview
// (Waiting-on-you on desktop and phone, and the Floor) without opening the chat.
//
// DATA: GET /api/floor/pending (trimmed question / plan per asking session; a
// separate endpoint on purpose, /api/projects must not carry question text).
// WIRE: the SAME helpers the chat uses (conversation.js buildQuestionAnswerMessage,
// PLAN_APPROVED_MESSAGE, postAgentFollowup), so the bytes match by construction.
// The only addition is `expect`, which makes the server refuse (409) a card whose
// question / plan was already answered elsewhere instead of delivering a stray
// message to an agent that has moved on.
//
// RENDER: hosts emit an empty <div class="aip-slot" ...> per waiting item and
// call aipMountAll() after writing their HTML. Nodes are kept in a keyed map and
// re-attached on every host re-render, so a poll that rebuilds innerHTML does not
// wipe a half-typed answer. Every control stops propagation: the host row/figure
// is itself a click target that opens the chat.

const _pending = new Map();   // session_id -> entry from /api/floor/pending
const _nodes = new Map();     // surface|cardKey -> detached-safe DOM node
const _cards = new Map();     // cardKey -> {status, summary, error, entry, ts}
const _plans = new Map();     // session_id|plan_id -> {state:'loading'|'ready'|'error', lines, planId}
let _inflight = null;
let _lastFetch = 0;
let _sig = '';
let _seq = 0;
let _focus = null;
const _MIN_REFETCH_MS = 2500;
const _FRESH_MS = 30000;

const _esc = (s) => (typeof esc === 'function' ? esc(s) : String(s));

function _cardKey(entry) {
  return entry.session_id + '|' + (entry.kind === 'plan' ? 'plan:' + (entry.plan_id || '') : entry.question_id);
}

// A plan's text is cached per plan identity, never per session: a revised plan
// is a different plan and must be loaded (and shown) again before it can be approved.
function _planKey(entry) { return entry.session_id + '|' + (entry.plan_id || ''); }

// The chat's own thresholds (conversation.js renderAgentQuestion).
function _useChips(entry) {
  const qs = entry.questions || [];
  const q0 = qs[0];
  return qs.length === 1 && !q0.multiSelect
    && (q0.options || []).length >= 1 && (q0.options || []).length <= 4
    && (q0.options || []).every(o => (o.label || '').length <= 24 && !o.description);
}

// Can this entry be answered here? Anything else falls back to today's "Open".
function _answerable(entry) {
  if (!entry) return false;
  if (entry.kind === 'plan') return !!entry.has_plan_file;
  return entry.kind === 'question' && !entry.trimmed && (entry.pending_count || 1) <= 1
    && Array.isArray(entry.questions) && entry.questions.length > 0;
}

function aipSlotHTML(surface, opts) {
  const o = opts || {};
  return `<div class="aip-slot" data-aip-surface="${_esc(surface)}" data-aip-kind="${_esc(o.kind || '')}"`
    + ` data-aip-pid="${_esc(o.projectId || '')}" data-aip-sid="${_esc(o.sessionId || '')}"></div>`;
}

// Fetch the pending map unless one is in flight or very fresh. Resolves true
// when the visible set changed (callers re-mount; hosts need not re-render).
async function aipEnsurePending(force) {
  if (_inflight) return _inflight;
  if (!force && Date.now() - _lastFetch < _MIN_REFETCH_MS) return false;
  _inflight = (async () => {
    try {
      const res = await fetch(API_BASE + '/api/floor/pending');
      if (!res.ok) return false;
      const list = await res.json();
      if (!Array.isArray(list)) return false;
      _pending.clear();
      list.forEach(e => { if (e && e.session_id) _pending.set(e.session_id, e); });
      // A card whose entry is gone and that is not a fresh answered/stale
      // notice has nothing left to show.
      const live = new Set(list.map(_cardKey));
      const now = Date.now();
      const livePlans = new Set(list.filter(e => e.kind === 'plan').map(_planKey));
      for (const k of _plans.keys()) if (!livePlans.has(k)) _plans.delete(k);
      for (const [k, c] of _cards) {
        // Still pending well after we answered it: the agent asked again
        // (a revised plan reuses the key), so the old "Answered" is not this card.
        if (live.has(k) && c.status === 'answered' && now - c.ts > 8000) {
          _cards.delete(k); _nodes.forEach((_n, nk) => { if (nk.endsWith('|' + k)) _nodes.delete(nk); }); continue;
        }
        const keep = (c.status === 'answered' || c.status === 'stale') && now - c.ts < _FRESH_MS;
        if (!live.has(k) && !keep) { _cards.delete(k); _nodes.forEach((_n, nk) => { if (nk.endsWith('|' + k)) _nodes.delete(nk); }); }
      }
      const sig = JSON.stringify(list.map(e => [e.session_id, e.kind, e.question_id || '', e.plan_id || '']));
      const changed = sig !== _sig;
      _sig = sig;
      return changed;
    } catch (_) {
      return false;
    } finally {
      _lastFetch = Date.now();
      _inflight = null;
    }
  })();
  const changed = await _inflight;
  if (changed) aipMountAll();
  return changed;
}

// Which entry (or fresh answered/stale notice) does this slot show?
function _resolve(slot) {
  const kind = slot.dataset.aipKind, sid = slot.dataset.aipSid, pid = slot.dataset.aipPid;
  for (const e of _pending.values()) {
    if (e.kind !== kind) continue;
    if (sid ? e.session_id !== sid : e.project_id !== pid) continue;
    const key = _cardKey(e);
    if (_cards.has(key) || _answerable(e)) return { entry: e, key };
    return null;
  }
  const now = Date.now();
  for (const [key, c] of _cards) {
    if ((c.status !== 'answered' && c.status !== 'stale') || now - c.ts >= _FRESH_MS) continue;
    const e = c.entry;
    if (e.kind === kind && (sid ? e.session_id === sid : e.project_id === pid)) return { entry: e, key };
  }
  return null;
}

// Hosts call this BEFORE rewriting their innerHTML so a focused answer field
// can be given focus back afterwards.
function aipFreeze() {
  const a = document.activeElement;
  _focus = null;
  if (a && a.closest && a.closest('.aip')) {
    _focus = { el: a, start: a.selectionStart, end: a.selectionEnd };
  }
}

function aipMountAll() {
  document.querySelectorAll('.aip-slot').forEach(slot => {
    const r = _resolve(slot);
    if (!r) { if (slot.firstChild) slot.textContent = ''; return; }
    const nk = slot.dataset.aipSurface + '|' + r.key;
    let node = _nodes.get(nk);
    if (!node) { node = _build(r.entry, r.key); _nodes.set(nk, node); }
    if (slot.firstChild !== node) { slot.textContent = ''; slot.appendChild(node); }
    _paint(node);
  });
  // A node no host holds any more is gone for good (surface closed/re-rendered).
  for (const [k, n] of _nodes) if (!n.isConnected) _nodes.delete(k);
  if (_focus && _focus.el.isConnected && document.activeElement !== _focus.el) {
    try {
      _focus.el.focus({ preventScroll: true });
      if (_focus.start != null && _focus.el.setSelectionRange) _focus.el.setSelectionRange(_focus.start, _focus.end);
    } catch (_) {}
  }
  _focus = null;
}

// ── building ────────────────────────────────────────────────────────────────

function _build(entry, key) {
  const n = ++_seq;
  const root = document.createElement('div');
  root.className = 'aip agent-question aip-' + entry.kind;
  root.dataset.aipKey = key;
  root.dataset.aipSid = entry.session_id;
  root.dataset.aipPid = entry.project_id;
  root._aipEntry = entry;
  let h = '';
  if (entry.kind === 'plan') {
    h += `<button type="button" class="aip-toggle" data-aip-act="plan-toggle">Review plan</button>`;
    h += `<div class="aip-plan-body"></div>`;
  } else if (_useChips(entry)) {
    const q = entry.questions[0];
    h += `<div class="agent-question-text aip-clamp" dir="auto" data-aip-act="expand" title="Tap to expand">${_esc(q.question)}</div>`;
    h += `<div class="agent-question-chips">`;
    q.options.forEach(o => {
      h += `<button type="button" class="agent-question-chip" dir="auto" data-aip-act="chip" data-label="${_esc(o.label)}">${_esc(o.label)}</button>`;
    });
    h += `<button type="button" class="agent-question-chip agent-question-chip-other" data-aip-act="other">Other&#8230;</button></div>`;
    h += `<div class="agent-question-other-wrap" data-aip-other-wrap>
      <input type="text" class="agent-question-other" placeholder="Type your answer..." data-aip-other>
      <button type="button" class="agent-question-other-send" data-aip-act="other-send">Send</button></div>`;
  } else {
    h += `<button type="button" class="aip-toggle" data-aip-act="form-toggle">Answer here</button><div class="aip-form">`;
    entry.questions.forEach((q, qi) => {
      const type = q.multiSelect ? 'checkbox' : 'radio';
      const g = `aip${n}-q${qi}`;
      h += `<div class="agent-question-header" dir="auto">${_esc(q.header || 'Question')}</div>`;
      h += `<div class="agent-question-text" dir="auto">${_esc(q.question)}</div><div class="agent-question-options" data-qidx="${qi}">`;
      q.options.forEach((o, oi) => {
        h += `<div class="agent-question-option"><input type="${type}" name="${g}" id="${g}-o${oi}" value="${_esc(o.label)}">`
          + `<label for="${g}-o${oi}" dir="auto">${_esc(o.label)}${o.description ? `<span class="aq-desc" dir="auto">${_esc(o.description)}</span>` : ''}</label></div>`;
      });
      h += `<div class="agent-question-option"><input type="${type}" name="${g}" id="${g}-other" value="__other__" data-aip-other-toggle="${g}">`
        + `<label for="${g}-other">Other</label></div>`;
      h += `<input type="text" class="agent-question-other" id="${g}-other-text" placeholder="Type your answer..."></div>`;
    });
    h += `<div class="agent-question-actions"><button type="button" data-aip-act="submit">Submit Answer</button></div></div>`;
  }
  h += `<div class="aip-status" role="status"></div>`;
  root.innerHTML = h;
  // Every pointer/click/key inside the card belongs to the card: the host row
  // (WoY) or figure (Floor, which also starts a hire-drag on pointerdown)
  // would otherwise open the chat or begin a drag.
  ['click', 'pointerdown', 'mousedown', 'touchstart', 'keydown', 'keyup'].forEach(t =>
    root.addEventListener(t, ev => ev.stopPropagation()));
  root.addEventListener('click', ev => _onClick(ev, root));
  root.addEventListener('change', ev => {
    const t = ev.target;
    if (t && t.matches && t.matches('input[type=radio],input[type=checkbox]')) {
      const g = t.name;
      const other = root.querySelector(`#${g}-other`), text = root.querySelector(`#${g}-other-text`);
      if (text && other) text.classList.toggle('visible', other.checked);
    }
  });
  root.addEventListener('keydown', ev => {
    if (ev.key === 'Enter' && ev.target && ev.target.matches && ev.target.matches('[data-aip-other]')) {
      ev.preventDefault();
      _sendOther(root);
    }
  });
  if (entry.kind === 'question') window.mcAnswerDrafts?.attach(root, entry.session_id, entry.question_id, true);
  return root;
}

function _paint(node) {
  const key = node.dataset.aipKey;
  const c = _cards.get(key) || { status: 'idle' };
  const busy = c.status === 'sending' || c.status === 'answered' || c.status === 'stale';
  node.querySelectorAll('input, button:not(.aip-toggle)').forEach(i => { i.disabled = busy; });
  node.classList.toggle('answered', c.status === 'answered');
  const st = node.querySelector('.aip-status');
  if (!st) return;
  st.className = 'aip-status' + (c.status === 'answered' ? ' agent-question-answer' : '')
    + (c.status === 'stale' || c.status === 'error' ? ' aip-err' : '');
  if (c.status === 'answered') st.innerHTML = `<span class="aq-label"><bdi>Answered</bdi>:</span><bdi>${_esc(c.summary || '')}</bdi>`;
  else if (c.status === 'stale') st.textContent = node._aipEntry.kind === 'plan'
    ? 'Not approved — this plan was changed or already answered.'
    : 'Already answered — the agent moved on.';
  else if (c.status === 'error') st.textContent = c.error || 'Could not send.';
  else if (c.status === 'sending') st.textContent = 'Sending…';
  else st.textContent = '';
  const body = node.querySelector('.aip-plan-body');
  if (body && node._aipEntry.kind === 'plan') _paintPlan(node, body, c, busy);
}

// ── plan ────────────────────────────────────────────────────────────────────

function _paintPlan(node, body, card, busy) {
  const p = _plans.get(_planKey(node._aipEntry));
  // Emptying the body must also forget that it was drawn, or reopening shows nothing.
  if (!node.classList.contains('aip-open') || !p) { body.textContent = ''; delete body.dataset.aipRendered; return; }
  if (p.state === 'loading') { body.textContent = 'Loading the plan…'; return; }
  if (p.state === 'error') {
    body.innerHTML = `<div class="aip-err">Could not load the plan — open the chat to review it.</div>`;
    return;
  }
  // Approve only exists once the plan text is on screen (decision D4).
  const parsed = (typeof window._parsePlanSteps === 'function') ? window._parsePlanSteps(p.lines) : null;
  const text = parsed && parsed.steps.length
    ? `<ol class="plan-card-steps">${parsed.steps.map(s => `<li>${_esc(s)}</li>`).join('')}</ol>`
    : `<div class="plan-card-raw">${_esc(p.lines.join('\n').trim())}</div>`;
  if (body.dataset.aipRendered !== '1') {
    body.innerHTML = `<div class="aip-plan-text">${text}</div>`
      + `<div class="plan-card-actions"><button type="button" class="btn-plan-approve" data-aip-act="approve">Approve Plan</button></div>`;
    body.dataset.aipRendered = '1';
  }
  const btn = body.querySelector('.btn-plan-approve');
  if (btn) btn.disabled = busy;
}

async function _loadPlan(node) {
  const sid = node.dataset.aipSid, pid = node.dataset.aipPid;
  const entry = node._aipEntry, pk = _planKey(entry);
  const have = _plans.get(pk);
  if (have && have.state !== 'error') return;   // a failed load is retried, never kept
  _plans.set(pk, { state: 'loading', lines: [], planId: '' });
  _paint(node);
  try {
    const res = await fetch(API_BASE + `/api/project/${encodeURIComponent(pid)}/agent/plan-file?session=${encodeURIComponent(sid)}`);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const d = await res.json();
    const content = String(d.content || '');
    if (!content.trim()) throw new Error('empty plan');
    // The text on screen must be the plan this card is about. If the plan
    // changed since the poll, Approve is not offered for it.
    if (!d.plan_id || d.plan_id !== entry.plan_id) throw new Error('plan changed');
    _plans.set(pk, { state: 'ready', lines: content.split('\n'), planId: d.plan_id });
  } catch (_) {
    _plans.set(pk, { state: 'error', lines: [], planId: '' });
    aipEnsurePending(true);
  }
  document.querySelectorAll(`.aip[data-aip-sid="${sid}"]`).forEach(_paint);
}

// ── acting ──────────────────────────────────────────────────────────────────

function _onClick(ev, root) {
  const el = ev.target.closest && ev.target.closest('[data-aip-act]');
  if (!el || !root.contains(el)) return;
  const act = el.dataset.aipAct;
  const entry = root._aipEntry;
  if (act === 'expand') { el.classList.toggle('aip-expanded'); return; }
  if (act === 'form-toggle') { root.classList.toggle('aip-open'); return; }
  if (act === 'plan-toggle') {
    root.classList.toggle('aip-open');
    if (root.classList.contains('aip-open')) _loadPlan(root);
    document.querySelectorAll(`.aip[data-aip-key="${root.dataset.aipKey}"]`).forEach(_paint);
    return;
  }
  if (act === 'chip') { _send(root, [{ question: entry.questions[0].question, answer: el.dataset.label }]); return; }
  if (act === 'other') {
    const wrap = root.querySelector('[data-aip-other-wrap]');
    wrap.classList.add('visible');
    const inp = wrap.querySelector('input'); if (inp) inp.focus();
    return;
  }
  if (act === 'other-send') { _sendOther(root); return; }
  if (act === 'submit') { _submitForm(root); return; }
  if (act === 'approve') { _send(root, null); return; }
}

function _sendOther(root) {
  const inp = root.querySelector('[data-aip-other]');
  const val = inp ? inp.value.trim() : '';
  if (!val) { if (inp) inp.focus(); return; }
  _send(root, [{ question: root._aipEntry.questions[0].question, answer: val }]);
}

// Same collection rules as the chat's submitQuestionAnswer: an unanswered
// sub-question is skipped, an empty Other adds nothing, parts join with ', '.
function _submitForm(root) {
  const entry = root._aipEntry;
  const answers = [];
  entry.questions.forEach((q, qi) => {
    const parts = [];
    root.querySelectorAll(`.agent-question-options[data-qidx="${qi}"] input:checked`).forEach(i => {
      if (i.value === '__other__') {
        const t = root.querySelector(`#${i.name}-other-text`);
        if (t && t.value.trim()) parts.push(t.value.trim());
      } else parts.push(i.value);
    });
    if (parts.length) answers.push({ question: q.question, answer: parts.join(', ') });
  });
  if (!answers.length) return;
  _send(root, answers);
}

function _setCard(key, patch) {
  const c = Object.assign(_cards.get(key) || {}, patch, { ts: Date.now() });
  _cards.set(key, c);
  document.querySelectorAll('.aip').forEach(n => { if (n.dataset.aipKey === key) _paint(n); });
  return c;
}

async function _send(root, answers) {
  const entry = root._aipEntry, key = root.dataset.aipKey;
  const cur = _cards.get(key);
  if (cur && cur.status !== 'error') return;   // double click / already done
  const isPlan = entry.kind === 'plan';
  const message = isPlan ? window.PLAN_APPROVED_MESSAGE : window.buildQuestionAnswerMessage(answers);
  let expect;
  if (isPlan) {
    // Only the plan whose text was loaded and shown can be approved.
    const shown = _plans.get(_planKey(entry));
    if (!shown || shown.state !== 'ready' || !shown.planId) return;
    expect = { kind: 'plan', plan_id: shown.planId };
  } else {
    expect = { kind: 'question', question_id: entry.question_id };
  }
  _setCard(key, { status: 'sending', entry, error: '' });
  let res;
  try {
    res = await window.postAgentFollowup(entry.project_id, entry.session_id, message, { expect });
  } catch (_) {
    _setCard(key, { status: 'error', error: 'Not sent — network error. Try again or open the chat.' });
    return;
  }
  if (res.ok) {
    _setCard(key, { status: 'answered', summary: isPlan ? 'Plan approved' : answers.map(a => a.answer).join(', ') });
    _afterAnswered(entry);
    return;
  }
  // Only the guard's own refusal ({stale:true}) means "already answered". The
  // route has other 409s (allowance refusal, delivery refusal) that happen
  // AFTER the gates were cleared; those are a failed delivery, not a stale card.
  let body = null;
  try { body = await res.json(); } catch (_) {}
  if (res.status === 409 && body && body.stale === true) {
    _setCard(key, { status: 'stale' });
    _afterAnswered(entry, true);
    return;
  }
  _setCard(key, { status: 'error', error: 'Not delivered — open the chat.' });
}

// Same client-side bookkeeping the chat does when it answers, so the rest of
// the UI stops showing the agent as waiting, then pull fresh server state.
function _afterAnswered(entry, stale) {
  const sid = entry.session_id;
  if (entry.kind === 'plan') {
    if (agentStatusCache[sid]) agentStatusCache[sid].waitingForPlanApproval = false;
    const h = agentHistory.find(x => x.sessionId === sid);
    if (h) h.waitingForPlanApproval = false;
  } else {
    if (agentStatusCache[sid]) { agentStatusCache[sid].waitingForQuestion = false; agentStatusCache[sid].pendingQuestions = []; }
    const h = agentHistory.find(x => x.sessionId === sid);
    if (h) h.waitingForQuestion = false;
    if (typeof window.markQuestionAnswered === 'function') window.markQuestionAnswered(sid, entry.question_id);
  }
  _lastFetch = 0;
  aipEnsurePending(true);
  if (typeof fetchProjects === 'function') { try { fetchProjects(); } catch (_) {} }
  if (typeof window.refreshFloor === 'function' && document.getElementById('floor-body')) { try { window.refreshFloor(); } catch (_) {} }
}

window.aipSlotHTML = aipSlotHTML;
window.aipEnsurePending = aipEnsurePending;
window.aipMountAll = aipMountAll;
window.aipFreeze = aipFreeze;
