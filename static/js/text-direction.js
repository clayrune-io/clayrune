// ── Text direction for Hebrew/Arabic lines in chat and documents (MC-1000) ───

// RTL helpers (MC-1000). Hebrew + Arabic (+ presentation forms) ranges —
// deliberately NOT a full Unicode bidi-class table, just enough to answer
// "is this the first strong-directional character" for the two scripts this
// product actually needs to support.
const _RTL_CHAR_RE = /[֑-߿יִ-﷽ﹰ-ﻼ]/;
const _LATIN_CHAR_RE = /[A-Za-z]/;

// Round 1 (per-block dir="auto") handles direction for TEXT — the browser's
// own bidi algorithm reads the first strong character. But a card's layout
// (radio position, chip flex order, the actions row) has no text of its own
// to auto-detect from, so it needs the direction computed once, in JS, from
// the question text, and applied as a real `dir` attribute on the container.
function _firstStrongDir(text) {
  const s = String(text == null ? '' : text);
  for (const ch of s) {
    if (_RTL_CHAR_RE.test(ch)) return 'rtl';
    if (_LATIN_CHAR_RE.test(ch)) return 'ltr';
  }
  return 'ltr';
}

// Same first-strong-char scan as _firstStrongDir, but over already-built HTML
// and SKIPPING text inside any element carrying its own `dir` attribute —
// i.e. the same content a browser's own dir="auto" would skip. Used to GATE
// whether a line needs _isolateRtlRuns: gating on the raw line's first
// strong char (a plain _firstStrongDir(raw) call) is wrong whenever the line
// starts with something Latin that's ALSO going to be isolated in its own
// dir="ltr" span (a leading URL, "Q: "/"> Name: " prefix, etc) — that Latin
// prefix isn't actually the block's base direction once isolated, so gating
// on it wrongly treats a genuinely Hebrew-first line as English-quoting-
// Hebrew and bdi-wraps the Hebrew. A <bdi> is itself excluded from the
// outer dir="auto" scan (same rule as an explicit dir=), so with BOTH the
// prefix span and the bdi excluded, nothing strong is left and the whole
// line flips to ltr. Found live: "https://example.com/docs <Hebrew>" and
// "> Ron: <Hebrew>" both mis-detected as ltr this way. MC-1000 round 2.
// Tag-stack step shared by the two walkers below: tracks how many OPEN
// elements carry their own `dir` (so text inside them is isolated). A stack,
// not a counter -- a nested non-dir element's close tag (e.g. the
// hl-file-ic span inside a dir="ltr" file link) must not end the protection
// early. Void tags never push. Returns the new protected count.
const _VOID_TAG_RE = /^<(img|br|hr|input|wbr|meta|link|source)\b/i;
function _dirTagStep(stack, tok) {
  if (tok.startsWith('</')) { stack.pop(); }
  else if (!_VOID_TAG_RE.test(tok) && !tok.endsWith('/>') && !tok.startsWith('<!')) { stack.push(/\sdir=/.test(tok)); }
  return stack.filter(Boolean).length;
}

