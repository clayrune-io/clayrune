// One budget for every live connection a browser holds to Clayrune.
//
// Over plain HTTP/1.1 (localhost, the LAN) a browser opens at most 6 connections
// to one server, all its windows together. A live stream keeps its connection
// until it ends, so with 6 of them open no request leaves the browser: the grid
// stops, Send and Stop never arrive. At most MAX_LIVE streams are held, over all
// windows and all kinds (chats, popped-out chats, terminals, the browser pane,
// hivemind, beacon), so that two connections stay free for requests. What gets no
// stream is kept current by its poll. Over the tunnel (HTTP/2) the limit does not
// exist, but the budget is the same: the page cannot tell for sure.
//
// How the windows agree: each window writes only its OWN list to localStorage
// (what it holds, what it waits for). Everyone ranks the same lists the same way
// and closes its own streams that fall outside the first four. No shared counter,
// so no lock and nothing to repair; it works on the LAN address, where
// navigator.locks does not exist. Two windows opening at the same moment can go
// over for the time one storage event takes. Without storage each window keeps
// the budget by itself.
//
// A window gives its place back when it closes. One that crashed does not answer
// a ping, and its list is removed. A ping travels as a storage event, which also
// reaches a minimized window whose timers are throttled.
export const MAX_LIVE = 4;

const PREFIX = 'mc_live_v1:';
const PING = 'mc_live_ping';
const BEAT_MS = 5000;
const QUIET_MS = 12000;    // a list older than this is asked whether its window lives
const REPLY_MS = 3000;
const ASK_MS = 10000;      // how long a refused chat stays in line; the poll asks again

// Rank, best first. 0 is given to one chat only: the one last looked at.
const LOOKED_AT = 0;
const NO_GOOD_POLL = 1;    // the browser pane, terminals
const SENDING = 1.5;       // its stream was opened on purpose seconds ago
const ON_SCREEN = 2;
const REPORTS = 3;         // hivemind, beacon
const OUT_OF_SIGHT = 3.5;  // a pane or terminal that is minimized, or in a hidden window
const BACKGROUND = 4;

const me = Math.random().toString(36).slice(2) + Date.now().toString(36);
const popped = window.__mcPopout?.sid || '';
const viewedAt = {};         // chat -> when it was last looked at
const since = {};            // key -> when it was first wanted; the older one stays
const wants = new Map();     // everything but chats: key -> {tier, v, open, close, on}
const asks = new Map();      // chat waiting for another window to let go -> {pid, until}
const yielded = new Map();   // chat popped out elsewhere -> project id
let frontAt = Date.now();    // when somebody last used this window
let written = '';
let away = false;            // page hidden for good or frozen: hold nothing
let settling = false, queued = false;

// ── what this window holds and wants ────────────────────────────────────────

function screenChats() {
  const ids = new Set();
  let front = null, z = -Infinity;
  for (const [pid, entry] of openModals) {
    if (entry?.minimized) continue;
    for (const sid of [activeAgentTab[pid], splitAgentTab[pid]]) if (sid) ids.add(sid);
    if (activeAgentTab[pid] && (entry?.zIndex || 0) >= z) { z = entry?.zIndex || 0; front = activeAgentTab[pid]; }
  }
  return { ids, front };
}

function chatRow(sid, screen) {
  const seen = !document.hidden && screen.ids.has(sid);
  if (seen && !viewedAt[sid]) viewedAt[sid] = Date.now();
  const sending = _sendInFlight[sid] && Date.now() - _sendInFlight[sid] < 8000;
  const v = Math.max(viewedAt[sid] || 0, seen && screen.front === sid ? frontAt : 0);
  return row('chat:' + sid, seen ? ON_SCREEN : sending ? SENDING : BACKGROUND, v);
}

function row(key, tier, v) {
  return { key, tier, v, s: since[key] || (since[key] = Date.now()), win: me };
}

function wantRow([key, w]) {
  const unseen = document.hidden || openModals.get(key)?.minimized;
  return row(key, unseen ? OUT_OF_SIGHT : w.tier, w.v);
}

function mine() {
  const screen = screenChats();
  const now = Date.now();
  for (const [sid, a] of asks) if (a.until < now || agentEventSources[sid]) asks.delete(sid);
  const chats = Object.keys(agentEventSources).map(sid => chatRow(sid, screen));
  const own = [...wants];
  const held = chats.concat(own.filter(([, w]) => w.on).map(wantRow));
  const waiting = [...asks.keys()].map(sid => chatRow(sid, screen))
    .concat(own.filter(([, w]) => !w.on).map(wantRow));
  const live = new Set(held.concat(waiting).map(r => r.key));
  for (const key of Object.keys(since)) if (!live.has(key)) delete since[key];
  return { held, waiting };
}

