import { CHAT_EMOJI_GROUPS } from './emoji-sets.js';
import { readRecentChatEmoji, rememberChatEmoji } from './chat-emoji-recent.js';

// ── Mic / voice transcription ───────────────────────────────────────────────
// Two backends:
//  • Native: the @capacitor-community/speech-recognition plugin in the Clayrune
//    Android APK (the streaming restart-cycle machinery below).
//  • Browser: the Web Speech API (webkitSpeechRecognition) in Chrome/Edge/
//    WebView2 — used on desktop, where there's no Capacitor plugin. Requires a
//    secure context (https or localhost), which the desktop app + tunnel are.
function _micNativeAvailable() {
  try {
    return !!(window.Capacitor && typeof window.Capacitor.isNativePlatform === 'function'
      && window.Capacitor.isNativePlatform()
      && window.Capacitor.Plugins && window.Capacitor.Plugins.SpeechRecognition);
  } catch (_) { return false; }
}
function _micBrowserCtor() {
  try { return window.SpeechRecognition || window.webkitSpeechRecognition || null; } catch (_) { return null; }
}
// Browsers only hand out the microphone on a SECURE CONTEXT (https, or
// http://localhost / 127.0.0.1). MC binds 0.0.0.0, so the very same page is
// also reachable at http://<lan-ip>:5199 — where webkitSpeechRecognition still
// EXISTS (so the button rendered) but every start() dies with `not-allowed`.
// That read as "mic permission denied" and sent people hunting through OS
// privacy settings for a permission that was never the problem.
function _micSecureContext() {
  try {
    if (window.isSecureContext === true) return true;
    if (window.isSecureContext === false) return false;
    // Very old engines don't expose isSecureContext — fall back to the origin.
    const h = location.hostname;
    return location.protocol === 'https:' || h === 'localhost' || h === '127.0.0.1' || h === '::1';
  } catch (_) { return true; }   // unknown → let the real API decide
}
function micAvailable() { return _micNativeAvailable() || !!_micBrowserCtor(); }
function micBtnHTML(textareaId) {
  if (!micAvailable()) return '';
  return `<button class="btn-mic" type="button" id="btn-mic-${textareaId}"
    title="Voice dictation — tap to record, tap again to stop"
    onclick="toggleAgentMic('${textareaId}')">&#127908;</button>`;
}
// ── Mobile WhatsApp-style composer (<=960px) ────────────────────────────────
// One round action button OUTSIDE the field, right: the MIC while the field is
// empty, the SEND arrow as soon as there is text or a queued attachment. Both
// keep their own handlers (toggleAgentMic / dispatchAgent|sendFollowup) — this
// only decides which of the two shows. Inside the field, right: 📎 and 📷.
// A running agent does not change this: Stop lives in the pane header
// (#stop-btn-<sid>), never in the composer row, so typing during a turn shows
// Send (= interrupt-and-redirect, as before) and nothing here touches Stop.
function cameraInputHTML(key) {
  return `<input type="file" accept="image/*" capture="environment" id="agent-camera-input-${key}" class="agent-attach-input"
    onchange="handleAgentAttachPick(event,'${key}')">`;
}
function cameraBtnHTML(key) {
  return `<button class="btn-attach btn-camera" type="button" title="Take a photo" aria-label="Take a photo"
    onclick="triggerAgentCamera('${key}')">&#128247;</button>`;
}
function keepMobileComposerFocus(event, input) {
  if (window.innerWidth <= 960 && event.button === 0 && input && document.activeElement === input) {
    event.preventDefault();
  }
}

// Move the live textarea into the next render without disconnecting it from
// the document. Removing and refocusing it can restart the Android input session.
function replaceMobileComposerContent(content, html, input, targetId) {
  if (typeof content.moveBefore !== 'function') return false;
  const next = document.createElement('template');
  next.innerHTML = html;
  const replacement = next.content.querySelector(`#${CSS.escape(targetId)}`);
  if (!replacement) return false;
  const previous = [...content.childNodes];
  content.append(next.content);
  replacement.parentElement.moveBefore(input, replacement);
  if (input.id !== targetId) {
    // New Chat and the optimistic thread use different IDs and send handlers.
    for (const name of input.getAttributeNames()) input.removeAttribute(name);
    for (const { name, value } of replacement.attributes) input.setAttribute(name, value);
  } else {
    input.placeholder = replacement.placeholder;
  }
  replacement.remove();
  for (const node of previous) node.remove();
  return true;
}

window.keepMobileComposerFocus = keepMobileComposerFocus;
window.replaceMobileComposerContent = replaceMobileComposerContent;

