// How the text in a chat composer got there: typed, or pasted.
//
// A message sent from a composer carries `typed: {pasted: [text, ...]}` so the
// server can keep a "don't ..." the person TYPED when a long chat rolls over,
// and never one that came in with a pasted email (mc/user_prohibitions.py).
//
// It fails closed. Every edit is checked against the value the last edit left;
// text that appeared any other way (a restored draft, a quick reply, a form
// answer, undo) makes the message "unknown" and nothing is vouched for.
const COMPOSER = /^(?:agent-followup-|agent-task-|continue-msg-|timeline-draft-)/;
const TYPED = new Set(['insertText', 'insertLineBreak', 'insertParagraph',
  'insertCompositionText', 'insertFromComposition', 'insertReplacementText']);
const PASTED = new Set(['insertFromPaste', 'insertFromDrop', 'insertFromYank',
  'insertFromPasteAsQuotation']);
// A phone keyboard's own clipboard button arrives as insertText. One edit that
// adds this much, or a line break inside other text, is treated as a paste.
const BURST = 40;
const MAX_PASTED = 200000;
const states = new Map();   // composer id -> {value, pasted, unknown, armed}

function composerOf(e) {
  const el = e.target;
  return el && el.tagName === 'TEXTAREA' && COMPOSER.test(el.id || '') ? el : null;
}

function onBeforeInput(e) {
  const el = composerOf(e);
  if (!el) return;
  let s = states.get(el.id);
  if (!s || s.value !== el.value) {
    s = { value: el.value, pasted: [], unknown: el.value.trim() !== '' };
    states.set(el.id, s);
  }
  s.armed = true;
}

// The text one edit put in: what is left after the shared start and end.
function inserted(before, after) {
  let a = 0;
  while (a < before.length && a < after.length && before[a] === after[a]) a++;
  let b = 0;
  while (b < before.length - a && b < after.length - a
    && before[before.length - 1 - b] === after[after.length - 1 - b]) b++;
  return after.slice(a, after.length - b);
}

function onInput(e) {
  const el = composerOf(e);
  if (!el) return;
  let s = states.get(el.id);
  if (!s || !s.armed) {
    s = { value: '', pasted: [], unknown: true };
    states.set(el.id, s);
  }
  const type = e.inputType || '';
  const before = s.value;
  if (PASTED.has(type)) {
    const text = typeof e.data === 'string' && e.data ? e.data : inserted(before, el.value);
    if (text) s.pasted.push(text);
  } else if (TYPED.has(type)) {
    const text = e.data || '';
    if (el.value.length - before.length > BURST || /\S[\s\S]*\n|\n[\s\S]*\S/.test(text)) {
      s.pasted.push(text || inserted(before, el.value));
    }
  } else if (!type.startsWith('delete')) {
    s.unknown = true;
  }
  s.value = el.value;
  s.armed = false;
}

// Call with the composer before clearing it. Undefined = unknown, and
// JSON.stringify then leaves the field out.
function takeTyped(el) {
  const s = el && states.get(el.id);
  if (!s) return undefined;
  states.delete(el.id);
  if (s.unknown || s.value !== el.value) return undefined;
  if (s.pasted.reduce((n, p) => n + p.length, 0) > MAX_PASTED) return undefined;
  return { pasted: s.pasted };
}

document.addEventListener('beforeinput', onBeforeInput, true);
document.addEventListener('input', onInput, true);
window.mcTyped = { take: takeTyped };