// ── the other windows ───────────────────────────────────────────────────────

const pack = r => [r.key, r.tier, r.v, r.s];
const unpack = win => r => ({ key: r[0], tier: r[1], v: r[2], s: r[3], win });

function others() {
  const out = [];
  try {
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(PREFIX) || key === PREFIX + me) continue;
      let e = null;
      try { e = JSON.parse(localStorage.getItem(key)); } catch { /* not a list */ }
      if (!e || !Array.isArray(e.held) || !Array.isArray(e.waiting)) { localStorage.removeItem(key); continue; }
      const win = key.slice(PREFIX.length);
      out.push({ win, at: e.at, pop: e.pop || '', held: e.held.map(unpack(win)), waiting: e.waiting.map(unpack(win)) });
    }
  } catch { /* storage is optional */ }
  return out;
}

function publish(force) {
  if (away) return;
  const { held, waiting } = mine();
  const list = { pop: popped, held: held.map(pack), waiting: waiting.map(pack) };
  const text = JSON.stringify(list);
  if (!force && text === written) return;
  try {
    localStorage.setItem(PREFIX + me, JSON.stringify({ at: Date.now(), ...list }));
    written = text;
  } catch { /* full or blocked: this window keeps the budget by itself */ }
}

const quiet = w => Math.abs(Date.now() - w.at) > QUIET_MS;

function askQuietOnes() {
  const asked = others().filter(quiet);
  if (!asked.length) return;
  try { localStorage.setItem(PING, me + ':' + Date.now()); } catch { return; }
  setTimeout(() => {
    let removed = false;
    for (const w of others()) {
      if (!asked.some(a => a.win === w.win && a.at === w.at)) continue;
      try { localStorage.removeItem(PREFIX + w.win); removed = true; } catch { /* optional */ }
    }
    if (removed) settle();
  }, REPLY_MS);
}

// ── who gets a connection ───────────────────────────────────────────────────

function winners(rows) {
  const looked = rows.filter(r => r.tier === ON_SCREEN && r.key.startsWith('chat:')).sort((a, b) => b.v - a.v)[0];
  const tier = r => (looked && r.key === looked.key && r.win === looked.win ? LOOKED_AT : r.tier);
  return new Set([...rows].sort((a, b) => tier(a) - tier(b) || b.v - a.v || a.s - b.s
    || (a.win + a.key < b.win + b.key ? -1 : 1)).slice(0, MAX_LIVE).map(r => r.win + r.key));
}

function letGo(key) {
  if (!key.startsWith('chat:')) {
    const w = wants.get(key);
    if (w?.on) { w.on = false; w.close(); }
    return;
  }
  const sid = key.slice(5);
  try { agentEventSources[sid]?.close(); } catch { /* already closed */ }
  delete agentEventSources[sid];
  if (agentSSEWatchdogs[sid]) {
    clearInterval(agentSSEWatchdogs[sid]);
    delete agentSSEWatchdogs[sid];
  }
}

function settle() {
  if (settling || away) return;
  settling = true;
  try {
    const rest = others();
    const out = new Set(rest.map(w => w.pop).filter(Boolean));
    if (!popped) {
      for (const sid of Object.keys(agentEventSources)) if (out.has(sid)) yieldChat(sid);
      for (const sid of asks.keys()) if (out.has(sid)) asks.delete(sid);
    }
    let own = mine();
    const foreign = rest.flatMap(w => w.held);
    const top = winners(rest.flatMap(w => w.held.concat(w.waiting)).concat(own.held, own.waiting));
    for (const r of own.held) if (!top.has(me + r.key)) letGo(r.key);
    own = mine();
    let room = MAX_LIVE - foreign.length - own.held.length;
    for (const r of own.waiting) {
      if (room <= 0) break;
      if (!top.has(me + r.key)) continue;
      room--;
      if (r.key.startsWith('chat:')) {
        const sid = r.key.slice(5), pid = asks.get(sid).pid;
        asks.delete(sid);
        if (['running', 'idle'].includes(agentStatusCache[sid]?.status)) connectAgentStream(pid, sid);
      } else {
        const w = wants.get(r.key);
        w.on = true;
        w.open();
      }
    }
    const screen = screenChats();
    for (const [sid, pid] of [...yielded]) {
      if (out.has(sid)) continue;
      yielded.delete(sid);
      if (screen.ids.has(sid) && agentStatusCache[sid]?.status === 'running') connectAgentStream(pid, sid);
    }
  } finally {
    settling = false;
    publish();
  }
}