function triggerAgentCamera(key) {
  const input = document.getElementById(`agent-camera-input-${key}`);
  if (input) input.click();
}
function composerActionHTML(textareaId, imgKey, sendBtnHTML) {
  const mic = micBtnHTML(textareaId);
  // No speech backend → nothing to swap to, so the slot is just Send.
  return `<div class="composer-action" data-for="${textareaId}" data-key="${imgKey}" data-mode="${mic ? 'mic' : 'send'}"
    onpointerdown="if(event.target.closest('.btn-send-arrow'))keepMobileComposerFocus(event,document.getElementById(this.dataset.for))">${mic}${sendBtnHTML}</div>`;
}
function syncComposerAction(textareaId) {
  const slot = document.querySelector(`.composer-action[data-for="${textareaId}"]`);
  if (!slot) return;
  const ta = document.getElementById(textareaId);
  // WhatsApp: the camera steps aside while there is text, so typing gets the
  // width. Keyed on TEXT only — a queued attachment with an empty field keeps
  // the camera (you may want a second photo). CSS reads [data-has-text].
  const field = ta && ta.closest('.composer-field');
  if (field) {
    const has = ta.value.trim() ? '1' : '0';
    if (field.dataset.hasText !== has) field.dataset.hasText = has;
    _composerAutosize(ta);
  }
  const mic = slot.querySelector('.btn-mic');
  if (!ta || !mic) { slot.dataset.mode = 'send'; return; }
  const queued = (agentPendingImages[slot.dataset.key] || []).length > 0;
  // While dictating, the button is the way to stop — keep it a mic until then.
  const mode = (ta.value.trim() || queued) && !mic.classList.contains('recording') ? 'send' : 'mic';
  if (slot.dataset.mode !== mode) slot.dataset.mode = mode;
}
// The mobile field starts at one line and grows with content (CSS caps it at
// ~5 lines, then it scrolls). `field-sizing: content` does this natively in
// current Chromium/Android WebView; this is the fallback for engines without it.
const _FIELD_SIZING = (() => { try { return CSS.supports('field-sizing', 'content'); } catch (_) { return false; } })();
function _composerAutosize(ta) {
  if (_FIELD_SIZING || !ta) return;
  ta.style.height = 'auto';
  if (ta.scrollHeight > 0) ta.style.height = ta.scrollHeight + 'px';
}
function syncAllComposerActions() {
  document.querySelectorAll('.composer-action').forEach(el => syncComposerAction(el.dataset.for));
}
document.addEventListener('input', e => {
  const t = e.target;
  if (t && t.id && t.classList && t.classList.contains('agent-task-input')) syncComposerAction(t.id);
}, true);

