// ── Ask Claydo (in-app guide assistant) ───────────────────────────────────
// Floating button → modal chat → POST /api/guide/stream → render answer +
// strip + dispatch [clayrune:...] UI control markers emitted by Claydo.
// Three modes (docs/PROMPT_BUILDER_DESIGN.md): 'ask' (help desk, default),
// 'prompt' (prompt workshop) and 'character' (character workshop) — the
// builder modes hand their artifact back via prompt-ready/character-ready
// markers + the last fenced block of the reply.

// Per-modal-session conversation history. Reset each time the modal is
// opened fresh (i.e. after being closed) and on every mode switch (each
// mode is a different conversation against a different brief).
// Cap at 6 messages (3 exchanges) — anything older falls off the front.
let _claydoHistory = [];
let _claydoMode = 'ask';
// Bumped every time the conversation is replaced (a mode switch, Home, a
// fresh open, a restore). A stream captures it at submit and its terminal
// handlers stand down when it has moved on: the answer belongs to a
// conversation that is no longer on screen (CD3).
let _claydoEpoch = 0;
let _claydoSubmitSeq = 0;

// One-time localStorage migration from the previous "Playdo" name. Read the
// old key, write to the new key if not already set, then delete the old.
// Idempotent — safe to run on every page load.
(function _migrateClaydoKeys() {
  for (const [oldK, newK] of [['playdo_opened', 'claydo_opened'],
                              ['playdo_fab_pos', 'claydo_fab_pos']]) {
    try {
      const v = localStorage.getItem(oldK);
      if (v != null) {
        if (localStorage.getItem(newK) == null) localStorage.setItem(newK, v);
        localStorage.removeItem(oldK);
      }
    } catch (e) {}
  }
})();

// Fired after a character write actually lands (name/avatar/full-record save,
// move, delete) — never before, and never on a failed request. Listeners
// (workflow-builder's palette, the Channel picker's cache) can react without
// this module knowing who they are. `detail.name` is the type's stable slug
// (the `<scope>/<name>` route key), never `agent_name` — a rename only ever
// changes the display value, not the slug (mc/blueprints/character_routes.py
// has no rename-the-slug endpoint), so a listener keying off `name` stays
// correct across a rename.
function _announceCharacterChange(scope, name, action) {
  try {
    window.dispatchEvent(new CustomEvent('clayrune:characters-changed',
      { detail: { scope, name, action } }));
  } catch (e) {}
}

// One plain line for a name/face/voice pick that ran on a different engine than
// the character's own (the server sends picked_by + fallback_reason only then).
function _pickedByLine(data) {
  if (!data || !data.picked_by) return '';
  const who = String(data.picked_by);
  return `Picked by ${who.charAt(0).toUpperCase()}${who.slice(1)}: `
    + (data.fallback_reason || 'the pinned engine could not run it') + '.';
}

// Pulse the floating button until the user opens the modal once.
(function _initClaydoPulse() {
  if (localStorage.getItem('claydo_opened')) return;
  // Apply on next tick so the button has been added to DOM.
  setTimeout(() => {
    const fab = document.getElementById('claydo-fab');
    if (fab) fab.classList.add('pulse');
  }, 300);
})();

// Make the FAB draggable. Tap (no movement >5px) = open the modal; drag =
// reposition + persist the new spot in localStorage. Touch + mouse both
// supported. Position re-clamped on viewport resize so the button can't get
// trapped off-screen.
const _claydoDrag = {active: false, startX: 0, startY: 0, startLeft: 0, startTop: 0, moved: 0};
const CLAYDO_DRAG_THRESHOLD = 5;  // px before a press becomes a drag

function _claydoApplyFabPosition(left, top) {
  const fab = document.getElementById('claydo-fab');
  if (!fab) return;
  const size = fab.offsetWidth || 56;
  // Clamp within viewport with an 8px margin so it doesn't kiss the edge.
  left = Math.max(8, Math.min(left, window.innerWidth - size - 8));
  top  = Math.max(8, Math.min(top,  window.innerHeight - size - 8));
  // Switch from default right/bottom anchoring to explicit left/top.
  fab.style.right = 'auto';
  fab.style.bottom = 'auto';
  fab.style.left = left + 'px';
  fab.style.top = top + 'px';
}

function _claydoLoadFabPosition() {
  try {
    const s = JSON.parse(localStorage.getItem('claydo_fab_pos') || 'null');
    if (s && typeof s.left === 'number' && typeof s.top === 'number') {
      _claydoApplyFabPosition(s.left, s.top);
    }
  } catch {}
}

(function _initClaydoDrag() {
  // Wait for the FAB to exist in the DOM.
  setTimeout(() => {
    const fab = document.getElementById('claydo-fab');
    if (!fab) return;

    _claydoLoadFabPosition();

    const onDown = (e) => {
      const t = e.touches ? e.touches[0] : e;
      _claydoDrag.active = true;
      _claydoDrag.startX = t.clientX;
      _claydoDrag.startY = t.clientY;
      const r = fab.getBoundingClientRect();
      _claydoDrag.startLeft = r.left;
      _claydoDrag.startTop  = r.top;
      _claydoDrag.moved = 0;
      // Don't preventDefault on mousedown — we want focus + browser hover state
      // to behave normally. We'll preventDefault on touchmove instead so the
      // page doesn't scroll while dragging.
    };

    const onMove = (e) => {
      if (!_claydoDrag.active) return;
      const t = e.touches ? e.touches[0] : e;
      const dx = t.clientX - _claydoDrag.startX;
      const dy = t.clientY - _claydoDrag.startY;
      const dist = Math.abs(dx) + Math.abs(dy);
      if (dist > _claydoDrag.moved) _claydoDrag.moved = dist;
      if (_claydoDrag.moved < CLAYDO_DRAG_THRESHOLD) return;
      // Past the threshold — we're dragging.
      if (e.cancelable && e.touches) e.preventDefault();
      fab.classList.add('dragging');
      _claydoApplyFabPosition(_claydoDrag.startLeft + dx, _claydoDrag.startTop + dy);
    };

    const onUp = () => {
      if (!_claydoDrag.active) return;
      _claydoDrag.active = false;
      const wasDrag = _claydoDrag.moved >= CLAYDO_DRAG_THRESHOLD;
      fab.classList.remove('dragging');
      if (wasDrag) {
        // Persist the final spot.
        const r = fab.getBoundingClientRect();
        try {
          localStorage.setItem('claydo_fab_pos', JSON.stringify({left: r.left, top: r.top}));
        } catch {}
      } else {
        // It was a tap (no movement) — open the modal.
        openClaydo();
      }
    };

    fab.addEventListener('mousedown', onDown);
    fab.addEventListener('touchstart', onDown, {passive: true});
    document.addEventListener('mousemove', onMove);
    document.addEventListener('touchmove', onMove, {passive: false});
    document.addEventListener('mouseup', onUp);
    document.addEventListener('touchend', onUp);
    document.addEventListener('touchcancel', onUp);

    // Re-clamp to viewport when the window size changes (browser resize,
    // mobile rotation) so the button can't end up off-screen.
    window.addEventListener('resize', () => {
      const r = fab.getBoundingClientRect();
      // Only re-apply if a custom position was set (i.e. the user dragged).
      if (fab.style.left || fab.style.top) {
        _claydoApplyFabPosition(r.left, r.top);
      }
    });
  }, 200);
})();

// ── Surviving a reload ──────────────────────────────────────────────────────
// Claydo used to vanish on refresh, conversation and all. `mc_open_modals`
// deliberately skips every `__`-prefixed modal as "transient" — right for a
// terminal or a hivemind view, wrong for a conversation, which is precisely
// the thing you were part-way through. An accidental F5 cost the whole
// exchange, and in a builder mode that is an interview you have to redo.
//
// So Claydo keeps its own snapshot. Stored, not derived: the mode (a builder
// mode has a different greeting and header), the transcript, whether it was
// minimized, and whatever was half-typed in the box.
const _CLAYDO_LS = 'mc_claydo_session';

function _claydoSaveSession() {
  // Learn practice uses this window for a practice agent. Saving that would
  // overwrite the user's own conversation, so storage is left as it was.
  if (window.LearnPractice && window.LearnPractice.active) return;
  try {
    const entry = (typeof openModals !== 'undefined') && openModals.get('__claydo');
    // Closed IS a decision, and it has to be recorded as one — otherwise the
    // last snapshot would resurrect a conversation the user dismissed.
    if (!entry) { localStorage.removeItem(_CLAYDO_LS); return; }
    localStorage.setItem(_CLAYDO_LS, JSON.stringify({
      mode: _claydoMode,
      minimized: !!entry.minimized,
      history: _claydoHistory.slice(-24),
      draft: (document.getElementById('claydo-input') || {}).value || '',
    }));
  } catch (e) { /* a full quota must not break the chat */ }
}

// Save on the way out as well as after each turn: minimize, an unsent draft
// and a close all happen without a turn, and only this catches them.
// `pagehide` as well as `beforeunload` — iOS Safari fires only the former.
window.addEventListener('beforeunload', _claydoSaveSession);
window.addEventListener('pagehide', _claydoSaveSession);

async function restoreClaydoSession() {
  let st = null;
  try { st = JSON.parse(localStorage.getItem(_CLAYDO_LS) || 'null'); } catch (e) { return; }
  if (!st || !Array.isArray(st.history)) return;
  await openClaydo();
  const mode = _CLAYDO_MODE_UI[st.mode] ? st.mode : 'ask';
  // Rebuild the greeting + chips for that mode first; the transcript replays
  // on top of it, exactly as it was built the first time.
  _claydoResetConversation(mode);
  const histDiv = document.getElementById('claydo-history');
  if (histDiv) {
    for (let i = 0; i < st.history.length; i++) {
      const m = st.history[i];
      const el = document.createElement('div');
      el.className = 'claydo-msg ' + (m.role === 'user' ? 'user' : 'bot');
      if (m.role === 'user') el.textContent = m.text || '';
      else { el.innerHTML = _claydoFormatText(m.text || ''); _claydoMountTeams(el); }
      histDiv.appendChild(el);
      // A draft you can read but no longer save would be worse than no
      // restore at all, so the hand-off card comes back with its message.
      if (m.role !== 'user' && m.ready) {
        _claydoRenderReadyCard(el, [{kind: m.ready}], m.text || '');
      }
      // MC-990: rebuild the Brainstorm offer chip the same way — its
      // triggering message is whichever user turn came right before it.
      if (m.role !== 'user' && m.brainstormOffer) {
        const prior = st.history[i - 1];
        const triggering = (prior && prior.role === 'user') ? (prior.text || '') : '';
        _claydoRenderBrainstormChip(el, [{kind: 'brainstorm-offer'}], triggering);
      }
      if (m.role !== 'user' && m.lessonOffer) _claydoRenderLessonChip(el, m.lessonOffer);
    }
    histDiv.scrollTop = histDiv.scrollHeight;
  }
  _claydoHistory = st.history.slice();
  const input = document.getElementById('claydo-input');
  if (input && st.draft) input.value = st.draft;
  // A saved conversation must not take over the dashboard on a new launch.
  // Only an explicit reload preserves its foreground state; navigation and
  // browser/session restoration keep the conversation available minimized.
  const isReload = performance.getEntriesByType('navigation')[0]?.type === 'reload';
  if ((st.minimized || !isReload) && typeof minimizeModal === 'function') minimizeModal('__claydo');
  // Re-save LAST, and this line is load-bearing. `openClaydo` and
  // `_claydoResetConversation` both clear `_claydoHistory` and the former
  // saves on the way out, so a restore left an EMPTY session in storage — the
  // first refresh looked perfect and the second one lost the conversation.
  _claydoSaveSession();
}