function _baseDirIgnoringIsolated(html) {
  const s = String(html == null ? '' : html);
  const tokens = s.match(/<[^>]+>|&[#a-zA-Z0-9]+;|[\s\S]/g) || [];
  const dirStack = [];
  let protectedDepth = 0;
  for (const tok of tokens) {
    if (tok[0] === '<') {
      protectedDepth = _dirTagStep(dirStack, tok);
      continue;
    }
    if (protectedDepth > 0) continue;
    if (tok.length === 1) {
      if (_RTL_CHAR_RE.test(tok)) return 'rtl';
      if (_LATIN_CHAR_RE.test(tok)) return 'ltr';
    }
  }
  return 'ltr';
}

// Mirrors round 1's LTR-isolation of code/path/URL spans inside an RTL line,
// but for the opposite case: an ENGLISH-base line (dir="auto" → ltr) that
// quotes a Hebrew/Arabic phrase. Without isolating the RTL run, neutrals at
// its boundary (quotes, commas, colons) resolve against the outer LTR
// paragraph instead of the phrase itself, e.g. `"Answered:" renders as
// "כן, נראה טובAnswered:"`. MC-1000 round 2.
//
// Operates on an HTML string via a tag/entity-aware token walk — never
// touches markup or entity codes, only bare-character text tokens — so it's
// safe to run after code/path/bold spans have already been injected. Any
// element that already carries its own `dir` attribute (hl-code, hl-path,
// hl-url, hl-file-link — all dir="ltr") is left alone: same "auto skips a
// descendant with its own dir" rule those spans exist to exploit.
function _isolateRtlRuns(html) {
  if (!html) return html;
  const tokens = html.match(/<[^>]+>|&[#a-zA-Z0-9]+;|[\s\S]/g) || [];
  const isRtlTok = (t) => t.length === 1 && _RTL_CHAR_RE.test(t);
  const isLatinTok = (t) => t.length === 1 && _LATIN_CHAR_RE.test(t);
  const isQuoteTok = (t) => t === '"' || t === '&quot;';

  let out = [];
  const dirStack = [];
  let protectedDepth = 0;
  let i = 0;
  while (i < tokens.length) {
    const tok = tokens[i];
    if (tok[0] === '<') {
      protectedDepth = _dirTagStep(dirStack, tok);
      out.push(tok);
      i++;
      continue;
    }
    if (protectedDepth === 0 && isRtlTok(tok)) {
      // Extend to the LAST rtl char reachable without crossing a Latin
      // letter or a tag boundary — spaces/punctuation/digits/entities
      // between two rtl letters are included in the run.
      let j = i + 1, lastRtl = i;
      while (j < tokens.length) {
        const t2 = tokens[j];
        if (t2[0] === '<' || isLatinTok(t2)) break;
        if (isRtlTok(t2)) lastRtl = j;
        j++;
      }
      const prevOut = out[out.length - 1];
      const nextTok = tokens[lastRtl + 1];
      let wrapQuote = false;
      if (prevOut && isQuoteTok(prevOut) && nextTok && isQuoteTok(nextTok)) {
        out.pop();
        wrapQuote = true;
      }
      const run = tokens.slice(i, lastRtl + 1).join('');
      out.push('<bdi>' + (wrapQuote ? prevOut : '') + run + (wrapQuote ? nextTok : '') + '</bdi>');
      i = wrapQuote ? lastRtl + 2 : lastRtl + 1;
      continue;
    }
    out.push(tok);
    i++;
  }
  return out.join('');
}

// dir="auto" reads only the FIRST strong character, so a Hebrew sentence that
// opens with an English term ("SPF: ...", "Reply-To (...): ...") came out
// left-to-right, with its number and punctuation on the wrong side. Compare
// words instead: when the line holds more RTL words than Latin ones, it is an
// RTL line. Isolated content (code, paths, URLs) is not counted.
const _RTL_WORD_RE = /[֑-߿יִ-﷽ﹰ-ﻼ]+/g;
export function mostlyRtl(html) {
  const tokens = String(html == null ? '' : html).match(/<[^>]+>|&[#a-zA-Z0-9]+;|[\s\S]/g) || [];
  const dirStack = [];
  let protectedDepth = 0, text = '';
  for (const tok of tokens) {
    if (tok[0] === '<' && tok.length > 1) { protectedDepth = _dirTagStep(dirStack, tok); continue; }
    if (protectedDepth === 0) text += tok.length === 1 ? tok : ' ';
  }
  const rtl = (text.match(_RTL_WORD_RE) || []).length;
  const latin = (text.match(/[A-Za-z][A-Za-z'’-]*/g) || []).length;
  return rtl > latin;
}

// An invisible right-to-left mark is the line's first strong character, so the
// parent's own dir="auto" resolves to rtl at every call site. It is not
// selectable, so it stays out of copied text.
const _RTL_MARK = '<span class="rtl-mark" aria-hidden="true">&rlm;</span>';

// `probe` is the same line with any placeholder tokens restored (default: html).
export function fixLineDir(html, probe = html) {
  if (_baseDirIgnoringIsolated(probe) === 'rtl') return html;
  if (mostlyRtl(probe)) return _RTL_MARK + html;
  // An English line quoting Hebrew. Never do this to an RTL line: a <bdi> is
  // hidden from the parent's dir="auto" scan and would flip the line to ltr.
  return _isolateRtlRuns(html);
}

// ── interop: window re-exposure for cross-module callers ──
window._firstStrongDir = _firstStrongDir;
window.fixLineDir = fixLineDir;