// Per-textarea recording state.`gen` is a monotonic counter that lets stale
// listeners from a previous session (e.g. after a modal rebuild) recognize
// they no longer belong to the current run and bail out.
const _micState = {};
let _micGen = 0;
function _micUiOff(textareaId) {
  const btn = document.getElementById(`btn-mic-${textareaId}`);
  if (btn) btn.classList.remove('recording');
  syncComposerAction(textareaId);
}
function toggleAgentMic(textareaId) {
  // Synchronous dispatcher — never awaits. Avoids click being "swallowed"
  // by a pending native call (e.g. SR.stop hanging) so the button is always
  // responsive even if a prior session is in a stuck native state. Routes to
  // the native or browser backend depending on the platform.
  const st = _micState[textareaId];
  if (_micNativeAvailable()) {
    if (st && st.active) { _stopAgentMic(textareaId); return; }
    _startAgentMic(textareaId);
  } else {
    if (st && st.active) { _stopBrowserMic(textareaId); return; }
    _startBrowserMic(textareaId);
  }
}
function _micToast(msg) {
  try { showToast('[mic] ' + msg, 3500); } catch (_) {}
}
async function _startAgentMic(textareaId) {
  // Always nuke any prior state first. If a previous session got wedged
  // (native recognizer stuck, modal rebuilt while recording, etc.) this
  // ensures the new attempt starts clean.
  _hardResetMic(textareaId);
  const SR = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.SpeechRecognition;
  const ta = document.getElementById(textareaId);
  if (!SR) { _micToast('plugin missing'); return; }
  if (!ta) { _micToast('textarea not found: ' + textareaId); return; }
  const gen = ++_micGen;
  const base0 = ta.value || '';
  _micState[textareaId] = {
    active: true, gen, base: base0,
    sep: base0 && !/\s$/.test(base0) ? ' ' : '',
    listening: false, partial: null, state: null,
    endTimer: null, beginTimer: null, watchdog: null, forceReset: null,
    sawPartial: false, cycleStartBase: base0, emptyStreak: 0,
  };
  const btn = document.getElementById(`btn-mic-${textareaId}`);
  if (btn) btn.classList.add('recording');
  try {
    const av = await SR.available().catch((e) => { _micToast('available() threw: ' + (e && e.message || e)); return { available: false }; });
    if (!av || av.available === false) { _micToast('SR not available on device'); _hardResetMic(textareaId); return; }
    let perm = await SR.checkPermissions().catch((e) => { _micToast('checkPerm err: ' + (e && e.message || e)); return null; });
    if (!perm || perm.speechRecognition !== 'granted') {
      const req = await SR.requestPermissions().catch((e) => { _micToast('reqPerm err: ' + (e && e.message || e)); return null; });
      if (!req || req.speechRecognition !== 'granted') { _micToast('perm denied (' + (req && req.speechRecognition || '?') + ')'); _hardResetMic(textareaId); return; }
    }
    // State may have been reset by another tap while permissions resolved.
    if (!_micState[textareaId] || _micState[textareaId].gen !== gen) return;
    // Re-base on the textarea's current value (it may have changed while the
    // permission prompt was up).
    {
      const cur = _micState[textareaId];
      cur.base = ta.value || '';
      cur.sep = cur.base && !/\s$/.test(cur.base) ? ' ' : '';
      cur.cycleStartBase = cur.base;
    }
    // Attach the streaming listeners ONCE; they live for the whole recording
    // session and are reused across the silence-driven restart cycles below.
    try {
      _micState[textareaId].partial = await SR.addListener('partialResults', (data) => {
        const cur = _micState[textareaId];
        if (!cur || cur.gen !== gen || !cur.listening) return;
        const live = document.getElementById(textareaId);
        if (!live) return;
        const matches = (data && (data.matches || data.value)) || [];
        if (!matches.length) return;
        // Speech detected — keep the cycle alive and remember we got text.
        cur.sawPartial = true;
        _micResetWatchdog(textareaId, gen);
        live.value = cur.base + cur.sep + String(matches[0] || '');
        try { live.dispatchEvent(new Event('input', { bubbles: true })); } catch (_) {}
      });
      _micState[textareaId].state = await SR.addListener('listeningState', (data) => {
        const cur = _micState[textareaId];
        if (!cur || cur.gen !== gen) return;
        if (data && data.status === 'started') { _micResetWatchdog(textareaId, gen); return; }
        // 'stopped' = end of one utterance (a silence gap). Defer the cycle
        // end a beat so the trailing final transcript (delivered as one last
        // partialResults event right after onEndOfSpeech) lands before we
        // promote the text and restart.
        if (data && data.status === 'stopped') _micScheduleEnd(textareaId, gen, 600);
      });
    } catch (e) { console.warn('mic listener attach failed', e); }
    _micToast('listening…');
    _beginMicCycle(textareaId, gen);
  } catch (e) {
    _micToast('mic outer fail: ' + (e && e.message || e));
    _hardResetMic(textareaId);
  }
}
// One listen pass. Android's stock SpeechRecognizer ALWAYS finalizes on a
// silence gap — there is no true continuous mode — so we treat each finalize
// as the end of a *cycle*, not the end of recording, and transparently
// restart. Dictation then continues until the user taps the button off. This
// is the record-on / record-off model: Google's eager stop no longer ends the
// session, it just rolls into the next pass.
//
// Options rationale:
//   language 'en-US'  — device locales (he-IL / en-IL …) frequently lack an
//                       installed recognizer pack → ERROR_LANGUAGE_NOT_SUPPORTED.
//   popup: false      — inline/streaming via SpeechRecognizer; NO fullscreen
//                       Google dialog that owns (and prematurely ends) its own
//                       lifecycle. This is the core of the fix.
//   partialResults    — enables live partial events AND, via the plugin's
//                       DICTATION_MODE intent extra, makes each pass ride out
//                       short thinking pauses before finalizing.
// In partialResults mode the plugin resolves start() immediately (text arrives
// via the listeners, and the final transcript as the last partialResults
// event), so we never read the promise for text — only to catch a hard reject.
function _beginMicCycle(textareaId, gen) {
  const SR = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.SpeechRecognition;
  const cur = _micState[textareaId];
  if (!SR || !cur || cur.gen !== gen || !cur.active) return;
  cur.listening = true;
  cur.sawPartial = false;
  cur.cycleStartBase = cur.base;
  _micResetWatchdog(textareaId, gen);
  try {
    Promise.resolve(SR.start({ language: 'en-US', maxResults: 2, partialResults: true, popup: false }))
      .catch((e) => {
        const c = _micState[textareaId];
        if (!c || c.gen !== gen) return;
        // Some devices reject (e.g. RECOGNIZER_BUSY) instead of emitting a
        // 'stopped' event — funnel it through the same cycle-end path.
        _micScheduleEnd(textareaId, gen, 250);
      });
  } catch (e) {
    _micScheduleEnd(textareaId, gen, 250);
  }
}
function _micResetWatchdog(textareaId, gen) {
  const cur = _micState[textareaId];
  if (!cur || cur.gen !== gen) return;
  try { cur.watchdog && clearTimeout(cur.watchdog); } catch (_) {}
  // Fires only when a cycle goes fully silent with no end event at all —
  // covers the case where the recognizer dies on ERROR_NO_MATCH /
  // SPEECH_TIMEOUT, which the plugin swallows (start() already resolved) and
  // reports via neither a rejection nor a 'stopped' event. Any partial or
  // 'started' event pushes this out, so it never preempts live speech.
  cur.watchdog = setTimeout(() => _endMicCycle(textareaId, gen), 6000);
}
function _micScheduleEnd(textareaId, gen, delay) {
  const cur = _micState[textareaId];
  if (!cur || cur.gen !== gen || !cur.listening) return;
  try { cur.endTimer && clearTimeout(cur.endTimer); } catch (_) {}
  cur.endTimer = setTimeout(() => _endMicCycle(textareaId, gen), delay);
}
function _endMicCycle(textareaId, gen) {
  const cur = _micState[textareaId];
  if (!cur || cur.gen !== gen || !cur.listening) return;   // once per cycle
  cur.listening = false;
  try { cur.watchdog && clearTimeout(cur.watchdog); } catch (_) {}
  try { cur.endTimer && clearTimeout(cur.endTimer); } catch (_) {}
  // Promote whatever the listeners rendered into the committed base so the
  // next cycle appends after it (guard against an external shrink of the box).
  const live = document.getElementById(textareaId);
  if (live && typeof live.value === 'string' && live.value.length >= cur.base.length) {
    cur.base = live.value;
    cur.sep = cur.base && !/\s$/.test(cur.base) ? ' ' : '';
  }
  // Detect a recognizer producing nothing (silent-death loop) and stop after a
  // run of empty cycles rather than spinning forever.
  if (!cur.sawPartial && cur.base === cur.cycleStartBase) {
    cur.emptyStreak = (cur.emptyStreak || 0) + 1;
  } else {
    cur.emptyStreak = 0;
  }
  if (cur.active && cur.emptyStreak >= 6) { _micToast('stopped — no speech'); _hardResetMic(textareaId); return; }
  if (cur.active) {
    // Brief settle before restart; an immediate start() often hits
    // ERROR_RECOGNIZER_BUSY before the old recognizer fully releases.
    cur.beginTimer = setTimeout(() => _beginMicCycle(textareaId, gen), 300);
  } else {
    _hardResetMic(textareaId);
  }
}
function _stopAgentMic(textareaId) {
  // User tapped off. Signal "do not restart" and drop the button highlight
  // SYNCHRONOUSLY so it's responsive even if native stop() hangs. Then let the
  // in-flight cycle finalize (capturing the last transcript) with a hard
  // backstop if it never does.
  const SR = window.Capacitor && window.Capacitor.Plugins && window.Capacitor.Plugins.SpeechRecognition;
  const st = _micState[textareaId];
  if (!st) { _micUiOff(textareaId); return; }
  st.active = false;
  _micUiOff(textareaId);
  try { st.beginTimer && clearTimeout(st.beginTimer); } catch (_) {}
  if (SR) { try { Promise.resolve(SR.stop()).catch(() => {}); } catch (_) {} }
  // Between cycles (not currently listening) → nothing will finalize; reset now.
  if (!st.listening) { _hardResetMic(textareaId); return; }
  try { st.forceReset && clearTimeout(st.forceReset); } catch (_) {}
  st.forceReset = setTimeout(() => _hardResetMic(textareaId), 1500);
}
function _hardResetMic(textareaId) {
  const st = _micState[textareaId];
  if (st) {
    try { st.partial && st.partial.remove && st.partial.remove(); } catch (_) {}
    try { st.state && st.state.remove && st.state.remove(); } catch (_) {}
    try { st.endTimer && clearTimeout(st.endTimer); } catch (_) {}
    try { st.beginTimer && clearTimeout(st.beginTimer); } catch (_) {}
    try { st.watchdog && clearTimeout(st.watchdog); } catch (_) {}
    try { st.forceReset && clearTimeout(st.forceReset); } catch (_) {}
  }
  delete _micState[textareaId];
  _micUiOff(textareaId);
}