async function openClaydo() {
  // Stop the pulse the first time the user opens it (persisted).
  localStorage.setItem('claydo_opened', '1');
  const fab = document.getElementById('claydo-fab');
  if (fab) fab.classList.remove('pulse');

  const modalId = '__claydo';
  if (openModals.has(modalId)) {
    const entry = openModals.get(modalId);
    if (entry.minimized) restoreModal(modalId);
    focusModal(modalId);
    setTimeout(() => document.getElementById('claydo-input')?.focus(), 50);
    return;
  }
  // Fresh open → fresh conversation in ask mode. (Minimize keeps history
  // + mode; close+reopen resets, since closeModalById removes the modal
  // from the DOM.)
  _claydoHistory = [];
  _claydoMode = 'ask';
  _claydoEpoch++;

  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  // Desktop: a fixed 520x600 dialog. Mobile (≤960px): DON'T set an inline size —
  // the mobile .modal-content rule sizes the sheet from --mc-app-vh (kept in step
  // with the soft keyboard by mcViewportHeightSync). An inline px height, fixed
  // at open time, would beat that rule and leave the sheet stuck at its
  // keyboard-open height, unable to expand back when the keyboard is dismissed.
  if (window.innerWidth > 960) _clampModalSize(content, 520, 600);
  // The header's second button renders as plain Minimize here; on mobile,
  // interactions.js's #modal-layer observer (_mcApplyMobileModalHeader, see
  // mobile.js) swaps it to Back and wires it to the hardware-back sentinel
  // stack once this window is mounted below — same mechanism every other
  // modal uses, not a Claydo-only special case.
  content.innerHTML = `
    <div class="modal-header" style="display:flex;align-items:center;justify-content:space-between;padding:14px 22px 12px 24px">
      <div style="display:flex;align-items:center;gap:10px;min-width:0;flex:1">
        <img id="claydo-avatar" src="/assets/claydo-idle.webp" alt="" style="width:32px;height:32px;border-radius:50%;border:1px solid var(--border);object-fit:contain;background:var(--surface2)" draggable="false">
        <div style="min-width:0">
          <div style="font-size:14px;font-weight:700;color:var(--text)">Ask Claydo</div>
          <div id="claydo-subtitle" style="font-size:11px;color:var(--text-faint)">Your in-app guide to Clayrune</div>
        </div>
      </div>
      <div class="modal-window-controls" style="position:static;display:flex;gap:4px;align-items:center">
        <button id="claydo-home-btn" class="claydo-home-btn" onclick="setClaydoMode('ask')" title="Back to Ask Claydo" style="display:none">&#8592; Home</button>
        <button class="modal-minimize" onclick="minimizeModal('${modalId}')" title="Minimize">&#x2015;</button>
        <button class="modal-close" onclick="closeModalById('${modalId}')" title="Close">&#10005;</button>
      </div>
    </div>
    <div class="claydo-history" id="claydo-history"></div>
    <div class="claydo-input-row">
      <textarea id="claydo-input" class="claydo-input" rows="1" placeholder="Ask a question..."
        onkeydown="if(event.key==='Enter' && !event.shiftKey){event.preventDefault();submitClaydo();}"></textarea>
      <button id="claydo-send" class="claydo-send"
        onpointerdown="keepMobileComposerFocus(event,document.getElementById('claydo-input'))"
        onclick="submitClaydo()">Send</button>
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);

  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  // Mobile back-stack registration (mcPushSurfaceHistory) now happens
  // centrally in _mcApplyMobileModalHeader (mobile.js), triggered by the
  // #modal-layer mount observer in interactions.js — every __-surface gets
  // it, not just Claydo.
  centerModalElement(win);
  focusModal(modalId);
  _claydoResetConversation('ask');
  setTimeout(() => document.getElementById('claydo-input')?.focus(), 50);
  _claydoSaveSession();
}

// ── Modes: ask (help desk) / prompt / character workshops ─────────────────

const _CLAYDO_MODE_UI = {
  ask: {
    subtitle: 'Your in-app guide to Clayrune',
    placeholder: 'Ask a question...',
    greeting: 'Hi — I\'m Claydo. Ask me anything about Clayrune. I can highlight UI elements while I explain. Try: <em>"how do I start a hivemind?"</em> or <em>"where do I see scheduled runs?"</em>',
  },
  prompt: {
    subtitle: 'Prompt workshop',
    placeholder: 'Describe the task you need a prompt for...',
    greeting: 'Prompt workshop. Tell me what you want your agent to do — rough is fine. I\'ll ask a question or two if I need to, then hand you a sharpened prompt ready to send.',
  },
  character: {
    subtitle: 'Character workshop',
    placeholder: 'Describe the character — role, attitude, boundaries...',
    greeting: 'Character workshop. Describe the character you want your agent to play — a strict code reviewer, a patient teacher, a domain expert. I\'ll sculpt it into a reusable character you can save.',
  },
};

// Rebuild the history pane for a mode: greeting bubble + the chips row
// (workshop entries in ask mode, a back link in builder modes).
function _claydoResetConversation(mode) {
  const histDiv = document.getElementById('claydo-history');
  if (!histDiv) return;
  _claydoHistory = [];
  _claydoMode = mode;
  _claydoEpoch++;
  histDiv.dataset.claydoMode = mode;
  const ui = _CLAYDO_MODE_UI[mode] || _CLAYDO_MODE_UI.ask;

  const sub = document.getElementById('claydo-subtitle');
  if (sub) sub.textContent = ui.subtitle;
  const input = document.getElementById('claydo-input');
  if (input) { input.placeholder = ui.placeholder; input.value = ''; }

  // Persistent header "Home" button: visible in builder modes (the
  // greeting chips scroll out of reach once a draft is generated).
  const home = document.getElementById('claydo-home-btn');
  if (home) home.style.display = mode === 'ask' ? 'none' : '';

  const chips = mode === 'ask'
    ? `<div class="claydo-chips">
         <button class="claydo-chip" onclick="setClaydoMode('prompt')"><span class="claydo-chip-ico">&#x270D;&#xFE0F;</span> Help me write a prompt</button>
         <button class="claydo-chip" data-claydo-act="character-mode" onclick="setClaydoMode('character')"><span class="claydo-chip-ico">&#x1F3AD;</span> Create an agent character</button>
         <button class="claydo-chip" onclick="_claydoOpenBrainstormSeed('')"><span class="claydo-chip-ico">&#x1F4A1;</span> Brainstorm an idea</button>
       </div>`
    : '';
  histDiv.innerHTML = `<div class="claydo-msg bot">${ui.greeting}</div>${chips}`;
  setTimeout(() => document.getElementById('claydo-input')?.focus(), 30);
}

function setClaydoMode(mode) {
  if (!_CLAYDO_MODE_UI[mode] || mode === _claydoMode) return;
  _claydoResetConversation(mode);
  _claydoSaveSession();
}

// The project the user is "in" right now = topmost open, non-minimized
// project modal. Builder modes send it so Claydo grounds drafts in the
// project's name/rules/skills.
function _claydoFocusedProjectId() {
  let best = null, bestZ = -1;
  try {
    for (const [, info] of openModals) {
      if (info && info.projectId && !info.minimized && (info.zIndex || 0) > bestZ) {
        best = info.projectId;
        bestZ = info.zIndex || 0;
      }
    }
  } catch (e) {}
  return best;
}

// Swap the mascot's image between idle / thinking / (future: error,
// answering, celebrating). Updates BOTH the floating FAB and the avatar
// inside the chat modal so the animation is visible regardless of which
// surface the user is looking at. Source files are static stills (idle)
// + animated WebPs (thinking et al.) so a state change is just an
// img.src swap — the browser handles the loop without any JS player.
// State map for the Claydo mascot. Each entry is the image src that gets
// swapped onto the FAB and chat-modal avatar when the matching state is set.
// idle = static-ish ambient pose, thinking = while a question is in flight,
// working = brief "got it!" beat between thinking and idle (currently unused
// but reserved for a future "answer arrived" celebration), error = when the
// stream fails or API errors.
const _CLAYDO_STATE_SRC = {
  idle:     '/assets/claydo-idle.webp',
  thinking: '/assets/claydo-thinking.webp',
  working:  '/assets/claydo-working.webp',
  error:    '/assets/claydo-error.webp',
};
function _setClaydoState(state) {
  const src = _CLAYDO_STATE_SRC[state] || _CLAYDO_STATE_SRC.idle;
  const fabImg = document.querySelector('#claydo-fab img');
  if (fabImg && fabImg.src.split('/').pop() !== src.split('/').pop()) {
    fabImg.src = src;
  }
  const av = document.getElementById('claydo-avatar');
  if (av && av.src.split('/').pop() !== src.split('/').pop()) {
    av.src = src;
  }
}

// The "Claydo is thinking" indicator: one line, letters shimmering in a
// travelling wave. Same mechanic as the chat's Thinking/Working indicator —
// one span per character with a stepped animation-delay, riding the shared
// `act-wave` keyframes. (The old version was a static italic string + an
// ::after that animated `content` through '.', '..', '...' — a non-standard
// trick that grew the line instead of animating in place.)
const _CLAYDO_THINKING_LABEL = 'Claydo is thinking';
function _claydoThinkingEl() {
  const wrap = document.createElement('span');
  wrap.className = 'claydo-thinking';
  _CLAYDO_THINKING_LABEL.split('').forEach((ch, i) => {
    const s = document.createElement('span');
    s.textContent = ch;   // spaces survive: .claydo-thinking span is white-space:pre
    s.style.animationDelay = (i * 0.06).toFixed(2) + 's';
    wrap.appendChild(s);
  });
  return wrap;
}

async function submitClaydo() {
  const input = document.getElementById('claydo-input');
  const send = document.getElementById('claydo-send');
  const histDiv = document.getElementById('claydo-history');
  if (!input || !histDiv || send.disabled) return;
  const question = input.value.trim();
  if (!question) return;

  const mobile = window.innerWidth <= 960;
  // Leave the mobile field editable during the reply. Only Send has to wait.
  input.value = '';
  if (!mobile) input.disabled = true;
  send.disabled = true;
  const epoch = _claydoEpoch;
  const submitSeq = ++_claydoSubmitSeq;
  const stale = () => epoch !== _claydoEpoch;

  _setClaydoState('thinking');

  // User's message
  const userMsg = document.createElement('div');
  userMsg.className = 'claydo-msg user';
  userMsg.textContent = question;
  histDiv.appendChild(userMsg);

  // Bot message div — will be filled with streaming tokens.
  // Starts empty + shows the typing dots; replaced with real text as we go.
  const botMsg = document.createElement('div');
  botMsg.className = 'claydo-msg bot';
  botMsg.appendChild(_claydoThinkingEl());
  histDiv.appendChild(botMsg);
  histDiv.scrollTop = histDiv.scrollHeight;

  // Snapshot prior history (ask: last 6 messages = ~3 exchanges; builder
  // modes carry a longer tail so interview answers survive to the draft —
  // the server caps at 12 either way).
  const historyPayload = _claydoHistory.slice(_claydoMode === 'ask' ? -6 : -12);
  // Push the user's message into history NOW so the next turn sees it even
  // if streaming fails midway.
  _claydoHistory.push({role: 'user', text: question});

  // Accumulate streamed text chunks here so we can render incrementally
  // AND parse markers at the end from the full assembled answer.
  let assembled = '';
  let firstChunk = true;
  let errored = false;
  // Set by the `done` and `error` events. A stream that ends without either
  // (the server restarted, a proxy cut the response) is handled after the
  // read loop (CD4).
  let terminalSeen = false;

  // Rendering `assembled` was previously synchronous on EVERY SSE delta —
  // full innerHTML rebuild (re-parsing the whole reply's markers/markdown
  // from scratch each time, O(n) growing with the reply), a team-card remount
  // scan, and a forced-reflow scrollTop read, all on the main thread. A
  // multi-token-per-second stream turned that into a near-continuous run of
  // heavy synchronous work, which is what "the whole app lags while Claydo is
  // thinking, and hardware back is slow" actually was: the main thread was
  // busy, not blocked by any single long task, so nothing else — including a
  // popstate handler — got a turn. Collapse to at most one DOM render per
  // animation frame regardless of chunk rate; `assembled` itself stays cheap
  // (a string concat) so no text is ever lost between renders.
  // The last delta and `done` (or `error`) usually arrive in the SAME network
  // read, so a frame queued by that delta would fire AFTER the terminal
  // handler and overwrite its output (the ready card, the error bubble + Retry)
  // with the raw partial render. Every terminal path cancels it first.
  let _renderScheduled = false;
  let _renderRaf = 0;
  function _cancelDeltaRender() {
    if (_renderScheduled) cancelAnimationFrame(_renderRaf);
    _renderScheduled = false;
  }
  function _scheduleDeltaRender() {
    if (_renderScheduled) return;
    _renderScheduled = true;
    _renderRaf = requestAnimationFrame(() => {
      _renderScheduled = false;
      const {cleanText} = _claydoParseMarkers(assembled);
      botMsg.innerHTML = _claydoFormatText(cleanText);
      _claydoMountTeams(botMsg);
      histDiv.scrollTop = histDiv.scrollHeight;
    });
  }

  try {
    const res = await fetch(API_BASE + '/api/guide/stream', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        question,
        history: historyPayload,
        mode: _claydoMode,
        // Ask mode uses it only to list the agents that already exist there, so
        // a team proposal can reuse them; the builder modes also ground in it.
        project_id: _claydoFocusedProjectId(),
      }),
    });
    if (!res.ok || !res.body) {
      const data = await res.json().catch(() => ({}));
      _claydoRenderError(botMsg, data.error || `Request failed (${res.status})`, question);
      errored = true;
      return;
    }

    // Read the SSE stream chunk-by-chunk via the body's ReadableStream.
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      buf += decoder.decode(value, {stream: true});
      // SSE events are `data: {...}\n\n` — split on double-newline.
      let nl;
      while ((nl = buf.indexOf('\n\n')) !== -1) {
        const event = buf.slice(0, nl);
        buf = buf.slice(nl + 2);
        const dataLine = event.split('\n').find(l => l.startsWith('data: '));
        if (!dataLine) continue;
        let payload;
        try { payload = JSON.parse(dataLine.slice(6)); } catch { continue; }
        if (payload.type === 'delta') {
          if (firstChunk) {
            botMsg.innerHTML = '';
            firstChunk = false;
          }
          assembled += payload.text || '';
          // Render the assembled-so-far with markers stripped (they'll be
          // dispatched on `done`). Light formatting matches non-streaming path.
          // Batched to one paint per frame — see _scheduleDeltaRender above.
          _scheduleDeltaRender();
        } else if (payload.type === 'error') {
          terminalSeen = true;
          _cancelDeltaRender();
          if (stale()) return;
          // Older servers discard stdout diagnostics on a nonzero CLI exit.
          // Keep the quota/auth message already streamed instead of hiding it.
          const message = /^claude exit \d+$/.test(payload.message || '') && assembled.trim()
            ? assembled.trim() : (payload.message || 'Claydo errored');
          _claydoRenderError(botMsg, message, question);
          errored = true;
          return;
        } else if (payload.type === 'done') {
          terminalSeen = true;
          _cancelDeltaRender();
          // The conversation this answered was reset while it streamed. Its
          // bubble is gone; pushing the answer would make it the first entry
          // of the NEW conversation, run its goto/open-modal actions and save
          // it into the session.
          if (stale()) return;
          // Final assembled answer — use it as ground truth in case any
          // delta got dropped. Then parse markers and dispatch.
          const finalText = (payload.answer || assembled).trim();
          const {cleanText, actions} = _claydoParseMarkers(finalText);
          botMsg.innerHTML = _claydoFormatText(cleanText);
          _claydoMountTeams(botMsg);
          // Store the cleaned text (NO markers) so Claydo's next turn doesn't
          // re-emit the same highlights from seeing them in its own prior reply.
          // The ready-card kind rides along. The stored text has its markers
          // stripped on purpose (so Claydo does not re-emit its own
          // highlights next turn), which also means a restore cannot re-derive
          // "this reply had a draft to save" from the text alone.
          const _ready = (actions.find(
            (x) => x.kind === 'prompt-ready' || x.kind === 'character-ready') || {}).kind || '';
          // MC-990: same "stored text has markers stripped" rationale — carry
          // only the boolean, keyed off the triggering user message (this
          // turn's `question`), never re-derived from replayed marker text.
          const _brainstormOffer = actions.some((x) => x.kind === 'brainstorm-offer');
          // Lesson chip: same rule. Only the registered lesson id rides along, and
          // only a click on the chip launches anything (_claydoRunAction ignores it).
          const _lessonOffer = (actions.find((x) => x.kind === 'lesson' && window.LearnEngine
            && window.LearnEngine.hasLesson(x.id)) || {}).id || '';
          _claydoHistory.push({role: 'assistant', text: cleanText, ready: _ready, brainstormOffer: _brainstormOffer, lessonOffer: _lessonOffer});
          const histCap = _claydoMode === 'ask' ? 12 : 24;
          if (_claydoHistory.length > histCap) {
            _claydoHistory = _claydoHistory.slice(-histCap);
          }
          _claydoDispatchActions(actions);
          _claydoRenderReadyCard(botMsg, actions, cleanText);
          _claydoRenderBrainstormChip(botMsg, actions, question);
          _claydoRenderLessonChip(botMsg, _lessonOffer);
          _claydoSaveSession();
        }
      }
    }
    if (!terminalSeen && !stale()) {
      // Without this the bubble kept "Claydo is thinking" (or a partial
      // answer) for good while the input came back, so it read as still
      // working; and the next question left two user turns in a row in the
      // history. Retry drops the unanswered turn.
      _cancelDeltaRender();
      _claydoRenderError(botMsg, 'The answer was cut off.', question);
      errored = true;
    }
  } catch (e) {
    _cancelDeltaRender();
    if (!stale()) {
      _claydoRenderError(botMsg, 'Network error: ' + (e.message || e), question);
      errored = true;
    }
  } finally {
    input.disabled = false;
    send.disabled = false;
    // A newer question (asked after a close and reopen) owns the mascot and
    // the focus now; this one only had to give its own composer back.
    if (submitSeq !== _claydoSubmitSeq) return;
    if (!mobile) input.focus();
    histDiv.scrollTop = histDiv.scrollHeight;
    // On error: hold the confused/error pose for ~3s so the user notices,
    // then revert to idle. On success: revert immediately. The errored
    // flag was set in the catch / payload-error branches above.
    if (errored) {
      _setClaydoState('error');
      setTimeout(() => _setClaydoState('idle'), 3000);
    } else {
      _setClaydoState('idle');
    }
  }
}

// Render an error in the bot message slot with a Retry button. The retry
// pops the failed user message back out of _claydoHistory + the input box
// so the user just clicks Send again (or edits the question first).
function _claydoRenderError(botMsg, message, originalQuestion) {
  botMsg.innerHTML = '';
  botMsg.classList.remove('bot'); botMsg.classList.add('error');
  const msg = document.createElement('div');
  msg.textContent = message;
  botMsg.appendChild(msg);
  const retry = document.createElement('button');
  retry.className = 'claydo-retry-btn';
  retry.textContent = 'Retry';
  retry.onclick = () => {
    // Drop the failed user message from history (we pushed it pre-fetch).
    if (_claydoHistory.length && _claydoHistory[_claydoHistory.length - 1].role === 'user') {
      _claydoHistory.pop();
    }
    // Refill the input so the user can edit if they want, then resubmit.
    const input = document.getElementById('claydo-input');
    if (input) {
      input.value = originalQuestion;
      input.focus();
    }
    // Remove the error bubble so it doesn't pile up on retry.
    botMsg.remove();
  };
  botMsg.appendChild(retry);
}

// Parse [clayrune:goto view="..."], [clayrune:open-modal project="..."],
// [clayrune:highlight selector="..." duration=N] markers out of Claydo's
// reply, plus the builder handoffs [clayrune:prompt-ready] and
// [clayrune:character-ready name="..."], plus the MC-990 Brainstorm offer
// [clayrune:brainstorm-offer] (docs/BRAINSTORM_HANDOFF_SPEC.md §1). Returns
// the cleaned text + an array of action objects to dispatch. The ready and
// offer markers deliberately carry no payload — the ready markers' artifact
// is the reply's last fenced block; the offer marker only shows a chip.
function _claydoParseMarkers(raw) {
  const actions = [];
  const re = /\[clayrune:(goto|open-modal|highlight|prompt-ready|character-ready|brainstorm-offer|lesson)(\s+[^\]]+)?\]/g;
  const cleanText = raw.replace(re, (_match, kind, attrs) => {
    const out = {kind};
    // Parse key="value" pairs (also accept key=value for unquoted nums).
    const attrRe = /(\w+)=(?:"([^"]*)"|(\d+))/g;
    let m;
    while ((m = attrRe.exec(attrs || '')) !== null) {
      out[m[1]] = m[2] !== undefined ? m[2] : m[3];
    }
    actions.push(out);
    return '';
  });
  return {cleanText: cleanText.trim(), actions};
}

function _claydoDispatchActions(actions) {
  if (!actions.length) return;
  // Stagger by 300ms so the user can follow what's happening.
  let delay = 0;
  for (const a of actions) {
    setTimeout(() => _claydoRunAction(a), delay);
    delay += 350;
  }
}

function _claydoRunAction(a) {
  try {
    if (a.kind === 'goto' && a.view) {
      if (typeof sidebarNav === 'function') sidebarNav(a.view);
    } else if (a.kind === 'open-modal' && a.project) {
      if (typeof openProjectModal === 'function') openProjectModal(a.project);
    } else if (a.kind === 'highlight' && a.selector) {
      const el = document.querySelector(a.selector);
      if (!el) return;
      const dur = parseInt(a.duration, 10) || 2500;
      el.classList.add('clayrune-highlight');
      try { el.scrollIntoView({behavior: 'smooth', block: 'center'}); } catch {}
      setTimeout(() => el.classList.remove('clayrune-highlight'), dur);
    }
  } catch (e) {
    console.warn('Claydo action failed:', a, e);
  }
}

// Light markdown-ish formatting for Claydo's text. Fenced blocks become
// <pre> (the builder modes deliver their artifact in one); the prose gets
// bold + inline code + preserved newlines. Strip any HTML the agent might
// emit (defense in depth). While a fence is still streaming (odd count),
// the open tail renders as <pre> too — settles correctly at `done`.
function _claydoFormatText(s) {
  // A ```mc:team``` proposal becomes the editable team card (team-card.js),
  // tokenised out first so the fence splitter below never shreds its JSON.
  const _teams = [];
  s = String(s).replace(/```[ \t]*mc:team[^\n]*\n([\s\S]*?)```/g, (m, body) => {
    _teams.push(body);
    return '@@CLTeam' + (_teams.length - 1) + '@@';
  });
  const segs = String(s).split(/```(?:[\w-]+)?\n?/);
  let out = '';
  for (let i = 0; i < segs.length; i++) {
    if (i % 2 === 1) {
      out += '<pre class="claydo-code">' + esc(segs[i].replace(/\n$/, '')) + '</pre>';
    } else {
      out += esc(segs[i])
        .replace(/`([^`]+)`/g, '<code>$1</code>')
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\n/g, '<br>');
    }
  }
  return out.replace(/@@CLTeam(\d+)@@/g, (m, i) => (typeof window.teamCardPlaceholderHTML === 'function')
    ? window.teamCardPlaceholderHTML(_teams[+i], '')
    : '<pre class="claydo-code">' + esc(_teams[+i]) + '</pre>');
}

// Mount any team cards a reply just rendered, grounded in the project the user
// is in (a reuse or a hire needs one).
function _claydoMountTeams(el) {
  if (el && typeof window.mountTeamCards === 'function') {
    window.mountTeamCards(el, { projectId: _claydoFocusedProjectId() || '' });
  }
}

// ── Builder handoff: ready cards, insert/copy, save panel ─────────────────

// The artifact = the LAST fenced block in the cleaned reply (the briefs'
// output contract). Never sourced from marker attrs.
function _claydoLastFenced(text) {
  const re = /```(?:[\w-]+)?\n([\s\S]*?)```/g;
  let m, last = null;
  while ((m = re.exec(text)) !== null) last = m[1];
  return last ? last.trim() : null;
}

function _claydoRenderReadyCard(botMsg, actions, cleanText) {
  const ready = actions.find(a => a.kind === 'prompt-ready' || a.kind === 'character-ready');
  if (!ready) return;
  const artifact = _claydoLastFenced(cleanText);
  if (!artifact) return;  // marker without a fenced draft — nothing to hand off

  const card = document.createElement('div');
  card.className = 'claydo-ready-card';

  const mkBtn = (label, cls, onClick) => {
    const b = document.createElement('button');
    b.className = 'claydo-ready-btn' + (cls ? ' ' + cls : '');
    b.innerHTML = label;
    b.onclick = onClick;
    card.appendChild(b);
    return b;
  };

  const kind = ready.kind === 'prompt-ready' ? 'prompt' : 'character';
  mkBtn('&#x270E; Open in editor', 'accent',
        () => _claydoOpenEditor(kind, artifact, ready.name || ''));
  if (kind === 'prompt') {
    const pid = _claydoFocusedProjectId();
    if (pid) {
      mkBtn('&#8594; Insert into project chat', '',
            () => _claydoInsertIntoProject(pid, artifact));
    }
    mkBtn('Copy prompt', '', (e) => _claydoCopy(artifact, e.target));
  } else {
    mkBtn('&#x1F4BE; Save character&hellip;', '',
          () => _claydoOpenSavePanel(artifact, ready.name || ''))
      .dataset.claydoAct = 'save-character';
    mkBtn('Copy', '', (e) => _claydoCopy(artifact, e.target));
  }
  botMsg.appendChild(card);
}

// ── MC-990: Brainstorm handoff — offer chip + seed composer ────────────────
// docs/BRAINSTORM_HANDOFF_SPEC.md §1. Same chip both ways in (the always-
// visible greeting chip and the [clayrune:brainstorm-offer] context offer)
// so there is exactly one entry point to keep working.

function _claydoRenderBrainstormChip(botMsg, actions, triggeringMessage) {
  if (!actions.some(a => a.kind === 'brainstorm-offer')) return;
  const chip = document.createElement('button');
  chip.className = 'claydo-chip claydo-brainstorm-offer-chip';
  chip.innerHTML = '<span class="claydo-chip-ico">&#x1F4A1;</span> Brainstorm an idea';
  chip.onclick = () => _claydoOpenBrainstormSeed(triggeringMessage || '');
  botMsg.appendChild(chip);
}

// Learn lesson chip (docs/TUTORIALS_SPEC.md). The marker names a lesson id; it
// is honoured only if the id is registered in LearnEngine, and it never launches
// anything by itself. The click is the user's, and starts the same lesson the
// hub, the Floor header and the first-open offer start.
function _claydoRenderLessonChip(botMsg, lessonId) {
  if (!lessonId || !window.LearnEngine || !window.LearnEngine.hasLesson(lessonId)) return;
  const chip = document.createElement('button');
  chip.className = 'claydo-chip claydo-lesson-chip';
  chip.dataset.lesson = lessonId;
  chip.textContent = window.LearnEngine.lessonChip(lessonId);
  chip.onclick = () => window.LearnEngine.start(lessonId, 'claydo');
  botMsg.appendChild(chip);
}

// Editable "Start Brainstorm" seed composer. Carries ONLY the triggering
// user message (never Claydo's history, its own answer, or hidden project
// context — spec §1). Submitting dispatches a fresh global:brainstorm
// session into the reserved Ideas workspace through the normal agent-
// dispatch endpoint; a failure re-opens this same panel with the seed
// intact and a specific error, never a silently retried or lost draft.
function _claydoOpenBrainstormSeed(seedText) {
  const content = document.querySelector(`[data-modal-id="__claydo"] .modal-content`)
    || document.getElementById('claydo-history')?.parentElement;
  if (!content) return;
  if (getComputedStyle(content).position === 'static') content.style.position = 'relative';
  content.querySelector('.claydo-brainstorm-panel')?.remove();

  const provs = (_agentProviders || []).filter(x => x.installed);
  const providerRow = provs.length > 1 ? `
      <label for="claydo-brainstorm-provider">Provider</label>
      <select id="claydo-brainstorm-provider">
        ${provs.map(x => `<option value="${esc(x.name)}">${esc(x.display_name)}</option>`).join('')}
      </select>` : '';

  const panel = document.createElement('div');
  panel.className = 'claydo-save-panel claydo-brainstorm-panel';
  panel.innerHTML = `
    <div class="claydo-save-inner">
      <div class="claydo-save-title">Start Brainstorm</div>
      <div class="claydo-save-scroll">
      <label for="claydo-brainstorm-seed">Idea</label>
      <textarea id="claydo-brainstorm-seed" class="claydo-save-voice" spellcheck="true" rows="6"
        placeholder="Describe the idea you want to explore&hellip;">${esc(seedText)}</textarea>
      ${providerRow}
      </div>
      <div class="claydo-save-err" id="claydo-brainstorm-err" style="display:none"></div>
      <div class="claydo-save-actions">
        <button class="claydo-ready-btn" id="claydo-brainstorm-cancel">Cancel</button>
        <button class="claydo-ready-btn accent" id="claydo-brainstorm-go">Start Brainstorm</button>
      </div>
    </div>`;
  content.appendChild(panel);

  panel.querySelector('#claydo-brainstorm-cancel').onclick = () => panel.remove();
  panel.addEventListener('mousedown', (e) => { if (e.target === panel) panel.remove(); });

  const seedEl = panel.querySelector('#claydo-brainstorm-seed');
  const errEl = panel.querySelector('#claydo-brainstorm-err');
  const goBtn = panel.querySelector('#claydo-brainstorm-go');
  const showErr = (msg) => { errEl.textContent = msg; errEl.style.display = 'block'; };

  goBtn.onclick = async () => {
    const text = seedEl.value.trim();
    if (!text) { showErr('Describe the idea first.'); seedEl.focus(); return; }
    errEl.style.display = 'none';
    goBtn.disabled = true;
    goBtn.textContent = 'Starting…';
    const providerSel = panel.querySelector('#claydo-brainstorm-provider');
    try {
      await _claydoDispatchBrainstorm(text, providerSel ? providerSel.value : '');
      panel.remove();
    } catch (e) {
      // Errors keep the seed intact — the panel stays open (spec §1).
      showErr(e.message || 'Could not start Brainstorm.');
      goBtn.disabled = false;
      goBtn.textContent = 'Start Brainstorm';
    }
  };
  setTimeout(() => seedEl.focus(), 30);
}

// Reserved id (mc/blueprints/guide_routes.py IDEAS_WORKSPACE_ID). Leading
// underscore is deliberate -- every id-slugifier in this repo strips
// leading/trailing underscores from a user-typed project name, so this can
// never collide with a project the user names "Ideas" (MC-990 D1: a plain
// 'ideas' id did collide, and silently sent Brainstorm sessions into the
// user's real project instead).
const IDEAS_WORKSPACE_ID = '_ideas';

// Dispatch global:brainstorm into the reserved Ideas workspace through the
// SAME /api/project/<id>/agent/dispatch route every other dispatch in the
// app uses — no special-case backend path for Claydo. Throws on failure so
// the composer above can show the error and keep the panel open.
async function _claydoDispatchBrainstorm(seedText, provider) {
  // Verify the reserved id is actually the Ideas workspace before sending a
  // real idea there -- belt-and-suspenders alongside the id no longer being
  // producible by any name a user types (MC-990 D1).
  const projects = await fetch(API_BASE + '/api/projects').then((r) => r.json()).catch(() => null);
  const list = Array.isArray(projects) ? projects : [];
  const ideasRecord = list.find((p) => p && p.id === IDEAS_WORKSPACE_ID);
  if (!ideasRecord || !ideasRecord._is_ideas_workspace) {
    throw new Error('Ideas workspace not found or not marked as reserved -- refusing to start Brainstorm here.');
  }

  const body = { task: seedText, source: 'ui', character: 'global:brainstorm' };
  if (provider) body.provider = provider;
  const res = await fetch(API_BASE + '/api/project/' + IDEAS_WORKSPACE_ID + '/agent/dispatch', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.ok) {
    throw new Error(data.error || `Could not start Brainstorm (${res.status})`);
  }
  const sessionId = data.session_id;

  // Populate the SAME caches dispatchAgent() populates on success
  // (resume-preview.js) so the Ideas project modal we're about to open shows
  // the running chat immediately instead of an empty "0 conversations"
  // dispatch screen while waiting for the next /agent/status poll.
  if (sessionId && typeof agentHistory !== 'undefined') {
    const startedAt = new Date().toISOString();
    agentOutputBuffers[sessionId] = [];
    agentServerLines[sessionId] = 0;
    agentStatusCache[sessionId] = { status: 'running', task: seedText, projectId: IDEAS_WORKSPACE_ID, startedAt,
      claudeSessionId: '', providerSessionId: '', incognito: false, provider: provider || '', character: null };
    agentHistory.unshift({ projectId: IDEAS_WORKSPACE_ID, sessionId, projectName: 'Ideas', task: seedText,
      status: 'running', startedAt, resumedFrom: null, incognito: false, provider: provider || '', character: null });
    activeAgentTab[IDEAS_WORKSPACE_ID] = sessionId;
    delete agentConvNew[IDEAS_WORKSPACE_ID];
    if (typeof upsertConversationCache === 'function') {
      upsertConversationCache(IDEAS_WORKSPACE_ID, '', seedText, 'running',
        { mcSessionId: sessionId, providerSessionId: '', provider: provider || '', live: true, character: null });
    }
  }

  if (typeof closeModalById === 'function') closeModalById('__claydo');
  if (typeof openProjectModal === 'function') openProjectModal(IDEAS_WORKSPACE_ID);
  if (sessionId && typeof connectAgentStream === 'function') connectAgentStream(IDEAS_WORKSPACE_ID, sessionId);
}

// Roomy editable view of the artifact — the in-bubble <pre> is cramped.
// Opens as its OWN top-level modal window (draggable/snappable via the
// app's modal system), not an overlay inside the Claydo modal, so it
// starts large and can be moved/resized independently. The handoff
// actions read the EDITED text so tweaks carry through to insert/save/copy.
function _claydoOpenEditor(kind, artifact, suggestedName) {
  const isPrompt = kind === 'prompt';
  const modalId = '__claydo_editor';
  if (openModals.has(modalId)) closeModalById(modalId);  // replace any open one

  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content claydo-editor-content';
  // Clamp to the actual viewport (desktop too) — _clampModalSize only
  // shrinks on mobile, leaving a fixed 760x720 that overflows small laptops.
  content.style.width = Math.min(760, Math.floor(window.innerWidth * 0.94)) + 'px';
  content.style.height = Math.min(720, Math.floor(window.innerHeight * 0.86)) + 'px';
  content.innerHTML = `
    <div class="modal-header" style="display:flex;align-items:center;justify-content:space-between;padding:14px 22px 12px 24px">
      <div style="font-size:14px;font-weight:700;color:var(--text)">${isPrompt ? 'Prompt' : 'Character'} &mdash; editor</div>
      <div class="modal-window-controls" style="position:static;display:flex;gap:4px;align-items:center">
        <button class="claydo-zoom-btn" data-act="zoom-out" title="Smaller text">A&minus;</button>
        <button class="claydo-zoom-btn" data-act="zoom-in" title="Larger text">A+</button>
        <button class="modal-close" data-act="close" title="Close" style="margin-left:4px">&#10005;</button>
      </div>
    </div>
    <div class="claydo-editor-body">
      <textarea class="claydo-editor-text" spellcheck="false"></textarea>
    </div>
    <div class="claydo-editor-footer">
      <button class="claydo-ready-btn" data-act="copy">Copy</button>
      ${isPrompt
        ? `<button class="claydo-ready-btn accent" data-act="insert">&#8594; Insert into project chat</button>`
        : `<button class="claydo-ready-btn accent" data-act="save">&#x1F4BE; Save character&hellip;</button>`}
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);

  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);

  const ta = content.querySelector('.claydo-editor-text');
  ta.value = artifact;  // .value (not innerHTML) — no escaping pitfalls

  // Text-size controls. Ctrl+scroll already zooms any modal, but it's
  // undiscoverable — give explicit buttons that drive the same path.
  let zoom = 14;
  const applyZoom = () => {
    if (typeof window.applyModalZoom === 'function') window.applyModalZoom(win, zoom);
    else ta.style.fontSize = zoom + 'px';
  };
  applyZoom();
  content.querySelector('[data-act="zoom-out"]').onclick = () => { zoom = Math.max(9, zoom - 1); applyZoom(); ta.focus(); };
  content.querySelector('[data-act="zoom-in"]').onclick = () => { zoom = Math.min(28, zoom + 1); applyZoom(); ta.focus(); };

  const close = () => closeModalById(modalId);
  content.querySelector('[data-act="close"]').onclick = close;
  content.querySelector('[data-act="copy"]').onclick = (e) => _claydoCopy(ta.value, e.target);
  const insertBtn = content.querySelector('[data-act="insert"]');
  if (insertBtn) insertBtn.onclick = () => {
    const pid = _claydoFocusedProjectId();
    if (!pid) { _claydoCopy(ta.value, null); _claydoBotNote('No project chat open — copied to clipboard instead.'); return; }
    _claydoInsertIntoProject(pid, ta.value);
    close();
  };
  const saveBtn = content.querySelector('[data-act="save"]');
  if (saveBtn) saveBtn.onclick = () => { const t = ta.value; close(); _claydoOpenSavePanel(t, suggestedName); };
  setTimeout(() => ta.focus(), 40);
}

