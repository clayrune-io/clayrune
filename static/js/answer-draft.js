// A half-filled answer card keeps its picks and typed words.
//
// One entry per question id: the picked options and the text of each "Other"
// box. Kept in this page for every chat, and in localStorage for a chat that is
// not Incognito, so closing the chat, a reload and a restart all bring it back.
// Used by the card in the chat (conversation.js) and the one on the overview
// (answer-in-place.js); both draw the same fields. Storage is optional: a
// failure is swallowed, answering must not depend on it.
const PREFIX = 'mc_answer_v1:';
const MAX_CHARS = 50000;
const MAX_ENTRIES = 30;
const MAX_AGE_MS = 14 * 24 * 3600 * 1000;

const drafts = new Map();   // question id -> {s: session id, at: ms, k: may be on disk, a: [{p: [labels], o: text}]}

function parse(json) {
  try {
    const d = JSON.parse(json);
    return d && Array.isArray(d.a) && Date.now() - d.at < MAX_AGE_MS ? d : null;
  } catch { return null; }
}

// An entry that is already on disk was allowed once, and a chat keeps its kind.
function mayStore(qid, d) {
  const state = window.mcDrafts?.chatPrivacy(d.s) || 'unknown';
  return state === 'public' || (state === 'unknown' && !!drafts.get(qid)?.k);
}

function store(qid, d, isPublic) {
  d.k = isPublic || mayStore(qid, d);
  drafts.set(qid, d);
  const json = JSON.stringify(d);
  try {
    if (json.length <= MAX_CHARS && d.k) localStorage.setItem(PREFIX + qid, json);
    else localStorage.removeItem(PREFIX + qid);
  } catch {
    // Full or blocked. An older half must not come back as if it were this one.
    try { localStorage.removeItem(PREFIX + qid); } catch { /* storage is optional */ }
  }
  if (drafts.size > MAX_ENTRIES) {
    [...drafts].sort((x, y) => x[1].at - y[1].at).slice(0, drafts.size - MAX_ENTRIES).forEach(([old]) => drop(old));
  }
}

function drop(qid) {
  const d = drafts.get(qid) || null;
  if (!drafts.delete(qid)) return null;
  try { localStorage.removeItem(PREFIX + qid); } catch { /* storage is optional */ }
  return d;
}

// The server said this chat waits for nothing (any more).
function dropChat(sessionId) {
  for (const [qid, d] of [...drafts]) if (d.s === sessionId) drop(qid);
}

// One element per question. The one-question card with buttons has only its
// "Other" field.
function groups(card) {
  const form = [...card.querySelectorAll('.agent-question-options')];
  return form.length ? form : [...card.querySelectorAll('.agent-question-other-wrap')];
}

function read(card) {
  return groups(card).map(g => ({
    p: [...g.querySelectorAll('input:checked')].map(i => i.value),
    o: g.querySelector('.agent-question-other')?.value || '',
  }));
}

function fill(card, answers) {
  groups(card).forEach((g, i) => {
    const a = answers[i];
    if (!a) return;
    const picked = Array.isArray(a.p) ? a.p : [];
    g.querySelectorAll('input[type=radio], input[type=checkbox]').forEach(input => { input.checked = picked.includes(input.value); });
    const other = g.querySelector('.agent-question-other');
    if (!other) return;
    other.value = String(a.o || '');
    if (g.classList.contains('agent-question-other-wrap')) g.classList.toggle('visible', !!other.value);
    else other.classList.toggle('visible', picked.includes('__other__'));
  });
}

// Called once for every card drawn: put back what is kept, then follow changes.
// `isPublic`: an overview card. The server lists no Incognito chat there.
function attach(card, sessionId, qid, isPublic) {
  if (!qid) return;
  const kept = drafts.get(qid);
  if (kept) fill(card, kept.a);
  // A field that still has the focus fires `change` when its card is taken off the
  // page. Nothing changed then, and it must not bring back what was just dropped.
  let last = JSON.stringify(read(card));
  const save = () => {
    if (card.classList.contains('answered')) return;
    const a = read(card), now = JSON.stringify(a);
    if (now === last) return;
    last = now;
    if (a.some(x => x.p.length || x.o.trim())) store(qid, { s: sessionId, at: Date.now(), a }, isPublic);
    else drop(qid);
  };
  card.addEventListener('input', save);
  card.addEventListener('change', save);
}

try {
  for (const key of Object.keys(localStorage)) {
    if (!key.startsWith(PREFIX)) continue;
    const d = parse(localStorage.getItem(key));
    if (d) drafts.set(key.slice(PREFIX.length), d); else localStorage.removeItem(key);
  }
} catch { /* storage is optional */ }

// Another window of this browser: what it answers or changes counts here too.
// A card already on screen is left alone.
window.addEventListener('storage', ev => {
  if (!ev.key || !ev.key.startsWith(PREFIX)) return;
  const qid = ev.key.slice(PREFIX.length), d = ev.newValue ? parse(ev.newValue) : null;
  if (d) drafts.set(qid, d); else drafts.delete(qid);
});

// `take` empties and returns the entry; `putBack` is for an answer that was refused.
window.mcAnswerDrafts = { attach, take: drop, putBack: (qid, d) => { if (qid && d) store(qid, d, d.k); }, dropChat };