// ── Browser (Web Speech API) mic — desktop path ─────────────────────────────
// webkitSpeechRecognition stops on a silence gap even with continuous=true, so
// (like the native cycle machinery) we restart it in onend until the user taps
// off. Final results accumulate into `finalText`; interim results render live.
function _startBrowserMic(textareaId) {
  _hardResetBrowserMic(textareaId);
  const Ctor = _micBrowserCtor();
  const ta = document.getElementById(textareaId);
  if (!Ctor) { _micToast('voice not supported in this browser'); return; }
  if (!ta) { _micToast('textarea not found: ' + textareaId); return; }
  // Fail with the REASON, before the API fails with a misleading one.
  if (!_micSecureContext()) {
    _micToast(`voice needs a secure page — you're on ${location.protocol}//${location.host}. `
      + 'Open Clayrune at http://localhost:' + (location.port || '5199')
      + ' (or over the clayrune.io tunnel) and the mic will work.');
    return;
  }
  let rec;
  try { rec = new Ctor(); } catch (e) { _micToast('mic init failed'); return; }
  const gen = ++_micGen;
  const base0 = ta.value || '';
  const st = {
    active: true, gen, browser: true, rec, finalText: '',
    base: base0, sep: base0 && !/\s$/.test(base0) ? ' ' : '',
  };
  _micState[textareaId] = st;
  const btn = document.getElementById(`btn-mic-${textareaId}`);
  if (btn) btn.classList.add('recording');
  rec.continuous = true;
  rec.interimResults = true;
  try { rec.lang = navigator.language || 'en-US'; } catch (_) {}
  rec.onresult = (ev) => {
    const cur = _micState[textareaId];
    if (!cur || cur.gen !== gen) return;
    const live = document.getElementById(textareaId);
    if (!live) return;
    let interim = '';
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const res = ev.results[i];
      const txt = (res[0] && res[0].transcript || '').trim();
      if (!txt) continue;
      if (res.isFinal) cur.finalText += (cur.finalText && !/\s$/.test(cur.finalText) ? ' ' : '') + txt;
      else interim += (interim ? ' ' : '') + txt;
    }
    const dictated = (cur.finalText + (interim ? (cur.finalText ? ' ' : '') + interim : '')).trim();
    live.value = cur.base + cur.sep + dictated;
    try { live.dispatchEvent(new Event('input', { bubbles: true })); } catch (_) {}
  };
  rec.onerror = (ev) => {
    const cur = _micState[textareaId];
    if (!cur || cur.gen !== gen) return;
    const err = ev && ev.error;
    // These two are NOT the same failure and used to share one useless message.
    //   not-allowed         → the page was refused the mic: browser site-permission
    //                         block, or Windows mic privacy off for the browser.
    //   service-not-allowed → the page is allowed, but the SPEECH BACKEND is
    //                         unavailable. Typical in WebView2 / the Tauri shell
    //                         and in Chromium builds without Google's speech
    //                         service — no amount of clicking Allow fixes it;
    //                         you need a real Chrome/Edge tab.
    if (err === 'not-allowed') {
      _micToast('mic blocked — click the padlock in the address bar → Microphone → Allow, '
        + 'and check Windows Settings → Privacy → Microphone is on for your browser.');
      cur.active = false; _hardResetBrowserMic(textareaId);
    } else if (err === 'service-not-allowed') {
      _micToast('this browser has no speech service — open Clayrune in Chrome or Edge to dictate.');
      cur.active = false; _hardResetBrowserMic(textareaId);
    }
    else if (err === 'no-speech' || err === 'aborted') { /* benign — onend will restart if still active */ }
    else _micToast('mic error: ' + err);
  };
  rec.onend = () => {
    const cur = _micState[textareaId];
    if (!cur || cur.gen !== gen) return;
    if (!cur.active) { _hardResetBrowserMic(textareaId); return; }
    // Silence gap ended the pass — restart to stay continuous until tap-off.
    try { rec.start(); }
    catch (_) { setTimeout(() => { const c = _micState[textareaId]; if (c && c.gen === gen && c.active) { try { rec.start(); } catch (__) {} } }, 300); }
  };
  try { rec.start(); _micToast('listening…'); }
  catch (e) { _micToast('mic start failed: ' + (e && e.message || e)); _hardResetBrowserMic(textareaId); }
}
function _stopBrowserMic(textareaId) {
  const st = _micState[textareaId];
  if (!st) { _micUiOff(textareaId); return; }
  st.active = false;              // tells onend not to restart
  _micUiOff(textareaId);
  try { st.rec && st.rec.stop(); } catch (_) {}
  // Backstop in case onend never fires.
  setTimeout(() => _hardResetBrowserMic(textareaId), 1200);
}
function _hardResetBrowserMic(textareaId) {
  const st = _micState[textareaId];
  if (st && st.rec) {
    try { st.rec.onresult = st.rec.onend = st.rec.onerror = null; } catch (_) {}
    try { st.rec.abort(); } catch (_) {}
  }
  delete _micState[textareaId];
  _micUiOff(textareaId);
}