// Drop the prompt into the focused project modal's chat box (the
// agent-followup-<sessionId> textarea). Falls back to clipboard when the
// modal/box isn't there.
function _claydoInsertIntoProject(pid, text) {
  let modalEl = null, modalId = null;
  try {
    for (const [id, info] of openModals) {
      if (info && info.projectId === pid && !info.minimized && info.element) {
        modalEl = info.element;
        modalId = id;
        break;
      }
    }
  } catch (e) {}
  const ta = modalEl ? modalEl.querySelector('textarea[id^="agent-followup-"]') : null;
  if (!ta) {
    _claydoCopy(text, null);
    _claydoBotNote('Couldn\'t find the project chat box — the prompt is on your clipboard instead.');
    return;
  }
  ta.value = text;
  ta.dispatchEvent(new Event('input', {bubbles: true}));  // autosize + value-preserve hooks
  if (modalId && typeof focusModal === 'function') focusModal(modalId);
  ta.focus();
}

function _claydoCopy(text, btn) {
  const done = () => {
    if (btn && btn.textContent !== undefined) {
      const t = btn.textContent;
      btn.textContent = 'Copied ✓';
      setTimeout(() => { btn.textContent = t; }, 1500);
    }
  };
  const fallback = () => {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); } catch (e) {}
    ta.remove();
    done();
  };
  try {
    navigator.clipboard.writeText(text).then(done, fallback);
  } catch (e) {
    fallback();
  }
}