function settleSoon() {
  if (queued) return;
  queued = true;
  queueMicrotask(() => { queued = false; settle(); });
}

// The popped-out window shows this chat live; this one follows it by the poll.
function yieldChat(sid) {
  const pid = agentStatusCache[sid]?.projectId;
  if (pid) yielded.set(sid, pid);
  letGo('chat:' + sid);
}

// May this chat open a stream now? connectAgentStream asks before it opens one.
// When another window has to let go first, the answer is no and the stream is
// opened from settle() as soon as it did.
export function admitAgentStream(sessionId, projectId) {
  const rest = others();
  if (!popped && rest.some(w => w.pop === sessionId)) {
    yielded.set(sessionId, projectId || agentStatusCache[sessionId]?.projectId);
    if (agentEventSources[sessionId]) letGo('chat:' + sessionId);
    return false;
  }
  const own = mine();
  const key = 'chat:' + sessionId;
  const held = own.held.filter(r => r.key !== key);
  const waiting = own.waiting.filter(r => r.key !== key);
  const top = winners(rest.flatMap(w => w.held.concat(w.waiting)).concat(held, waiting, chatRow(sessionId, screenChats())));
  if (!top.has(me + key)) { asks.delete(sessionId); return false; }
  let mineLeft = 0;
  for (const r of held) { if (top.has(me + r.key)) mineLeft++; else letGo(r.key); }
  if (rest.reduce((n, w) => n + w.held.length, 0) + mineLeft < MAX_LIVE) { asks.delete(sessionId); return true; }
  asks.set(sessionId, { pid: projectId || agentStatusCache[sessionId]?.projectId, until: Date.now() + ASK_MS });
  publish();
  askQuietOnes();
  return false;
}

export function noteAgentViewed(sessionId) {
  if (sessionId) viewedAt[sessionId] = Date.now();
}

// Everything that is not a chat. `open` is called when there is a connection for
// it, `close` when it has to give it up (it may be opened again later).
// `key` is the id of its modal, so that the one last clicked comes first.
// Returns the function that ends the wish; call it when the stream is over.
function want(key, kind, { open, close }) {
  const w = { tier: kind === 'report' ? REPORTS : NO_GOOD_POLL, v: Date.now(), open, close, on: false };
  wants.set(key, w);
  settle();
  if (!w.on) askQuietOnes();
  return () => {
    if (wants.get(key) !== w) return;
    wants.delete(key);
    settleSoon();
  };
}

// ── wiring ──────────────────────────────────────────────────────────────────

// Many places close a chat's stream by deleting its entry. Each of them frees a
// connection, and the other windows have to hear about it.
agentEventSources = new Proxy(agentEventSources, {
  set(target, sid, es) { target[sid] = es; settleSoon(); return true; },
  deleteProperty(target, sid) { delete target[sid]; settleSoon(); return true; },
});

window.addEventListener('storage', ev => {
  if (ev.key === PING || ev.key === null) return publish(true);
  if (!ev.key.startsWith(PREFIX)) return;
  if (ev.key === PREFIX + me) { if (!ev.newValue) publish(true); return; }
  settle();
});

let lastFront = null;
function frontChanged() {
  if (focusedModalId === lastFront) return;
  lastFront = focusedModalId;
  const w = wants.get(lastFront);
  if (w) w.v = Date.now();
  settle();
}

function used() {
  setTimeout(frontChanged, 0);   // after the click has done its work
  const now = Date.now();
  if (now - frontAt < 1000) return;
  frontAt = now;
  noteAgentViewed(screenChats().front);
  settleSoon();
}
window.addEventListener('focus', used);
document.addEventListener('pointerdown', used, true);
document.addEventListener('keydown', used, true);
document.addEventListener('visibilitychange', settleSoon);

function leave() {
  away = true;
  written = '';
  try { localStorage.removeItem(PREFIX + me); } catch { /* optional */ }
}
function back() { if (away) { away = false; settle(); } }
window.addEventListener('pagehide', leave);
window.addEventListener('pageshow', back);
// A frozen page runs no code, so it could not answer; it lets go first.
document.addEventListener('freeze', () => {
  for (const r of mine().held) letGo(r.key);
  leave();
});
document.addEventListener('resume', back);

setInterval(() => { settle(); publish(true); askQuietOnes(); }, BEAT_MS);
publish(true);

window.mcLive = { want };
window.admitAgentStream = admitAgentStream;
window.noteAgentViewed = noteAgentViewed;