function handleAgentAttachPick(e, key) {
  const files = Array.from(e.target.files || []);
  if (files.length === 0) return;
  const list = agentPendingImages[key] || [];
  for (const file of files) {
    const isImage = file.type.startsWith('image/');
    list.push({
      file,
      objectUrl: isImage ? URL.createObjectURL(file) : null,
      serverPath: null,
      isDocument: !isImage,
      fileName: file.name,
    });
  }
  agentPendingImages[key] = list;
  // Clear the input value so picking the same file twice still fires `change`.
  try { e.target.value = ''; } catch (_) {}
  refreshModal();
}

function renderAgentImagePreviews(key) {
  const list = agentPendingImages[key] || [];
  if (list.length === 0) return '';
  return `<div class="agent-image-previews">${list.map((img, i) => `
    <div class="agent-image-preview">
      ${img.pick && window.bpPickChipHTML ? window.bpPickChipHTML(img)
        : img.isDocument
        ? `<div class="agent-file-preview" title="${esc(img.fileName || 'file')}">&#128196; ${esc((img.fileName || 'file').length > 18 ? (img.fileName || 'file').slice(0,15) + '...' : (img.fileName || 'file'))}</div>`
        : `<img src="${img.objectUrl}" alt="paste">`}
      <button class="create-preview-remove" onclick="removeAgentImage('${esc(key)}',${i})">&#10005;</button>
    </div>`).join('')}</div>`;
}

function removeAgentImage(key, index) {
  const list = agentPendingImages[key] || [];
  if (list[index]) URL.revokeObjectURL(list[index].objectUrl);
  list.splice(index, 1);
  if (list.length === 0) delete agentPendingImages[key];
  refreshModal();
}

async function uploadAgentImages(key) {
  const list = agentPendingImages[key] || [];
  const paths = [];
  for (const img of list) {
    if (img.serverPath) { paths.push(img.serverPath); continue; }
    const fd = new FormData();
    const fname = img.fileName || img.file.name || 'screenshot.png';
    fd.append('file', img.file, fname);
    try {
      const data = await _xhrUploadForm(API_BASE + '/api/agent/upload-image', fd);
      if (data && data.ok) { img.serverPath = data.path; paths.push(data.path); }
      else { showToast('Image upload failed' + (data && data.error ? ': ' + data.error : ''), 5000); }
    } catch(e) {
      showToast('Image upload failed — ' + (e.message || 'network error'), 5000);
    }
  }
  return paths;
}

function buildTaskWithImages(task, imagePaths) {
  if (imagePaths.length === 0) return task;
  const imageExts = ['.png','.jpg','.jpeg','.gif','.webp','.bmp','.svg'];
  const refs = imagePaths.map(p => {
    const ext = (p.match(/\.[^.]+$/) || [''])[0].toLowerCase();
    const label = imageExts.includes(ext) ? 'Screenshot' : 'Attachment';
    return `[${label}: ${p}]`;
  }).join('\n');
  return `${task}\n\n${refs}`;
}

function clearAgentImages(key) {
  const list = agentPendingImages[key] || [];
  for (const img of list) URL.revokeObjectURL(img.objectUrl);
  delete agentPendingImages[key];
}

// ── Rules Panel ─────────────────────────────────────────────────────────────


