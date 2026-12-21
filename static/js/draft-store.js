// Unsent words in a chat box survive a page reload.
//
// textareaValues (index.html) is the SPA's record of what stands in a box, and
// every place that sends or restores a message already writes or deletes it
// there. This file wraps that object, so those same writes and deletes also
// reach localStorage: one entry per chat box, 300 ms after the last key.
//
// Chat boxes only. textareaValues also holds the rules and memory editors, and
// old text put back into one of those could overwrite newer text.
// Never for an Incognito chat. Storage is optional: any failure is swallowed,
// typing must not depend on it.
const PREFIX = 'mc_draft_v1:';
const FOLLOWUP = 'agent-followup-';
const TASK = 'agent-task-';
const DELAY_MS = 300;
const MAX_CHARS = 50000;                     // longer than this is not kept at all
const MAX_ENTRIES = 30;                      // the oldest go first
const MAX_AGE_MS = 14 * 24 * 3600 * 1000;

const raw = textareaValues;
const entries = new Map();   // box id -> {t: text, at: ms, c: the engine's own chat id}; mirrors localStorage
const timers = new Map();
const sending = new Map();   // box id -> [{text}]: messages whose files are still on their way

const isChatBox = id => typeof id === 'string'
  && (id.startsWith(TASK) || (id.startsWith(FOLLOWUP) && !id.startsWith(FOLLOWUP + '_pending_')));

const offRecord = row => !!(row && (row.incognito || row.off_record));

function projectIsPrivate(pid) {
  return pid === '_incognito' || pid === window.LearnPractice?.PID
    || !!allProjects.find(p => p.id === pid)?._is_incognito_project;
}

function chatIds(sid) {
  const c = agentStatusCache[sid] || {};
  return [sid, c.claudeSessionId, c.providerSessionId].filter(Boolean);
}

// 'public', 'private', or 'unknown' (nothing loaded so far says which).
function privacy(id) {
  if (id.startsWith(TASK)) {
    const pid = id.slice(TASK.length);
    if (projectIsPrivate(pid) || incognitoToggle[pid]) return 'private';
    const armed = pendingResumeId[pid];
    const row = armed && (conversationsCache[pid] || []).find(c =>
      c.claude_session_id === armed || c.provider_session_id === armed);
    return offRecord(row) ? 'private' : 'public';
  }
  const sid = id.slice(FOLLOWUP.length);
  const cache = agentStatusCache[sid];
  const hist = agentHistory.find(h => h.sessionId === sid);
  const pid = cache?.projectId || hist?.projectId;
  if (projectIsPrivate(pid) || cache?.incognito || hist?.incognito) return 'private';
  const ids = chatIds(sid);
  const rows = (conversationsCache[pid] || []).filter(c =>
    [c.mc_session_id, c.claude_session_id, c.provider_session_id].some(x => x && ids.includes(x)));
  if (rows.some(offRecord)) return 'private';
  // A chat opened from its transcript carries no flag; its list row does.
  return cache?.incognito === false || hist?.incognito === false || rows.length ? 'public' : 'unknown';
}

function drop(id) {
  clearTimeout(timers.get(id));
  timers.delete(id);
  if (!entries.delete(id)) return;
  try { localStorage.removeItem(PREFIX + id); } catch { /* storage is optional */ }
}

// An entry that is already there was allowed once, and a chat keeps its kind.
function mayKeep(id) {
  const state = privacy(id);
  return state === 'public' || (state === 'unknown' && entries.has(id));
}

function save(id) {
  clearTimeout(timers.get(id));
  timers.delete(id);
  const held = (sending.get(id) || []).map(m => m.text);
  const text = [...held, mayKeep(id) ? raw[id] : ''].filter(t => t && t.trim()).join('\n\n');
  if (!text || text.length > MAX_CHARS) return drop(id);
  const sid = id.startsWith(FOLLOWUP) ? id.slice(FOLLOWUP.length) : '';
  const entry = { t: text, at: Date.now(), c: (sid && chatIds(sid)[1]) || '' };
  if (held.length) entry.s = 1;   // another window must not offer these for sending
  try {
    localStorage.setItem(PREFIX + id, JSON.stringify(entry));
    entries.set(id, entry);
  } catch {
    // Full or blocked. An older half of the message must not come back as if
    // it were the message.
    entries.set(id, entry);
    drop(id);
    return;
  }
  if (entries.size > MAX_ENTRIES) {
    [...entries].sort((a, b) => a[1].at - b[1].at).slice(0, entries.size - MAX_ENTRIES)
      .forEach(([old]) => drop(old));
  }
}