// Append a small bot-side note bubble (save confirmations, fallbacks).
function _claydoBotNote(html) {
  const histDiv = document.getElementById('claydo-history');
  if (!histDiv) return;
  const d = document.createElement('div');
  d.className = 'claydo-msg bot';
  d.innerHTML = html;
  histDiv.appendChild(d);
  histDiv.scrollTop = histDiv.scrollHeight;
}

// ── Save-character panel — overlay inside the Claydo modal ────────────────
// Inputs numbered top-down, single accent action button (the multi-input
// modal convention).

// A "## Voice" section, own heading through the next top-level "## "
// heading or end of string. Shared by the extractor (pull one already in the
// draft, so a regenerate replaces rather than duplicates) and the merger
// (fold the generated/edited section back into body before Save).
const _CLAYDO_VOICE_RE = /\n?##\s*Voice\b[\s\S]*?(?=\n##\s|$)/i;

function _claydoExtractVoiceSection(body) {
  const src = (body || '').replace(/\r\n/g, '\n');
  const m = src.match(_CLAYDO_VOICE_RE);
  if (!m) return {rest: src, voice: ''};
  const voice = m[0].replace(/^\n/, '').trim();
  const rest = (src.slice(0, m.index) + src.slice(m.index + m[0].length)).replace(/\s+$/, '');
  return {rest, voice};
}