function rulesTabHTML(p) {
  const pp = p.project_path || '';
  if (!pp) return '<div class="memory-section"><div class="memory-hint">Set a project path to enable rules.</div></div>';

  const loaded = rulesLoaded[p.id];
  if (!loaded) return '<div class="memory-section"><div class="memory-hint">Loading...</div></div>';

  return `<div class="memory-section">
    <div class="memory-hint">Project-specific and shared rules injected into every agent session.</div>
    <div class="rules-label">Agent Rules (AGENT_RULES.md)</div>
    <textarea spellcheck="true" class="rules-textarea" id="rules-agent-${esc(p.id)}" rows="8"
      placeholder="Project-specific rules for the agent...">${esc(loaded.agent_rules || '')}</textarea>
    <div style="display:flex;align-items:center;gap:8px;margin-top:6px;flex-shrink:0">
      <button class="btn-save-rules" onclick="saveProjectRules('${window.jsAttr(p.id)}')">Save Agent Rules</button>
      <span class="rules-saved" id="rules-saved-agent-${esc(p.id)}">Saved</span>
    </div>
    <div class="rules-label" style="margin-top:14px">Shared Baseline (SHARED_RULES.md)</div>
    <textarea spellcheck="true" class="rules-textarea" id="rules-shared-${esc(p.id)}" rows="8"
      placeholder="Shared rules applied to all projects...">${esc(loaded.shared_rules || '')}</textarea>
    <div style="display:flex;align-items:center;gap:8px;margin-top:6px;flex-shrink:0">
      <button class="btn-save-rules" onclick="saveSharedRules('${window.jsAttr(p.id)}')">Save Shared Rules</button>
      <span class="rules-saved" id="rules-saved-shared-${esc(p.id)}">Saved</span>
    </div>
  </div>`;
}

function rulesPanelHTML(p) {
  const pp = p.project_path || '';
  if (!pp) return '';

  const loaded = rulesLoaded[p.id];
  const hasContent = loaded && (loaded.agent_rules || loaded.shared_rules);

  return `<div class="rules-panel">
    <div class="rules-toggle" onclick="toggleRulesPanel('${window.jsAttr(p.id)}')">
      <div class="section-title" style="margin-bottom:0">Rules</div>
      <span class="rules-chevron" id="rules-chevron-${esc(p.id)}">&#9654;</span>
    </div>
    <div class="rules-body" id="rules-body-${esc(p.id)}">
      <div class="rules-label">Agent Rules (AGENT_RULES.md)</div>
      <textarea spellcheck="true" class="rules-textarea" id="rules-agent-${esc(p.id)}" rows="6"
        placeholder="Loading...">${esc(loaded ? loaded.agent_rules : '')}</textarea>
      <div style="display:flex;align-items:center;gap:8px;margin-top:6px">
        <button class="btn-save-rules" onclick="saveProjectRules('${window.jsAttr(p.id)}')">Save Agent Rules</button>
        <span class="rules-saved" id="rules-saved-agent-${esc(p.id)}">Saved</span>
      </div>
      <div class="rules-label" style="margin-top:14px">Shared Baseline (SHARED_RULES.md)</div>
      <textarea spellcheck="true" class="rules-textarea" id="rules-shared-${esc(p.id)}" rows="6"
        placeholder="Loading...">${esc(loaded ? loaded.shared_rules : '')}</textarea>
      <div style="display:flex;align-items:center;gap:8px;margin-top:6px">
        <button class="btn-save-rules" onclick="saveSharedRules('${window.jsAttr(p.id)}')">Save Shared Rules</button>
        <span class="rules-saved" id="rules-saved-shared-${esc(p.id)}">Saved</span>
      </div>
    </div>
  </div>`;
}

async function toggleRulesPanel(projectId) {
  const body = document.getElementById(`rules-body-${projectId}`);
  const chevron = document.getElementById(`rules-chevron-${projectId}`);
  if (!body) return;

  const isOpen = body.classList.contains('open');
  body.classList.toggle('open');
  chevron?.classList.toggle('open');

  if (!isOpen && !rulesLoaded[projectId]) {
    await loadRules(projectId);
  }
}

async function loadRules(projectId) {
  try {
    const res = await fetch(API_BASE + `/api/project/${projectId}/rules`);
    const data = await res.json();
    rulesLoaded[projectId] = data;
    const agentEl = document.getElementById(`rules-agent-${projectId}`);
    const sharedEl = document.getElementById(`rules-shared-${projectId}`);
    if (agentEl) agentEl.value = data.agent_rules || '';
    if (sharedEl) sharedEl.value = data.shared_rules || '';
  } catch(e) {}
}

async function saveProjectRules(projectId) {
  const el = document.getElementById(`rules-agent-${projectId}`);
  if (!el) return;
  const text = el.value;
  try {
    const result = await humanProofFetch(API_BASE + `/api/project/${projectId}/rules`, {
      method: 'PUT',
      body: JSON.stringify({ agent_rules: text })
    }, { title: 'Save project rules' });
    if (!result) return;
    if (!result.ok) { alert(result.body.message || result.body.error || 'Failed to save rules'); return; }
    if (rulesLoaded[projectId]) rulesLoaded[projectId].agent_rules = text;
    flashSaved(`rules-saved-agent-${projectId}`);
  } catch(e) { alert('Failed to save rules'); }
}

async function saveSharedRules(projectId) {
  const el = document.getElementById(`rules-shared-${projectId}`);
  if (!el) return;
  const text = el.value;
  try {
    const result = await humanProofFetch(API_BASE + '/api/rules/shared', {
      method: 'PUT',
      body: JSON.stringify({ shared_rules: text })
    }, { title: 'Save shared rules' });
    if (!result) return;
    if (!result.ok) { alert(result.body.message || result.body.error || 'Failed to save shared rules'); return; }
    if (rulesLoaded[projectId]) rulesLoaded[projectId].shared_rules = text;
    flashSaved(`rules-saved-shared-${projectId}`);
  } catch(e) { alert('Failed to save shared rules'); }
}