// The box is empty, but the message is not out yet: its files are being uploaded.
// Its words stay on disk until the returned function is called, so a reload in
// between brings them back. Call it right before the message is posted.
function hold(id, text) {
  if (!isChatBox(id) || !text || !mayKeep(id)) return () => {};
  const mine = { text };
  sending.set(id, [...(sending.get(id) || []), mine]);
  save(id);
  return () => {
    const left = (sending.get(id) || []).filter(m => m !== mine);
    if (left.length) sending.set(id, left); else sending.delete(id);
    save(id);
  };
}

function flush() { for (const id of [...timers.keys()]) save(id); }

function parse(json) {
  try {
    const e = JSON.parse(json);
    return e && typeof e.t === 'string' && e.t.length <= MAX_CHARS
      && Date.now() - e.at < MAX_AGE_MS ? { t: e.t, at: e.at, c: e.c || '', s: e.s } : null;
  } catch { return null; }
}

function setBox(id, text) {
  if (text) raw[id] = text; else delete raw[id];
  const el = document.getElementById(id);
  if (!el || el.value === text) return;
  el.value = text;
  window.syncComposerAction?.(id);
}

// After a chat window is drawn: put the words back, and forget an entry whose
// box has become an Incognito one.
function settle(root) {
  root.querySelectorAll(`textarea[id^="${FOLLOWUP}"], textarea[id^="${TASK}"]`).forEach(el => {
    const id = el.id;
    if (!isChatBox(id)) return;
    if (entries.has(id) && privacy(id) === 'private') save(id);   // keeps only what is being sent
    if (raw[id] === undefined && id.startsWith(FOLLOWUP)) adoptByChat(id);
    if (!el.value && raw[id]) el.value = raw[id];
  });
}

// The box is named after our session id. A chat that comes back under another
// one (opened from its transcript) is found by the engine's own chat id.
function adoptByChat(id) {
  const ids = chatIds(id.slice(FOLLOWUP.length));
  for (const [old, e] of entries) {
    const oldSid = old.startsWith(FOLLOWUP) ? old.slice(FOLLOWUP.length) : '';
    if (!oldSid || old === id || agentStatusCache[oldSid]) continue;
    if (!ids.includes(oldSid) && !(e.c && ids.includes(e.c))) continue;
    if (privacy(id) === 'private') return;
    raw[id] = e.t;
    delete raw[old];
    entries.set(id, e);          // allowed under its old name
    drop(old);
    save(id);
    return;
  }
}

try {
  for (const key of Object.keys(localStorage)) {
    if (!key.startsWith(PREFIX)) continue;
    const id = key.slice(PREFIX.length);
    const e = isChatBox(id) && parse(localStorage.getItem(key));
    if (!e) { localStorage.removeItem(key); continue; }
    entries.set(id, e);
    if (raw[id] === undefined) raw[id] = e.t;
  }
} catch { /* storage is optional */ }

textareaValues = new Proxy(raw, {
  set(target, id, value) {
    target[id] = value;
    if (isChatBox(id)) {
      clearTimeout(timers.get(id));
      timers.set(id, setTimeout(() => save(id), DELAY_MS));
    }
    return true;
  },
  deleteProperty(target, id) {
    delete target[id];
    if (sending.has(id)) save(id); else if (isChatBox(id)) drop(id);
    return true;
  },
});

// A popped-out chat window shares this storage. What it sends or changes is
// followed here, unless this window holds words of its own.
window.addEventListener('storage', ev => {
  if (!ev.key || !ev.key.startsWith(PREFIX)) return;
  const id = ev.key.slice(PREFIX.length);
  if (!isChatBox(id)) return;
  const mine = raw[id] || '';
  const known = entries.get(id)?.t;
  const next = ev.newValue ? parse(ev.newValue) : null;
  if (next) entries.set(id, next); else entries.delete(id);
  if (mine && mine !== known && mine !== parse(ev.oldValue)?.t) return;
  clearTimeout(timers.get(id));
  timers.delete(id);
  setBox(id, next && !next.s ? next.t : '');
});

window.addEventListener('pagehide', flush);
window.addEventListener('blur', flush);
document.addEventListener('visibilitychange', () => { if (document.hidden) flush(); });

// `prefill`: text the app puts in a box. It is not kept until the person edits it.
window.mcDrafts = {
  settle, hold, prefill: (id, text) => { raw[id] = text; },
  chatPrivacy: sid => privacy(FOLLOWUP + sid),
};