function _claydoMergeVoiceSection(restBody, voiceText) {
  const rest = (restBody || '').replace(/\s+$/, '');
  const voice = (voiceText || '').trim();
  if (!voice) return rest;
  return (rest ? rest + '\n\n' : '') + voice + '\n';
}

function _claydoOpenSavePanel(artifact, suggestedName) {
  // Prefill from the artifact's frontmatter; the body is what's below it.
  let name = suggestedName || '', description = '', rawBody = artifact;
  const fm = artifact.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
  if (fm) {
    rawBody = artifact.slice(fm[0].length).trim();
    const nm = fm[1].match(/^name:\s*(.+)$/m);
    // /m so `^` matches at the start of ANY frontmatter line -- without it this
    // only ever fired when `description:` was the FIRST line, which the
    // documented name-then-description order (docs/PROMPT_BUILDER_DESIGN.md)
    // never is, so the field came up blank on every real hand-off. `$(?![\s\S])`
    // keeps the terminator anchored to the END OF THE BLOCK, not end-of-line,
    // so a description that wraps onto continuation lines still matches whole.
    const dm = fm[1].match(/^description:\s*([\s\S]*?)(?=\r?\n[a-zA-Z_-]+\s*:|$(?![\s\S]))/m);
    if (nm) name = nm[1].trim().replace(/^["']|["']$/g, '');
    if (dm) description = dm[1].replace(/\s*\r?\n\s+/g, ' ').trim().replace(/^["']|["']$/g, '');
  }
  if (!name) name = 'my-character';

  // MC-943: the hire flow generates the character's `## Voice` section here,
  // in the same save step as name/description — not as a later manual edit.
  // Pull any Voice section the draft already carries out of the base body so
  // a regenerate replaces it instead of stacking a second one underneath.
  const {rest: baseBody, voice: existingVoice} = _claydoExtractVoiceSection(rawBody);

  const content = document.querySelector(`[data-modal-id="__claydo"] .modal-content`)
    || document.getElementById('claydo-history')?.parentElement;
  if (!content) return;
  // Anchor the inset:0 overlay to the Claydo modal only (modal-content is
  // position:static globally — don't change the shared class).
  if (getComputedStyle(content).position === 'static') content.style.position = 'relative';
  content.querySelector('.claydo-save-panel')?.remove();

  const pid = _claydoFocusedProjectId();
  const panel = document.createElement('div');
  panel.className = 'claydo-save-panel';
  panel.innerHTML = `
    <div class="claydo-save-inner">
      <div class="claydo-save-title">Save character</div>
      <div class="claydo-save-scroll">
      <label>1. Name</label>
      <input id="claydo-save-name" type="text" spellcheck="false" value="${esc(name)}">
      <label>2. Goes by <span class="claydo-save-hint">(what it calls itself — chosen from the role, edit freely)</span></label>
      <input id="claydo-save-agent-name" type="text" maxlength="32" spellcheck="false" placeholder="choosing…">
      <label>3. Face <span class="claydo-save-hint">(a figure, or any emoji — chosen from the role, edit freely)</span></label>
      <div id="claydo-save-figs" class="persona-fig-row"></div>
      <input id="claydo-save-avatar" type="text" maxlength="40" spellcheck="false" placeholder="choosing…">
      <div class="claydo-save-voice-status" id="claydo-save-identity-status">Choose a suggestion, or fill in both fields above.</div>
      <div class="claydo-save-voice-actions">
        <button type="button" class="claydo-ready-btn" id="claydo-save-identity-gen">Choose name &amp; face</button>
      </div>
      <label>4. Description <span class="claydo-save-hint">(when should the agent use it?)</span></label>
      <input id="claydo-save-desc" type="text" value="${esc(description)}">
      <label>5. Where</label>
      <select id="claydo-save-scope">
        <option value="global">All my projects (global)</option>
      </select>
      <label for="claydo-save-provider">6. Provider <span class="claydo-save-hint">(the engine this agent will run on)</span></label>
      <select id="claydo-save-provider">${_peProviderOptions('')}</select>
      <label for="claydo-save-model">Model / version</label>
      <select id="claydo-save-model" disabled><option value="">Project default — choose a provider to pin a model</option></select>
      <label for="claydo-save-effort">Reasoning effort</label>
      <select id="claydo-save-effort">${_peEffortOptions('')}</select>
      <div class="claydo-save-hint">Default follows the project's settings. These choices apply to the saved agent; this workshop uses Claude.</div>
      <label>7. Voice <span class="claydo-save-hint">(how it sounds — generated from the role, edit freely)</span></label>
      <div class="claydo-save-voice-status" id="claydo-save-voice-status">Not generated yet &mdash; click Generate, or write your own below.</div>
      <textarea id="claydo-save-voice" class="claydo-save-voice" spellcheck="true" rows="7"
        placeholder="## Voice&#10;&#10;Concrete speech habits go here once generated — or write your own."
      >${esc(existingVoice)}</textarea>
      <div class="claydo-save-voice-actions">
        <button type="button" class="claydo-ready-btn" id="claydo-save-voice-regen">Generate voice</button>
      </div>
      </div>
      <div class="claydo-save-err" id="claydo-save-err" style="display:none"></div>
      <div class="claydo-save-actions">
        <button class="claydo-ready-btn" id="claydo-save-cancel">Cancel</button>
        <button class="claydo-ready-btn accent" id="claydo-save-go" disabled>Save character</button>
      </div>
    </div>`;
  content.appendChild(panel);

  const errEl = panel.querySelector('#claydo-save-err');
  const showErr = (msg) => { errEl.textContent = msg; errEl.style.display = 'block'; };
  panel.querySelector('#claydo-save-cancel').onclick = () => panel.remove();
  panel.addEventListener('mousedown', (e) => { if (e.target === panel) panel.remove(); });

  const providerSel = panel.querySelector('#claydo-save-provider');
  const modelSel = panel.querySelector('#claydo-save-model');
  providerSel.onchange = () => {
    // Never carry a model ID from one provider into another provider's CLI.
    modelSel.disabled = !providerSel.value;
    modelSel.innerHTML = providerSel.value ? _peModelOptions('', providerSel.value)
      : '<option value="">Project default — choose a provider to pin a model</option>';
    panel.querySelector('#claydo-save-effort').innerHTML = _peEffortOptions('', providerSel.value);
  };
  modelSel.onchange = () => {
    const effort = panel.querySelector('#claydo-save-effort');
    effort.innerHTML = _peEffortOptions(effort.value, providerSel.value, modelSel.value);
  };
  // Floor can open this before the lazy provider catalog has loaded.
  if (typeof _ensureAgentProviders === 'function') {
    Promise.resolve(_ensureAgentProviders()).then(() => {
      providerSel.innerHTML = _peProviderOptions(providerSel.value);
      panel.querySelector('#claydo-save-effort').innerHTML = _peEffortOptions('', providerSel.value);
    }).catch(() => showErr('Could not load providers. Close and reopen to retry, or save with the project default.'));
  }

  // Populate the "Where" dropdown with every project (value = project id),
  // not just the focused one. Default to the focused project if there is
  // one, else global. Project scope writes to <that project>/.claude/agents/.
  const scopeSel = panel.querySelector('#claydo-save-scope');
  (async () => {
    try {
      const res = await fetch(API_BASE + '/api/projects');
      const list = await res.json();
      if (Array.isArray(list)) {
        for (const p of list) {
          if (!p || !p.id) continue;
          const opt = document.createElement('option');
          opt.value = p.id;
          opt.textContent = p.name || p.id;
          scopeSel.appendChild(opt);
        }
        if (pid) scopeSel.value = pid;
      }
    } catch (e) {}
  })();

  const goBtn = panel.querySelector('#claydo-save-go');

  // Voice and identity generation can each be in flight from their own
  // button (see below) and Save must wait for whichever is running — a fast
  // click mid-generation could save a hire with a half-written voice or a
  // blank name/face nobody saw finish. Each holds the button disabled for as
  // long as it is running; Save re-enables once nothing is left pending.
  // Neither starts pending until its button is clicked, so Save opens
  // enabled (below) rather than waiting on generation that hasn't started.
  let _genPending = 0;
  const _beginGen = () => { _genPending++; goBtn.disabled = true; };
  const _endGen = () => { _genPending = Math.max(0, _genPending - 1); if (!_genPending) goBtn.disabled = false; };

  // ── Voice generation (MC-943) ─────────────────────────────────────────
  // Used to run automatically on open ("singular flow" — no separate click
  // needed, unlike the post-hoc self-naming/self-facing pickers in the
  // persona editor). /api/characters/voice is now human-proof-gated
  // server-side (MC-995): auto-firing it on every open popped a passcode
  // prompt nobody asked for, and every opened-then-abandoned panel burned an
  // attempt out of the guard's shared ten-per-window budget (Fenn R3) — so
  // this now only ever runs from an explicit click on Generate.
  const voiceStatusEl = panel.querySelector('#claydo-save-voice-status');
  const voiceTa = panel.querySelector('#claydo-save-voice');
  const regenBtn = panel.querySelector('#claydo-save-voice-regen');
  const setVoiceStatus = (msg, isErr) => {
    voiceStatusEl.textContent = msg;
    voiceStatusEl.classList.toggle('err', !!isErr);
  };
  const runVoiceGen = async () => {
    regenBtn.disabled = true;
    _beginGen();
    setVoiceStatus('Writing a voice for this role…', false);
    const descNow = panel.querySelector('#claydo-save-desc').value.trim() || description;
    try {
      const result = await humanProofFetch(API_BASE + '/api/characters/voice', {
        method: 'POST',
        body: JSON.stringify({description: descNow, body: baseBody}),
      }, {
        title: 'Generate voice',
        description: 'Re-enter your dashboard passcode to generate a voice for this role.',
      });
      if (result === null) {
        setVoiceStatus('Cancelled — write one by hand, or click Generate again.', false);
        return;
      }
      if (!result.ok) throw new Error((result.body && result.body.error) || `voice generation failed (${result.status})`);
      voiceTa.value = result.body.voice || '';
      setVoiceStatus('Generated — edit freely before saving.'
        + (_pickedByLine(result.body) ? ' ' + _pickedByLine(result.body) : ''), false);
    } catch (e) {
      // Fail gracefully: an honest message, an empty/editable field, and a
      // hire that still completes — never a silent generic block, never a
      // blocked Save.
      setVoiceStatus('Could not generate a voice (' + (e.message || e)
        + '). Write one by hand, or try Generate again.', true);
    } finally {
      regenBtn.disabled = false;
      _endGen();
    }
  };
  regenBtn.onclick = runVoiceGen;

  // ── Identity suggestion (MC-871 defect B) ────────────────────────────
  // Same auto-on-open history and same MC-995 gating problem as Voice above
  // (Fenn R3) — now fires only from the Choose name & face button.
  // /api/characters/identity never comes back empty (it falls back to a
  // deterministic, roster-deduped pick rather than a blank), so this never
  // needs its own error state — just fill the fields once it answers, same
  // as Voice.
  const identityStatusEl = panel.querySelector('#claydo-save-identity-status');
  const identityGenBtn = panel.querySelector('#claydo-save-identity-gen');
  const agentNameInput = panel.querySelector('#claydo-save-agent-name');
  const avatarInput = panel.querySelector('#claydo-save-avatar');
  const figsRow = panel.querySelector('#claydo-save-figs');
  const setChosenFace = (v) => {
    avatarInput.value = v;
    figsRow.querySelectorAll('.pe-fig').forEach(
      (e) => e.classList.toggle('sel', e.dataset.face === v));
  };
  (async () => {
    let figs = [];
    try {
      const r = await fetch(API_BASE + '/api/avatars');
      figs = (await r.json()).figures || [];
    } catch (e) { /* the picker just stays empty; typing an emoji still works */ }
    if (!figs.length) return;
    figsRow.innerHTML = figs.map((n) => {
      const v = 'fig:' + n;
      // Honour a face already chosen: /api/characters/identity and /api/avatars
      // race, and when identity answers FIRST this innerHTML rebuild would wipe
      // the `sel` class setChosenFace had just applied -- leaving the suggested
      // face in the text field with no chip showing as picked.
      const sel = v === avatarInput.value ? ' sel' : '';
      return `<button type="button" class="pe-fig${sel}" data-face="${esc(v)}"
        title="${esc(n)}">${window.avatarHTML(v, 38)}</button>`;
    }).join('');
    figsRow.querySelectorAll('.pe-fig').forEach((b) => {
      b.onclick = () => setChosenFace(b.dataset.face);
    });
  })();
  const runIdentityGen = async () => {
    identityGenBtn.disabled = true;
    _beginGen();
    identityStatusEl.classList.remove('err');
    identityStatusEl.textContent = 'Choosing a name and a face for this role…';
    const descNow = panel.querySelector('#claydo-save-desc').value.trim() || description;
    try {
      const result = await humanProofFetch(API_BASE + '/api/characters/identity', {
        method: 'POST',
        body: JSON.stringify({
          description: descNow, body: baseBody,
          scope: scopeSel.value === 'global' ? 'global' : 'project',
          project_id: scopeSel.value === 'global' ? null : scopeSel.value,
        }),
      }, {
        title: 'Choose name & face',
        description: 'Re-enter your dashboard passcode to choose a name and face for this role.',
      });
      if (result === null) {
        identityStatusEl.textContent = 'Cancelled — set them by hand, or click Choose again.';
        return;
      }
      if (!result.ok) throw new Error((result.body && result.body.error) || `identity suggestion failed (${result.status})`);
      agentNameInput.value = result.body.agent_name || '';
      if (result.body.avatar) setChosenFace(result.body.avatar);
      identityStatusEl.textContent = 'Chosen — edit freely before saving.'
        + (_pickedByLine(result.body) ? ' ' + _pickedByLine(result.body) : '');
    } catch (e) {
      // Same non-blocking failure discipline as Voice: an honest message, two
      // empty/editable fields, and a hire that still completes.
      identityStatusEl.textContent = 'Could not choose a name or face ('
        + (e.message || e) + '). Set them by hand.';
      identityStatusEl.classList.add('err');
    } finally {
      identityGenBtn.disabled = false;
      _endGen();
    }
  };
  identityGenBtn.onclick = runIdentityGen;

  // Nothing is generating yet (both are click-triggered now, Fenn R3) — Save
  // opens enabled; the user may hand-fill every field without ever
  // generating anything, same graceful-degradation contract as a failed gen.
  goBtn.disabled = false;

  // CD1: a 409 arms the overwrite for the name and scope that collided, and
  // for nothing else. Armed for the whole panel, retyping the name (or picking
  // another Where) and saving replaced a different existing character with no
  // second warning.
  let overwriteFor = null;
  const goLabel = goBtn.textContent;
  const nameEl = panel.querySelector('#claydo-save-name');
  const whereEl = panel.querySelector('#claydo-save-scope');
  const saveKey = () => nameEl.value.trim().toLowerCase() + '|' + whereEl.value;
  const disarmIfMoved = () => {
    if (overwriteFor !== null && overwriteFor !== saveKey()) { overwriteFor = null; goBtn.textContent = goLabel; }
  };
  nameEl.addEventListener('input', disarmIfMoved);
  whereEl.addEventListener('change', disarmIfMoved);
  goBtn.onclick = async () => {
    const nameVal = panel.querySelector('#claydo-save-name').value.trim().toLowerCase();
    const descVal = panel.querySelector('#claydo-save-desc').value.trim();
    // 'global' → global scope; any other value is a project id.
    const whereVal = panel.querySelector('#claydo-save-scope').value;
    const isGlobal = whereVal === 'global';
    disarmIfMoved();
    const key = saveKey();
    const overwrite = overwriteFor === key;
    if (!/^[a-z0-9][a-z0-9-]{0,63}$/.test(nameVal)) {
      return showErr('Name must be kebab-case: letters, digits, hyphens.');
    }
    if (!descVal) return showErr('Description is required — it tells the agent when to use this character.');
    const body = _claydoMergeVoiceSection(baseBody, voiceTa.value);
    goBtn.disabled = true;
    try {
      // MC-995: creating a character is human-only-gated server-side.
      const result = await humanProofFetch(API_BASE + '/api/characters', {
        method: 'POST',
        body: JSON.stringify({
          name: nameVal, description: descVal, body,
          scope: isGlobal ? 'global' : 'project',
          project_id: isGlobal ? null : whereVal,
          agent_name: agentNameInput.value.trim(),
          avatar: avatarInput.value.trim(),
          provider: providerSel.value,
          model: modelSel.value,
          effort: panel.querySelector('#claydo-save-effort').value,
          overwrite,
        }),
      }, {
        title: 'Create character',
        description: `Re-enter your dashboard passcode to save "${nameVal}".`,
      });
      if (result === null) { goBtn.disabled = false; return; }
      const res = { ok: result.ok, status: result.status };
      const data = result.body;
      if (res.status === 409 && !overwrite) {
        overwriteFor = key;
        goBtn.disabled = false;
        goBtn.textContent = 'Overwrite existing';
        return showErr(`"${nameVal}" already exists in that scope — save again to overwrite.`);
      }
      if (!res.ok) {
        goBtn.disabled = false;
        return showErr(data.error || `Save failed (${res.status})`);
      }
      panel.remove();
      const whereLabel = isGlobal ? 'all projects'
        : (scopeSel.options[scopeSel.selectedIndex]?.textContent || 'project');
      _claydoBotNote(`Saved <strong>${esc(nameVal)}</strong> ✓ (${esc(whereLabel)}). Your agent can use it now — mention <code>@${esc(nameVal)}</code> in chat.`);
    } catch (e) {
      goBtn.disabled = false;
      showErr('Network error: ' + (e.message || e));
    }
  };
  setTimeout(() => panel.querySelector('#claydo-save-name')?.focus(), 30);
}

// ── Persona editor ──────────────────────────────────────────────────────────
// Claydo's interview CREATES a persona; this edits one that already exists.
// Before this, the only way to change a saved persona was to re-run the whole
// interview, retype the same name, and click through the 409 "Overwrite
// existing" collision — which doesn't prefill, so you rewrote it from scratch.
//
// The backend has had PUT + DELETE all along (mc/blueprints/character_routes.py)
// and nothing in static/ called them. This is the missing caller.
//
// NOT editable here, both by backend design: the NAME (it's the file stem and
// the URL identity — PUT can't rename) and the SCOPE (global vs project = which
// directory the file lives in). Changing either means save-as-new + delete-old;
// the dialog says so rather than pretending the fields are live.
// onDone (optional) fires after a successful save or delete, so whichever
// surface opened the editor can refresh itself — the composer picker and the
// Personas panel both need this and neither knows about the other.
// Engine pickers for the persona editor (agent types, docs/AGENT_TYPES_DESIGN.md
// §3). "Default" is the empty value everywhere and it means *unpinned* — the
// project/global setting keeps deciding, exactly as before this existed.
function _peOpts(pairs, cur) {
  return pairs.map(([v, label]) =>
    `<option value="${esc(v)}" ${v === (cur || '') ? 'selected' : ''}>${esc(label)}</option>`
  ).join('');
}

// Provider-aware, unlike the old hardcoded-to-Claude version — reuses
// conversation.js:244 _providerModelChoices (the composer's single source of
// truth for per-provider catalogs), bridged onto window since ES modules
// don't share top-level bindings. An unpinned provider uses the project or
// global preference; no provider is invented when neither is selected.
function _peEffectiveProvider(provider) {
  const pid = _claydoFocusedProjectId();
  const project = typeof allProjects === 'undefined' ? null : allProjects.find(p => p.id === pid);
  return provider || project?.provider || _globalConfig?.default_provider || '';
}

function _peModelOptions(cur, provider) {
  const fn = window._providerModelChoices;
  const resolved = _peEffectiveProvider(provider);
  const rec = (window._agentProvidersList?.() || []).find(p => p.name === resolved);
  const provChoices = fn ? fn(resolved) : [];
  const tiers = Object.keys(rec?.tiers || {}).map(tier => ['tier:' + tier,
    window.EnginePreferences?.modelLabel(rec, 'tier:' + tier) || 'Auto-update ' + tier + ': ' + rec.tiers[tier]]);
  const choices = [['', 'Use project/provider preferences']].concat(tiers, provChoices);
  // A model pinned by hand that we no longer offer must still round-trip;
  // dropping it from the list would silently clear the pin on the next save.
  if (cur && !choices.some(c => c[0] === cur)) choices.push([cur, cur + ' (pinned)']);
  return _peOpts(choices, cur);
}

function _peProviderOptions(cur) {
  const provs = (window._agentProvidersList ? window._agentProvidersList() : [])
    .filter(x => x.installed);
  const choices = [['', 'Default provider']].concat(provs.map(x => [x.name, x.display_name]));
  if (cur && !choices.some(c => c[0] === cur)) choices.push([cur, cur + ' (not installed)']);
  return _peOpts(choices, cur);
}

function _peEffortOptions(cur, provider, model = '') {
  const resolved = _peEffectiveProvider(provider);
  const rec = (window._agentProvidersList?.() || []).find(p => p.name === resolved);
  const choices = [['', 'Use project/provider preferences'], ...(window.EnginePreferences?.effortsFor(rec, model) || rec?.efforts || []).map(value => [value, value])];
  if (cur && !choices.some(([value]) => value === cur)) choices.push([cur, cur + ' (saved pin)']);
  return _peOpts(choices, cur);
}

// Where a persona lives, as a picker rather than a printed fact. Scope used to
// be decided once at creation and be unchangeable forever: a persona written
// into one project could not be promoted to global or handed to another
// project short of retyping the whole thing. Filing decisions get revised.
function _peHomeOptions(scope, projectId) {
  const cur = scope === 'project' ? 'project:' + projectId : 'global';
  const rows = [['global', 'Global — every project']];
  // A project with no folder cannot hold an agents dir, so it cannot be a home.
  // Bare `allProjects`, like every other module reads it: it is a top-level
  // `let` in index.html's classic script, which lives in the global lexical
  // scope and is therefore NOT a property of `window`.
  const projects = (typeof allProjects === 'undefined') ? [] : (allProjects || []);
  for (const p of projects.filter((p) => p.project_path)) {
    rows.push(['project:' + p.id, p.name || p.id]);
  }
  // A home the list does not know about (the project was deleted, or its
  // folder was cleared) must stay visible and selected — otherwise the picker
  // would silently read "Global" over a persona that is not global, and the
  // first Move would be a move nobody asked for.
  if (!rows.some((r) => r[0] === cur)) rows.push([cur, projectId + ' (missing)']);
  return rows.map(([v, label]) =>
    `<option value="${esc(v)}"${v === cur ? ' selected' : ''}>${esc(label)}</option>`).join('');
}

async function openPersonaEditor(projectId, scope, name, onDone) {
  document.querySelector('.persona-editor')?.remove();

  const qs = scope === 'project' && projectId
    ? '?project_id=' + encodeURIComponent(projectId) : '';
  let rec;
  try {
    const res = await fetch(API_BASE + `/api/characters/${encodeURIComponent(scope)}/${encodeURIComponent(name)}` + qs);
    if (!res.ok) throw new Error(`load failed (${res.status})`);
    rec = await res.json();
  } catch (e) {
    alert('Could not load that persona: ' + (e.message || e));
    return;
  }
  // Again, after the await (CD5): a second call that started while this one
  // was loading passed the remove() at the top too, and both would append.
  document.querySelector('.persona-editor')?.remove();

  const panel = document.createElement('div');
  panel.className = 'claydo-save-panel persona-editor';
  panel.innerHTML = `
    <div class="claydo-save-inner persona-editor-inner">
      <div class="claydo-save-title">Edit persona</div>
      <div class="pe-scroll">
      <label>Name <span class="claydo-save-hint">(fixed — it identifies the file)</span></label>
      <input id="pe-name" type="text" value="${esc(rec.name || name)}" disabled>
      <label>Goes by <span class="claydo-save-hint">(what it calls itself — leave blank and it stays "${esc(rec.name || name)}")</span></label>
      <div class="persona-name-row">
        <input id="pe-agent-name" type="text" maxlength="32" spellcheck="false"
          value="${esc(rec.agent_name || '')}" placeholder="unnamed">
        <button type="button" class="claydo-ready-btn" id="pe-name-pick"
          title="Ask this persona to choose its own name">&#x1F3B2; Let it choose</button>
      </div>
      <label>Face <span class="claydo-save-hint">(a figure, or any emoji — it appears on the Floor and in the chat header)</span></label>
      <div id="pe-figs" class="persona-fig-row"></div>
      <div class="persona-face-row">
        <input id="pe-avatar" type="text" maxlength="40" spellcheck="false"
          value="${esc(rec.avatar || '')}" placeholder="🙂 or fig:wizard">
        ${['\u{1F989}', '\u{270D}', '\u{1F50D}', '\u{1F4C8}', '\u{1F9EA}', '\u{1F5FA}',
           '\u{1F6E0}', '\u{1F4DA}', '\u{1F9ED}', '\u{1F41B}']
          .map((e) => `<button type="button" class="pe-face-pick" data-face="${e}">${e}</button>`)
          .join('')}
        <button type="button" class="claydo-ready-btn pe-face-choose" id="pe-face-pick-ai"
          title="Ask this persona to choose its own face">&#x1F3B2; Let it choose</button>
      </div>
      <label>Description <span class="claydo-save-hint">(when should the agent use it?)</span></label>
      <input id="pe-desc" type="text" value="${esc(rec.description || '')}">
      <label>Instructions <span class="claydo-save-hint">(the persona's system prompt)</span></label>
      <textarea id="pe-body" spellcheck="true" rows="10">${esc(rec.body || '')}</textarea>
      <label>Skills <span class="claydo-save-hint">(comma-separated — this one's own toolkit, in every project; with agent skill scoping on, all other skills are listed by name only)</span></label>
      <input id="pe-skills" type="text" spellcheck="false"
        value="${esc((rec.skills || []).join(', '))}"
        placeholder="audit-doc, frontend-design">
      <div id="pe-skill-chips" class="persona-skill-row"></div>
      <label>Emojis <span class="claydo-save-hint">(whether this one may use an occasional emoji — Inherit follows Settings &rsaquo; Agent &rsaquo; Agents may use emojis)</span></label>
      <select id="pe-emojis">
        <option value="" ${rec.emojis ? '' : 'selected'}>Inherit from Settings</option>
        <option value="on" ${rec.emojis === 'on' ? 'selected' : ''}>On</option>
        <option value="off" ${rec.emojis === 'off' ? 'selected' : ''}>Off</option>
      </select>
      <label>Engine<span class="claydo-save-hint">(optional — leave on Default and it behaves exactly as before)</span></label>
      <div class="persona-engine-row">
        <select id="pe-provider">${_peProviderOptions((rec.engine || {}).provider)}</select>
        <select id="pe-model">${_peModelOptions((rec.engine || {}).model, (rec.engine || {}).provider)}</select>
        <select id="pe-effort">${_peEffortOptions((rec.engine || {}).effort, (rec.engine || {}).provider, (rec.engine || {}).model)}</select>
      </div>
      <label>Belongs to <span class="claydo-save-hint">(a global persona works in every project; a project one only works in its own)</span></label>
      <div class="persona-move-row">
        <select id="pe-home">${_peHomeOptions(scope, projectId)}</select>
        <button type="button" class="claydo-ready-btn" id="pe-move" disabled>Move</button>
      </div>
      <div class="persona-editor-meta">
        <span id="pe-size"></span>
      </div>
      </div>
      <div class="claydo-save-voice-status" id="pe-picked-note" style="display:none"></div>
      <div class="claydo-save-err" id="pe-err" style="display:none"></div>
      <div class="claydo-save-actions">
        <button class="claydo-ready-btn danger" id="pe-delete">Delete</button>
        <span style="flex:1"></span>
        <button class="claydo-ready-btn" id="pe-cancel">Cancel</button>
        <button class="claydo-ready-btn accent" id="pe-save">Save changes</button>
      </div>
    </div>`;
  document.body.appendChild(panel);
  if (typeof makeResizable === 'function') makeResizable(panel.querySelector('.persona-editor-inner'));

  const errEl = panel.querySelector('#pe-err');
  const showErr = (msg) => { errEl.textContent = msg; errEl.style.display = 'block'; };
  // A pick that ran on another engine says so, in one plain line.
  const pickedNoteEl = panel.querySelector('#pe-picked-note');
  const showPickedNote = (data) => {
    const line = _pickedByLine(data);
    pickedNoteEl.textContent = line;
    pickedNoteEl.style.display = line ? 'block' : 'none';
  };
  const bodyEl = panel.querySelector('#pe-body');
  const sizeEl = panel.querySelector('#pe-size');
  const close = () => panel.remove();

  // The body rides --append-system-prompt, so the server caps it at 6 KB
  // (MAX_BODY_BYTES in mc/characters.py — Windows' CreateProcess ceiling).
  // Show the budget live instead of letting Save fail with a 400.
  const MAX = 6144;
  const paintSize = () => {
    const used = new TextEncoder().encode(bodyEl.value).length;
    sizeEl.textContent = `${used} / ${MAX} bytes`;
    sizeEl.classList.toggle('over', used > MAX);
  };
  bodyEl.addEventListener('input', paintSize);
  paintSize();

  // Model ids don't cross runtimes — a Claude id pinned before switching the
  // Provider to Gemini would dispatch verbatim and fail at launch. Neither
  // silently keep it nor silently drop it: if the pinned value isn't in the
  // new provider's catalog, reset the picker to Default and say so, so the
  // user sees the pin was cleared instead of finding out at dispatch time.
  const providerSel = panel.querySelector('#pe-provider');
  const modelSel = panel.querySelector('#pe-model');
  providerSel.addEventListener('change', () => {
    const newProvider = providerSel.value;
    const curModel = modelSel.value;
    const fn = window._providerModelChoices;
    const liveChoices = fn ? fn(_peEffectiveProvider(newProvider)) : [];
    const foreign = (window._agentProvidersList?.() || []).some(p => p.name !== _peEffectiveProvider(newProvider) && (p.models || []).some(m => m.id === curModel));
    const stillValid = !curModel || liveChoices.some((c) => c[0] === curModel) || !foreign;
    const nextModel = stillValid ? curModel : '';
    modelSel.innerHTML = _peModelOptions(nextModel, newProvider);
    const effort = panel.querySelector('#pe-effort');
    // A level only some models take is chosen for its engine: never carry it over.
    const target = (window._agentProvidersList?.() || []).find(p => p.name === _peEffectiveProvider(newProvider));
    const carry = !Object.keys(target?.model_efforts || {}).length || target.efforts.includes(effort.value);
    effort.innerHTML = _peEffortOptions(carry ? effort.value : '', newProvider, nextModel);
    if (!stillValid) {
      const provLabel = providerSel.options[providerSel.selectedIndex]?.textContent || newProvider;
      showErr(`Model reset to Default — "${curModel}" isn't offered by ${provLabel}.`);
    }
  });

  modelSel.addEventListener('change', () => {
    const effort = panel.querySelector('#pe-effort');
    effort.innerHTML = _peEffortOptions(effort.value, providerSel.value, modelSel.value);
  });

  // Typing an emoji on a desktop keyboard is the entire reason a field like
  // this stays empty forever. One click, or type your own.
  const setFace = (v) => {
    panel.querySelector('#pe-avatar').value = v;
    panel.querySelectorAll('.pe-fig').forEach(
      (e) => e.classList.toggle('sel', e.dataset.face === v));
  };
  panel.querySelectorAll('.pe-face-pick').forEach((b) => {
    b.onclick = () => setFace(b.dataset.face);
  });

  // The figures. Fetched rather than hardcoded so dropping a new file into
  // assets/avatars/ is the whole install step — a hardcoded list would make
  // the picker and the directory disagree the first time anyone adds one.
  (async () => {
    let figs = [];
    try {
      const r = await fetch(API_BASE + '/api/avatars');
      figs = (await r.json()).figures || [];
    } catch (e) { /* emoji still works; the row just stays empty */ }
    const row = panel.querySelector('#pe-figs');
    if (!row || !figs.length) return;
    const cur = (rec.avatar || '').trim();
    row.innerHTML = figs.map((n) => {
      const v = 'fig:' + n;
      return `<button type="button" class="pe-fig${v === cur ? ' sel' : ''}"
        data-face="${esc(v)}" title="${esc(n)}">${window.avatarHTML(v, 38)}</button>`;
    }).join('');
    // A 38px chip cannot show a beekeeper's smoker or an astronomer's star
    // chart, and picking a face you cannot make out is guessing. Hovering one
    // lifts the full-size render out of the row.
    //
    // A FLOATING node, not a scale on the chip itself: the row lives inside
    // `.pe-scroll`, which clips its overflow, so a chip that grows in place is
    // cut off by its own container. `pointer-events: none` because a hover
    // panel that can take the pointer flickers as it steals its own trigger.
    const peek = document.createElement('div');
    peek.className = 'pe-peek';
    panel.appendChild(peek);
    const hidePeek = () => { peek.style.display = 'none'; };
    const showPeek = (b) => {
      const px = Math.max(120, Math.min(256, window.innerWidth - 80,
                                        window.innerHeight - 120));
      peek.innerHTML = window.avatarHTML(b.dataset.face, px)
        + `<span class="pe-peek-name">${esc(b.title || '')}</span>`;
      peek.style.display = 'block';
      const r = b.getBoundingClientRect();
      const pw = peek.offsetWidth, ph = peek.offsetHeight;
      // Above the chip, or below it when there is no room up there.
      let top = r.top - ph - 8;
      if (top < 8) top = Math.min(r.bottom + 8, window.innerHeight - ph - 8);
      peek.style.top = Math.max(8, top) + 'px';
      peek.style.left = Math.max(8, Math.min(r.left + r.width / 2 - pw / 2,
                                             window.innerWidth - pw - 8)) + 'px';
    };
    row.querySelectorAll('.pe-fig').forEach((b) => {
      b.onclick = () => { setFace(b.dataset.face); hidePeek(); };
      b.addEventListener('mouseenter', () => showPeek(b));
      b.addEventListener('mouseleave', hidePeek);
    });
    // Scrolling the fields moves the chip out from under a preview anchored to
    // where it USED to be, so the panel would keep a face floating over an
    // unrelated field.
    const sc = panel.querySelector('.pe-scroll');
    if (sc) sc.addEventListener('scroll', hidePeek);
  })();

  // Skill picker: one chip per installed global skill, toggling its name in the
  // comma-separated field above (which stays the single source of truth, so a
  // hand-typed name still saves). Built from /api/skills for the same reason the
  // figure row reads /api/avatars — the picker and the install must not disagree.
  (async () => {
    let skills = [];
    try {
      const r = await fetch(API_BASE + '/api/skills');
      skills = (await r.json()) || [];
    } catch (e) { /* the text field still works */ }
    const row = panel.querySelector('#pe-skill-chips');
    const input = panel.querySelector('#pe-skills');
    if (!row || !input || !skills.length) return;
    const names = () => input.value.split(',').map((v) => v.trim().toLowerCase()).filter(Boolean);
    // The server keeps only the first 12 (mc/characters.py MAX_SKILLS) and
    // drops the rest silently, so the picker stops offering more at the cap.
    const MAX_SKILLS = 12;
    const paint = () => {
      const on = new Set(names());
      const full = on.size >= MAX_SKILLS;
      row.querySelectorAll('.pe-skill').forEach((b) => {
        const sel = on.has(b.dataset.skill);
        b.classList.toggle('sel', sel);
        b.disabled = full && !sel;
      });
    };
    row.innerHTML = skills.filter((k) => k.scope === 'global').map((k) =>
      `<button type="button" class="pe-skill" data-skill="${esc(k.name.toLowerCase())}"
        title="${esc(k.description || '')}">${esc(k.name)}</button>`).join('');
    row.querySelectorAll('.pe-skill').forEach((b) => {
      b.onclick = () => {
        const cur = names();
        const n = b.dataset.skill;
        input.value = (cur.includes(n) ? cur.filter((v) => v !== n) : [...cur, n]).join(', ');
        paint();
      };
    });
    input.addEventListener('input', paint);
    paint();
  })();

  // A dirty check on the backdrop click. Ron lost an edit to exactly this: the
  // Save button was off the bottom of the panel, so clicking away looked like
  // the only exit and threw the work away without a word.
  // Every field Save sends is in here (CD2): the emoji select and the three
  // engine pins were left out, so changing one and clicking away, or pressing
  // Move, lost it without a word.
  const _fields = () => [
    panel.querySelector('#pe-agent-name').value,
    panel.querySelector('#pe-avatar').value,
    panel.querySelector('#pe-desc').value,
    panel.querySelector('#pe-skills').value,
    bodyEl.value,
    panel.querySelector('#pe-emojis').value,
    panel.querySelector('#pe-provider').value,
    panel.querySelector('#pe-model').value,
    panel.querySelector('#pe-effort').value,
  ];
  const _initial = () => JSON.stringify(_fields());
  let _snapshot = _initial();
  // "Let it choose" persists one field server-side. That field is then saved,
  // so it stops counting as a change; the other fields keep their own state.
  const _markFieldSaved = (i) => {
    const saved = JSON.parse(_snapshot);
    saved[i] = _fields()[i];
    _snapshot = JSON.stringify(saved);
  };
  const closeIfClean = () => {
    if (_initial() !== _snapshot
        && !confirm('Discard your changes to this persona?')) return;
    close();
  };

  // ── Move it somewhere else ────────────────────────────────────────────
  // A move rewrites the file at a new path, so it must not race the field
  // values: an unsaved edit would be silently dropped at the old home. Hence
  // the ordering below — Save always goes first, and the move only runs once
  // the PUT has landed.
  const homeSel = panel.querySelector('#pe-home');
  const moveBtn = panel.querySelector('#pe-move');
  const home0 = homeSel.value;
  const homeChanged = () => homeSel.value !== home0;

  // Shared by the Move button and by Save. Returns true when it moved, so the
  // caller knows the editor has already been closed and reopened elsewhere.
  const doMove = async () => {
    const [toScope, toProject] = homeSel.value.split(':');
    const qs = scope === 'project' && projectId
      ? '?project_id=' + encodeURIComponent(projectId) : '';
    // MC-995: moving a character is human-only-gated server-side.
    const result = await humanProofFetch(API_BASE
      + `/api/characters/${encodeURIComponent(scope)}/${encodeURIComponent(name)}/move` + qs, {
      method: 'POST',
      body: JSON.stringify({to_scope: toScope, to_project_id: toProject || null}),
    }, {
      title: 'Move character',
      description: `Re-enter your dashboard passcode to move "${name}".`,
    });
    if (result === null) { moveBtn.disabled = false; return false; }
    const out = result.body;
    if (!result.ok || !out.ok) throw new Error(out.error || `move failed (${result.status})`);
    close();
    if (typeof onDone === 'function') onDone();
    // `window.` — floor.js is a module, so its top-level names are not
    // globals; it publishes this one explicitly.
    if (typeof window.refreshFloor === 'function') window.refreshFloor();
    if (typeof window.reloadCharacters === 'function') window.reloadCharacters(projectId);
    _announceCharacterChange(scope, name, 'move');
    // Reopen at the NEW home. Closing on a move and leaving the user staring
    // at the board is the moment they wonder whether it worked.
    openPersonaEditor(toProject || null, toScope, name, onDone);
    return true;
  };

  homeSel.onchange = () => { moveBtn.disabled = !homeChanged(); };
  moveBtn.onclick = async () => {
    if (_initial() !== _snapshot) {
      return showErr('Save your changes first — a move rewrites the file, and '
        + 'anything unsaved would be left behind at the old home.');
    }
    const where = homeSel.options[homeSel.selectedIndex].textContent;
    if (!confirm(`Move this persona to ${where}?`)) return;
    moveBtn.disabled = true;
    try {
      await doMove();
    } catch (e) {
      moveBtn.disabled = false;
      showErr(e.message || String(e));
    }
  };

  panel.querySelector('#pe-cancel').onclick = closeIfClean;
  panel.addEventListener('mousedown', (e) => { if (e.target === panel) closeIfClean(); });

  panel.querySelector('#pe-save').onclick = async () => {
    const desc = panel.querySelector('#pe-desc').value.trim();
    const body = bodyEl.value;
    if (!desc) return showErr('Description is required — it tells the agent when to use this persona.');
    if (!body.trim()) return showErr('Instructions cannot be empty.');
    if (new TextEncoder().encode(body).length > MAX) {
      return showErr(`Instructions are too long — the limit is ${MAX} bytes.`);
    }
    const btn = panel.querySelector('#pe-save');
    btn.disabled = true;
    try {
      // MC-995: editing a character is human-only-gated server-side.
      const result = await humanProofFetch(API_BASE + `/api/characters/${encodeURIComponent(scope)}/${encodeURIComponent(name)}`, {
        method: 'PUT',
        // Always send all three keys, including empty ones: the API treats an
        // ABSENT key as "leave it alone" and an EMPTY one as "clear the pin".
        // Omitting them would make the pins unclearable from this editor.
        body: JSON.stringify({
          description: desc, body,
          provider: panel.querySelector('#pe-provider').value,
          model: panel.querySelector('#pe-model').value,
          effort: panel.querySelector('#pe-effort').value,
          agent_name: panel.querySelector('#pe-agent-name').value,
          // Always sent, like the engine pins: the API treats an ABSENT key as
          // "leave alone" and an EMPTY one as "clear", so omitting it would
          // make a face unremovable from the only screen that sets one.
          avatar: panel.querySelector('#pe-avatar').value,
          skills: panel.querySelector('#pe-skills').value,
          // Always sent: '' = Inherit (clears the key), like skills above.
          emojis: panel.querySelector('#pe-emojis').value,
          project_id: scope === 'project' ? projectId : null,
        }),
      }, {
        title: 'Save character',
        description: `Re-enter your dashboard passcode to save "${name}".`,
      });
      if (result === null) { btn.disabled = false; return; }
      const data = result.body;
      if (!result.ok) { btn.disabled = false; return showErr(data.error || `Save failed (${result.status})`); }
      _announceCharacterChange(scope, name, 'save');
      // "Belongs to" sits among the fields and reads like one, so a changed
      // home has to be part of Save — leaving it to the separate Move button
      // meant picking Global, pressing Save, and being told nothing while the
      // persona stayed exactly where it was. The PUT above has landed, so
      // there is nothing unsaved left to strand at the old home.
      if (homeChanged()) {
        try {
          const moved = await doMove();   // closes + reopens at the new home
          if (!moved) btn.disabled = false;   // move's own passcode prompt was cancelled
          return;
        } catch (e) {
          btn.disabled = false;
          return showErr('Saved, but the move failed: ' + (e.message || e));
        }
      }
      close();
      // Guarded: a GLOBAL type belongs to no room, so it opens with no project,
      // and reloading a project's picker for `null` would refetch and repaint
      // nothing.
      if (projectId && typeof window.reloadCharacters === 'function') {
        window.reloadCharacters(projectId);
      }
      if (typeof onDone === 'function') onDone();
    } catch (e) {
      btn.disabled = false;
      showErr('Network error: ' + (e.message || e));
    }
  };

  // Self-naming: the persona reads its own role and picks. Runs on the model
  // the type is pinned to, so it can take a few seconds — the button says so
  // rather than looking dead.
  panel.querySelector('#pe-name-pick').onclick = async () => {
    const btn = panel.querySelector('#pe-name-pick');
    const nameEl = panel.querySelector('#pe-agent-name');
    const was = btn.innerHTML;
    btn.disabled = true;
    btn.textContent = 'Thinking…';
    try {
      // MC-995: self-naming persists a value server-side, so it's gated too.
      const result = await humanProofFetch(API_BASE + `/api/characters/${encodeURIComponent(scope)}/${encodeURIComponent(name)}/name`, {
        method: 'POST',
        body: JSON.stringify({project_id: scope === 'project' ? projectId : null}),
      }, {
        title: 'Choose a name',
        description: `Re-enter your dashboard passcode to let "${name}" pick its own agent name.`,
      });
      if (result === null) return;
      const data = result.body;
      if (!result.ok) { showErr(data.error || `Naming failed (${result.status})`); return; }
      // The endpoint already persisted it; reflect that in the field so a
      // subsequent Save does not send a stale value back over it.
      nameEl.value = data.agent_name || '';
      _markFieldSaved(0);
      showPickedNote(data);
      if (typeof window.reloadCharacters === 'function') window.reloadCharacters(projectId);
      _announceCharacterChange(scope, name, 'rename');
      if (typeof onDone === 'function') onDone();
    } catch (e) {
      showErr('Network error: ' + (e.message || e));
    } finally {
      btn.disabled = false;
      btn.innerHTML = was;
    }
  };

  // Self-facing: the sibling of self-naming. Same shape, same caveat — it runs
  // on the pinned model, so it can take a few seconds.
  panel.querySelector('#pe-face-pick-ai').onclick = async () => {
    const btn = panel.querySelector('#pe-face-pick-ai');
    const was = btn.innerHTML;
    btn.disabled = true;
    btn.textContent = 'Thinking…';
    try {
      // MC-995: self-facing persists a value server-side, so it's gated too.
      const result = await humanProofFetch(API_BASE + `/api/characters/${encodeURIComponent(scope)}/${encodeURIComponent(name)}/avatar`, {
        method: 'POST',
        body: JSON.stringify({project_id: scope === 'project' ? projectId : null}),
      }, {
        title: 'Choose a face',
        description: `Re-enter your dashboard passcode to let "${name}" pick its own face.`,
      });
      if (result === null) return;
      const data = result.body;
      if (!result.ok) { showErr(data.error || `Choosing a face failed (${result.status})`); return; }
      // Already persisted server-side; mirror it into the field so a later
      // Save does not push a stale value back over it.
      setFace(data.avatar || '');
      _markFieldSaved(1);
      showPickedNote(data);
      if (typeof window.reloadCharacters === 'function') window.reloadCharacters(projectId);
      _announceCharacterChange(scope, name, 'avatar');
      if (typeof onDone === 'function') onDone();
    } catch (e) {
      showErr('Network error: ' + (e.message || e));
    } finally {
      btn.disabled = false;
      btn.innerHTML = was;
    }
  };

  panel.querySelector('#pe-delete').onclick = async () => {
    if (!confirm(`Delete the persona "${name}"? You can restore it from the Personas panel for 30 days. Chats already running with it keep it — a persona is resolved once, at spawn.`)) return;
    const btn = panel.querySelector('#pe-delete');
    btn.disabled = true;
    try {
      // MC-995: deleting a character is human-only-gated server-side.
      const result = await humanProofFetch(API_BASE + `/api/characters/${encodeURIComponent(scope)}/${encodeURIComponent(name)}` + qs, {
        method: 'DELETE',
      }, {
        title: 'Delete character',
        description: `Re-enter your dashboard passcode to delete "${name}".`,
      });
      if (result === null) { btn.disabled = false; return; }
      if (!result.ok) {
        btn.disabled = false;
        return showErr(result.body.error || `Delete failed (${result.status})`);
      }
      close();
      if (typeof window.clearCharacterIfSelected === 'function') {
        window.clearCharacterIfSelected(projectId, scope + ':' + name);
      }
      if (typeof window.reloadCharacters === 'function') window.reloadCharacters(projectId);
      _announceCharacterChange(scope, name, 'delete');
      if (typeof onDone === 'function') onDone();
    } catch (e) {
      btn.disabled = false;
      showErr('Network error: ' + (e.message || e));
    }
  };

  setTimeout(() => panel.querySelector('#pe-desc')?.focus(), 30);
}

// interop: called from inline script/onclick
window.submitClaydo = submitClaydo;
window.setClaydoMode = setClaydoMode;
window.openClaydo = openClaydo;
window.openPersonaEditor = openPersonaEditor;
window.restoreClaydoSession = restoreClaydoSession;
window._claydoSaveSession = _claydoSaveSession;
window._claydoOpenBrainstormSeed = _claydoOpenBrainstormSeed;