function flashSaved(elId) {
  const el = document.getElementById(elId);
  if (!el) return;
  el.classList.add('show');
  setTimeout(() => el.classList.remove('show'), 2000);
}

// ── Auto-size name input ─────────────────────────────────────────────────────
// ── Modal tab switching ─────────────────────────────────────────────────────

async function openRulesModal(projectId) {
  const modalId = '__rules_' + projectId;
  if (openModals.has(modalId)) {
    const entry = openModals.get(modalId);
    if (entry.minimized) restoreModal(modalId);
    focusModal(modalId);
    return;
  }

  const p = allProjects.find(x => x.id === projectId);
  if (!p) return;

  if (!rulesLoaded[projectId]) {
    try {
      const res = await fetch(API_BASE + `/api/project/${projectId}/rules`);
      rulesLoaded[projectId] = await res.json();
    } catch(e) {
      rulesLoaded[projectId] = { agent_rules: '', shared_rules: '' };
    }
  }

  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  content.style.height = '60vh';
  content.innerHTML = `
    <div class="modal-header" style="padding:16px 24px 12px 28px">
      <div class="modal-window-controls">
        <button class="modal-minimize" onclick="minimizeModal('${esc(modalId)}')" title="Minimize">&#x2015;</button>
        <button class="modal-close" onclick="closeModalById('${esc(modalId)}')" title="Close">&#10005;</button>
      </div>
      <h2 style="margin:0;font-size:18px;font-weight:700;color:var(--text)">Rules &mdash; ${esc(p.name || p.id)}</h2>
    </div>
    <div class="rules-editor">
      ${rulesTabHTML(p)}
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);

  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);
}


// ── Emoji picker (agent-chat composers) ──────────────────────────────────────
// A small popover, not the project-emoji modal in modal-manager.js: that one is
// a single-pick dialog bound to a project id, this one inserts at the caret and
// stays open for several picks. At <=960px the button lives INSIDE the composer
// pill, left (WhatsApp pattern, Ron 2026-10-02); outside a pill it stays hidden.
let _chatEmojiPop = null;   // { el, textareaId, btn, phone, w }
// Phone layout: the picker opens as a full-width strip above the composer pill,
// placed against the VISUAL viewport so an open keyboard never hides it or
// pushes it off-screen.
const _emojiPhone = () => window.matchMedia('(max-width: 960px)').matches;

function emojiBtnHTML(textareaId) {
  // onmousedown preventDefault keeps the textarea focused (and its caret) while
  // the button is pressed.
  return `<button class="btn-emoji" type="button" id="btn-emoji-${textareaId}"
    title="Emoji (Windows: press Win + . for the OS picker)" aria-label="Insert emoji"
    aria-haspopup="true" onmousedown="event.preventDefault()"
    onclick="toggleChatEmojiPicker('${textareaId}')">&#128578;</button>`;
}

function closeChatEmojiPicker() {
  const pop = _chatEmojiPop;
  if (!pop) return;
  _chatEmojiPop = null;
  pop.el.remove();
  document.removeEventListener('mousedown', _chatEmojiOutside, true);
  document.removeEventListener('keydown', _chatEmojiKey, true);
  window.removeEventListener('resize', _chatEmojiResize);
  _chatEmojiTimers.forEach(clearTimeout); _chatEmojiTimers = [];
  if (window.visualViewport) {
    window.visualViewport.removeEventListener('resize', _chatEmojiPlaceSoon);
    window.visualViewport.removeEventListener('scroll', _chatEmojiPlaceSoon);
  }
}
// Desktop: any resize closes it (anchored by pixel). Phone: the keyboard
// opening/closing is a HEIGHT-only resize, so re-place instead of closing; a
// width change (rotation) still closes it.
function _chatEmojiResize() {
  const pop = _chatEmojiPop;
  if (!pop) return;
  if (pop.phone && window.innerWidth === pop.w) { _chatEmojiPlaceSoon(); return; }
  closeChatEmojiPicker();
}
// The mobile modal re-fits its height a beat AFTER the keyboard resize (mobile.js
// drives it from visualViewport), so the pill moves after our first placement.
// Re-place as it settles.
let _chatEmojiTimers = [];
function _chatEmojiPlaceSoon() {
  _chatEmojiPlace();
  _chatEmojiTimers.forEach(clearTimeout);
  _chatEmojiTimers = [100, 300, 700].map(ms => setTimeout(_chatEmojiPlace, ms));
}
function _chatEmojiPlace() {
  const pop = _chatEmojiPop;
  if (!pop) return;
  if (!pop.btn.isConnected) { closeChatEmojiPicker(); return; }
  const el = pop.el;
  const vv = window.visualViewport;
  const vw = vv ? vv.width : window.innerWidth;
  const vl = vv ? vv.offsetLeft : 0;
  const vt = vv ? vv.offsetTop : 0;
  if (pop.phone) {
    // Anchor to the whole pill, not just the button.
    const r = (pop.btn.closest('.composer-field') || pop.btn).getBoundingClientRect();
    const w = Math.min(vw - 16, 360);
    el.style.width = w + 'px';
    el.style.left = Math.round(vl + (vw - w) / 2) + 'px';
    el.style.maxHeight = Math.max(120, Math.min(280, r.top - 6 - vt - 8)) + 'px';
    el.style.bottom = 'auto';
    el.style.top = Math.max(vt + 8, Math.round(r.top - 6 - el.offsetHeight)) + 'px';
  } else {
    // Above the button, right edges aligned, clamped inside the viewport.
    const r = pop.btn.getBoundingClientRect();
    const w = el.offsetWidth;
    el.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w)) + 'px';
    el.style.bottom = Math.max(8, window.innerHeight - r.top + 6) + 'px';
  }
}
function _chatEmojiOutside(ev) {
  const pop = _chatEmojiPop;
  if (!pop) return;
  if (pop.el.contains(ev.target) || (pop.btn && pop.btn.contains(ev.target))) return;
  closeChatEmojiPicker();
}
function _chatEmojiKey(ev) {
  if (ev.key !== 'Escape' || !_chatEmojiPop) return;
  const ta = document.getElementById(_chatEmojiPop.textareaId);
  ev.stopPropagation();   // this Esc dismisses the picker, nothing underneath it
  closeChatEmojiPicker();
  if (ta) ta.focus();
}

// Insert at the textarea's caret (replacing any selection), keep focus, and fire
// `input` so the composer's autosize / draft handlers see the change.
function insertEmojiAtCaret(textareaId, emoji) {
  const ta = document.getElementById(textareaId);
  if (!ta) { closeChatEmojiPicker(); return false; }
  const start = ta.selectionStart == null ? ta.value.length : ta.selectionStart;
  const end = ta.selectionEnd == null ? start : ta.selectionEnd;
  ta.setRangeText(emoji, start, end, 'end');
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  // The tray stays open for several picks on phone and desktop alike (Ron,
  // 2026-12-15, reversing his 2026-10-02 close-after-one-pick on phones). It
  // closes on an outside tap, Esc, or the emoji button. Keep the caret in the
  // field so the keyboard stays up.
  ta.focus();
  return true;
}

function chatEmojiCellsHTML(list) {
  return list.map(emoji => `<button type="button" class="cep-cell" data-emoji="${emoji}">${emoji}</button>`).join('');
}

function renderRecentChatEmoji(row, list) {
  row.hidden = list.length === 0;
  row.innerHTML = `<div class="cep-label">Recent</div><div class="cep-grid">${chatEmojiCellsHTML(list)}</div>`;
}

function toggleChatEmojiPicker(textareaId) {
  const wasOpenHere = _chatEmojiPop && _chatEmojiPop.textareaId === textareaId;
  closeChatEmojiPicker();
  if (wasOpenHere) return;
  const btn = document.getElementById(`btn-emoji-${textareaId}`);
  if (!btn) return;
  const el = document.createElement('div');
  el.className = 'chat-emoji-pop';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', 'Emoji picker');
  el.innerHTML = CHAT_EMOJI_GROUPS.map(([label, list]) => `
    <div class="cep-label">${label}</div>
    <div class="cep-grid">${chatEmojiCellsHTML(list)}</div>`
  ).join('');
  const recentRow = document.createElement('section');
  recentRow.className = 'cep-recent';
  recentRow.setAttribute('aria-label', 'Recent emoji');
  renderRecentChatEmoji(recentRow, readRecentChatEmoji());
  el.prepend(recentRow);
  // Cells must not steal focus from the textarea, or the caret is lost.
  el.addEventListener('mousedown', ev => ev.preventDefault());
  el.addEventListener('click', ev => {
    const cell = ev.target.closest('.cep-cell');
    if (!cell || !insertEmojiAtCaret(textareaId, cell.dataset.emoji)) return;
    const recent = rememberChatEmoji(cell.dataset.emoji);
    if (recentRow.isConnected) renderRecentChatEmoji(recentRow, recent);
  });
  document.body.appendChild(el);
  _chatEmojiPop = { el, textareaId, btn, phone: _emojiPhone(), w: window.innerWidth };
  _chatEmojiPlace();
  document.addEventListener('mousedown', _chatEmojiOutside, true);
  document.addEventListener('keydown', _chatEmojiKey, true);
  window.addEventListener('resize', _chatEmojiResize);
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', _chatEmojiPlaceSoon);
    window.visualViewport.addEventListener('scroll', _chatEmojiPlaceSoon);
  }
}

// ── interop: window re-exposure for inline/generated/cross-module callers ──
window.emojiBtnHTML = emojiBtnHTML;
window.toggleChatEmojiPicker = toggleChatEmojiPicker;
window.closeChatEmojiPicker = closeChatEmojiPicker;
window.insertEmojiAtCaret = insertEmojiAtCaret;
window.micBtnHTML = micBtnHTML;
window.cameraInputHTML = cameraInputHTML;
window.cameraBtnHTML = cameraBtnHTML;
window.triggerAgentCamera = triggerAgentCamera;
window.composerActionHTML = composerActionHTML;
window.syncComposerAction = syncComposerAction;
window.syncAllComposerActions = syncAllComposerActions;
window.handleAgentAttachPick = handleAgentAttachPick;
window.renderAgentImagePreviews = renderAgentImagePreviews;
window.uploadAgentImages = uploadAgentImages;
window.buildTaskWithImages = buildTaskWithImages;
window.clearAgentImages = clearAgentImages;
window.flashSaved = flashSaved;
window.openRulesModal = openRulesModal;
window.removeAgentImage = removeAgentImage;
window.saveProjectRules = saveProjectRules;
window.saveSharedRules = saveSharedRules;
window.toggleAgentMic = toggleAgentMic;
window.toggleRulesPanel = toggleRulesPanel;
