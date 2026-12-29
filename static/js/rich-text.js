// ── Rich text formatting for agent output ────────────────────────────────────

import { chatSelectionActive } from './chat-selection.js';
import { codeBlockHTML, fencedCode } from './code-block.js';
import { fixLineDir, mostlyRtl } from './text-direction.js';

function formatAgentText(raw) {
  // Rollover / starting-fresh notice → compact inline marker (MC-1101).
  const _roHTML = window.rolloverMarkerHTML && window.rolloverMarkerHTML(raw);
  if (_roHTML) return _roHTML;
  // A whole fenced block (splitAgentLines keeps it as one item).
  const _code = fencedCode(raw);
  if (_code !== null) return codeBlockHTML(_code);
  // Already escaped by esc() before calling — we operate on safe HTML
  let t = esc(raw);

  // A lone fence line, or ``` ... ``` on one line
  if (t.match(/^```/)) {
    return `<span class="hl-codeblock">${t.replace(/^```\w*/, '').replace(/```$/, '')}</span>`;
  }

  // Markdown headers: ## Heading, ### Heading
  if (t.match(/^#{1,4}\s/)) {
    return fixLineDir(`<span class="hl-h">${t}</span>`);
  }

  // File deep-links: the agent emits [file:<abs path>] or [file:<path>|Label]
  // and we render a clickable link to /api/serve-file (works locally AND over
  // the tunnel — plain HTTP, same as images). Tokenized FIRST, like images, so
  // the path / code regexes below don't shred the anchor. The text is already
  // esc()'d, so `[` `]` `:` `|` survive verbatim; the path fragment is HTML-
  // escaped — unescape it for the URL, keep the label's escaped form for display.
  const _fileTokens = [];
  t = t.replace(/\[file:([^\]|]+?)(?:\|([^\]]+))?\]/gi, (m, pathEsc, labelEsc) => {
    const unesc = (s) => (s || '').replace(/&amp;/g, '&').replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'");
    const path = unesc(pathEsc).trim();
    if (!path) return m;                                  // malformed → leave literal
    const kind = window.fileLinkKind ? window.fileLinkKind(path) : 'download';
    const href = API_BASE + '/api/serve-file?' + (kind === 'download' ? '' : 'inline=1&') + 'path=' + encodeURIComponent(path);
    // Ron, 2026-10-16: keep the chip, remove the trailing visible path, and
    // put the full absolute path in its title. Supersedes the 2026-10-12
    // always-visible rule for [file:] links only. The viewer header keeps
    // a selectable path for touch devices; unlabeled chips still use the path.
    const pathHtml = pathEsc.trim();                      // already escaped
    const labelHtml = labelEsc ? labelEsc.trim() : pathHtml;  // labelEsc already escaped
    const tok = '@@CLFile' + _fileTokens.length + '@@';
    _fileTokens.push(
      `<a class="hl-file-link" dir="ltr" href="${href}" target="_blank" rel="noopener" ` +
      `title="${pathHtml}" ${kind === 'text' ? `data-file-preview="${pathHtml}"` : ''}><span class="hl-file-ic">&#128196;</span>${labelHtml}</a>`);
    return tok;
  });

  // Inline image embeds: an absolute path to an image file becomes a
  // thumbnail (click to enlarge). Tokenized out FIRST so the path / code
  // / bold regexes below don't shred the produced <img> markup; swapped
  // back in just before return. Only absolute paths (Win `X:\` / `X:/`
  // or POSIX `/`) — relative paths can't be resolved server-side without
  // the agent's cwd.
  const _imgTokens = [];
  // Two guards prevent URL-shaped strings from being matched as filesystem
  // paths:
  //   1. Negative lookbehind `(?<![\w:/%])` — leading drive-letter / slash
  //      must NOT be preceded by a word char, `:`, `/`, or `%`. Stops the
  //      regex from biting mid-URL (e.g. matching `p:/` inside `http://`).
  //   2. Negative lookahead `(?!:\/\/)` after the drive-letter colon — forbids
  //      `://` (URL scheme). Windows paths are `C:\` or `C:/single-slash`;
  //      a URL like `p://...png` would otherwise match as a phantom drive.
  // Trailing `(?![A-Za-z0-9])` keeps the extension bounded.
  t = t.replace(
    /(?<![\w:/%])((?:[A-Za-z]:(?!\/\/)[\\/]|\/)[^\s"'`<>|]+?\.(?:png|jpe?g|gif|webp|bmp|svg|ico|tiff?|avif))(?![A-Za-z0-9])/gi,
    (m, p) => {
      const rawPath = p.replace(/&amp;/g, '&').replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'");
      const src = API_BASE + '/api/serve-image?path=' + encodeURIComponent(rawPath);
      const tok = '@@CLImg' + _imgTokens.length + '@@';
      // NOTE: `loading="lazy"` MUST NOT be set here. The img starts at
      // `display:none` (CSS .agent-img) and only becomes `display:block`
      // when onload adds `.agent-img-ok`. With lazy loading, the browser
      // waits for the element to enter the viewport before starting the
      // request — but a display:none element has no bounding box and
      // never "intersects", so the load never starts, onload never fires,
      // and the img stays hidden forever. Eager loading (the default)
      // breaks the deadlock: load starts immediately, onload fires,
      // class flips, image appears.
      _imgTokens.push(
        `<span class="agent-img-wrap">` +
        `<a class="agent-img-path" href="${src}" target="_blank" rel="noopener">${p}</a>` +
        `<img class="agent-img" src="${src}" alt="" ` +
        `onload="this.classList.add('agent-img-ok')" ` +
        `onerror="this.closest('.agent-img-wrap').classList.add('agent-img-failed');this.remove()" ` +
        `onclick="_openImageViewer(this.src, {source: this})"></span>`);
      return tok;
    });

  // URLs → real clickable <a> links. Tokenized out BEFORE the path / code /
  // bold regexes below so they can't shred the markup. The absolute-path
  // regex in particular ("/seg/seg" ×2+) matches the "//host/path" tail of
  // an https:// URL and steals its second slash, leaving "https:/…" which the
  // URL pass can no longer recognise — which is why links *with a path*
  // silently stopped being linkified. Swapped back in just before return;
  // trailing sentence punctuation is kept outside the anchor.
  // dir="ltr" on the anchor (not just the CSS unicode-bidi rule) for the same
  // reason as hl-code above: "https" is a strong-LTR first character, so a
  // Hebrew line starting with a URL would otherwise mis-detect the WHOLE line
  // as LTR. Verified: CSS `direction:ltr` alone does NOT stop the dir="auto"
  // algorithm from reading it, only the HTML attribute does. MC-1000.
  const _urlTokens = [];
  t = t.replace(/(https?:\/\/[^\s<]+)/g, (m) => {
    let url = m, trail = '';
    const tm = url.match(/[.,;:!?)\]]+$/);
    if (tm) { trail = tm[0]; url = url.slice(0, -trail.length); }
    const tok = '@@CLUrl' + _urlTokens.length + '@@';
    // The fragment is a dashboard command: use this dashboard's origin, also on a phone/tunnel.
    if (/^https?:\/\/[^/]+\/#unlock-vault$/i.test(url)) {
      _urlTokens.push('<a class="vault-unlock-link" href="#unlock-vault" data-open-vault-unlock>Unlock vault</a>');
    } else {
      _urlTokens.push('<a class="hl-url" dir="ltr" href="' + url + '" target="_blank" rel="noopener">' + url + '</a>');
    }
    return tok + trail;
  });

  // Numbered list items: 1. item, 2. item
  t = t.replace(/^(\d+\.)\s/, '<span class="hl-num">$1</span> ');

  // Bullet points: - item, * item
  t = t.replace(/^([-*])\s/, '<span class="hl-bullet">$1</span> ');

  // Inline code: `something`
  // dir="ltr" (not just the CSS direction:ltr rule) matters here beyond
  // rendering: the HTML auto-direction algorithm that dir="auto" on the
  // parent .agent-line uses to detect Hebrew/Arabic vs English skips any
  // descendant that carries its own dir attribute. Without it, an English
  // identifier in the FIRST code span of an otherwise-Hebrew line would be
  // read as the line's first strong character and mis-detect the whole
  // block as LTR. Same reasoning for hl-path below. MC-1000.
  t = t.replace(/`([^`]+)`/g, '<span class="hl-code" dir="ltr">$1</span>');

  // Bold: **text**
  t = t.replace(/\*\*([^*]+)\*\*/g, '<span class="hl-bold">$1</span>');

  // File paths: word.ext patterns (common code file extensions)
  t = t.replace(/(?<![&\w])([A-Za-z_][\w.-]*\.(py|js|ts|tsx|jsx|html|css|json|md|yml|yaml|toml|rs|go|java|c|cpp|h|sh|sql|vue|svelte|rb|php))(?![&\w])/g,
    '<span class="hl-path" dir="ltr">$1</span>');

  // Absolute paths: /path/to/file or C:\path\to\file
  // The dash MUST stay escaped. Unescaped, `[\w.-\\]` reads `.-\` as a
  // character RANGE (0x2E-0x5C) covering `<`, `=`, `>`, `/` and `:` — so this
  // replace ran straight into the `<span>` the file-extension rule above had
  // just injected, producing `...memory\<span</span> class="hl-path">SKILL.md`
  // and printing raw markup at the user. Seen live on a Windows path ending
  // in SKILL.md.
  t = t.replace(/((?:\/[\w.-]+){2,}|(?:[A-Z]:\\[\w.\-\\]+))/g, '<span class="hl-path" dir="ltr">$1</span>');

  // Swap image + file + URL tokens back in (kept opaque through the regexes above).
  if (_imgTokens.length) {
    t = t.replace(/@@CLImg(\d+)@@/g, (_, i) => _imgTokens[+i] || '');
  }
  if (_fileTokens.length) {
    t = t.replace(/@@CLFile(\d+)@@/g, (_, i) => _fileTokens[+i] || '');
  }
  if (_urlTokens.length) {
    t = t.replace(/@@CLUrl(\d+)@@/g, (_, i) => _urlTokens[+i] || '');
  }

  // Line direction (text-direction.js). Must run after ALL token restoration
  // above, so it sees the real dir="ltr" URL/path/file spans, not opaque
  // @@CLUrl0@@ placeholders whose own Latin letters would fool it. MC-1000.
  return fixLineDir(t);
}

function isTableLine(text) {
  if (fencedCode(text) !== null) return false;   // box drawing inside a code block
  // Pipe-delimited table row: | col1 | col2 | or starts/ends with pipe
  if (/^\s*\|.*\|/.test(text)) return true;
  // Separator lines: +---+---+, +===+===+, |---|---|
  if (/^\s*[+|][-=]+[+|]/.test(text)) return true;
  // Unicode box drawing: ┌─┬─┐, ├─┼─┤, └─┴─┘, │ etc
  if (/[┌┐└┘├┤┬┴┼─│═║╔╗╚╝╠╣╦╩╬]/.test(text)) return true;
  return false;
}

function formatTableLine(escaped) {
  // Colorize pipes and border characters (for box-drawing / non-pipe tables)
  return escaped
    .replace(/([│|])/g, '<span class="table-pipe">$1</span>')
    .replace(/([┌┐└┘├┤┬┴┼─═║╔╗╚╝╠╣╦╩╬+])/g, '<span class="table-border">$1</span>');
}

function isPipeTable(lines) {
  // True if at least one line has pipe-delimited columns (not just box-drawing)
  return lines.some(l => /^\s*\|[^┌┐└┘├┤┬┴┼─│═║╔╗╚╝╠╣╦╩╬]*\|/.test(l));
}

function isSeparatorLine(text) {
  return /^\s*\|?[-=|:+\s]+\|?\s*$/.test(text) && /[-=]{2,}/.test(text);
}

function buildPipeTable(rawLines) {
  // Parse pipe-delimited lines into HTML <table>
  const dataRows = [];
  let headerIdx = -1;
  for (let i = 0; i < rawLines.length; i++) {
    const line = rawLines[i].trim();
    if (!line) continue;
    if (isSeparatorLine(line)) {
      // The row before the first separator is the header
      if (headerIdx < 0 && dataRows.length > 0) headerIdx = dataRows.length - 1;
      continue;
    }
    // Split by pipe, trim each cell
    const cells = line.replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
    dataRows.push(cells);
  }
  if (dataRows.length === 0) return '';
  // If we found a header separator, first row is header
  const hasHeader = headerIdx === 0;
  // A mostly Hebrew/Arabic table reads right to left, first column on the right.
  let html = mostlyRtl(esc(dataRows.flat().join(' '))) ? '<table dir="rtl">' : '<table>';
  dataRows.forEach((cells, i) => {
    const tag = (hasHeader && i === 0) ? 'th' : 'td';
    html += '<tr>' + cells.map(c => `<${tag} dir="auto">${fixLineDir(esc(c))}</${tag}>`).join('') + '</tr>';
  });
  html += '</table>';
  return html;
}

// Mirrors the server's _SLASH_COMMAND_RE (agent_routes.py) so a message the
// backend treats as a slash command is exactly the one we badge as such.
const SLASH_COMMAND_RE = /^\/[A-Za-z][\w-]*(:[\w-]+)?(\s|$)/;

// A user line arrives as "> <Label>: <message>". Strip the "> Label: " prefix
// and test what the user actually typed. The label is user-configurable
// (config.user_name), so match the first ": " rather than a fixed name — and
// fall back to the raw body when there's no label at all.
function isSlashCommandLine(text) {
  const t = (text || '').trim();
  if (!t.startsWith('> ')) return false;
  const body = t.slice(2);
  const sep = body.indexOf(': ');
  const msg = sep === -1 ? body : body.slice(sep + 2);
  return SLASH_COMMAND_RE.test(msg.trimStart());
}

// A Stop-hook block/resend boundary. The server emits '[stop-hook-redo:length]'
// (the reply-length guard asked for a shorter RE-SEND) or '[stop-hook-redo:other]'
// (permission-ask / turn guard: continue the work), see
// agent_runtime.stop_hook_marker. Markers stored before the tag existed are the
// bare '[stop-hook-redo]' ('untagged'). Buffers rebuilt from a transcript
// BEFORE the marker existed instead hold the hook's feedback as a fake user
// prompt, "> Ron: Stop hook feedback:\n...", and those stay in a live session's
// memory until it is rebuilt again, so they are recognised here too.
const _STOP_HOOK_MARKER_RE = /^\[stop-hook-redo(?::([\w-]+))?\]$/;
const _STOP_HOOK_LENGTH_REASON = 'BREVITY RULE VIOLATED';

// null when `text` is not a boundary; else 'length' | 'other' | 'untagged'.
function stopHookRedoKind(text) {
  const t = (text || '').trim();
  const m = _STOP_HOOK_MARKER_RE.exec(t);
  if (m) return m[1] === 'length' ? 'length' : (m[1] ? 'other' : 'untagged');
  if (!t.startsWith('> ')) return null;
  const body = t.slice(2);
  const sep = body.indexOf(': ');
  if (sep === -1) return null;
  const rest = body.slice(sep + 2);
  if (!rest.startsWith('Stop hook feedback:')) return null;
  return rest.slice('Stop hook feedback:'.length).trim().startsWith(_STOP_HOOK_LENGTH_REASON)
    ? 'length' : 'other';
}

function isStopHookRedoLine(text) {
  return stopHookRedoKind(text) !== null;
}

// The earlier draft may be hidden ONLY when the follow-up actually replaces
// it (2026-10-01: a one-line meta reply, "nothing to resend", used to swallow
// the full answer into "Show earlier draft"). One rule for the live and the
// history renderer:
//   - the follow-up needs >= 20 words, and
//   - >= 40% ('length'/'untagged') or >= 60% ('other') of the SMALLER distinct
//     content-word set (words of 4+ letters, minus stopwords) must appear in
//     the other. Smaller, not the draft's: a compressed re-send is shorter than
//     the draft by design, so measuring against the draft's size would reject
//     the very re-send the length hook asks for, while an unrelated one-liner
//     shares almost nothing. 'other' (permission-ask / turn guard) is stricter
//     because its follow-up is usually continued work with new results; only a
//     follow-up that mostly restates the draft (MC-1061, 2026-10-06: the answer
//     showed twice) folds it. The follow-up is the text after the LAST tool
//     line, so a fold may span tool calls (only the draft folds, never them).
const STOP_HOOK_MIN_FOLLOW_WORDS = 20;
const STOP_HOOK_MIN_OVERLAP = 0.4;
const STOP_HOOK_MIN_OVERLAP_OTHER = 0.6;
const _STOP_HOOK_STOPWORDS = new Set((
  'about above after again also been before being between both could does done down during each ' +
  'from have having here into just like made make many more most much must only other over same ' +
  'should since some such than that their them then there these they this those through under ' +
  'until very want well were what when where which while will with within without would your yours'
).split(' '));

function _stopHookContentWords(text) {
  const out = new Set();
  const m = String(text || '').toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
  for (const w of m) if (w.length >= 4 && !_STOP_HOOK_STOPWORDS.has(w)) out.add(w);
  return out;
}

function stopHookDraftReplaced(kind, draftText, followText) {
  if ((String(followText || '').match(/\S+/g) || []).length < STOP_HOOK_MIN_FOLLOW_WORDS) return false;
  const d = _stopHookContentWords(draftText);
  const f = _stopHookContentWords(followText);
  if (!d.size || !f.size) return false;
  let shared = 0;
  for (const w of f) if (d.has(w)) shared++;
  const need = kind === 'other' ? STOP_HOOK_MIN_OVERLAP_OTHER : STOP_HOOK_MIN_OVERLAP;
  return shared / Math.min(d.size, f.size) >= need;
}

function agentLineCls(text) {
  const t = text.trim();
  if (t.startsWith('> [queued]')) return 'agent-line agent-line-queued';
  // Slash commands get an extra marker class so they read as a command, not
  // as prose the agent should answer. Keeps agent-line-prompt so every
  // existing prompt-bubble rule/selector still applies.
  if (t.startsWith('> ')) {
    // Turns a human did not type (dispatch callbacks, timers, notifications,
    // handoffs) stay prompt boundaries but render as a one-line expandable
    // row — static/js/triggered-collapse.js.
    if (window.isTriggeredLine && window.isTriggeredLine(t)) {
      return 'agent-line agent-line-prompt agent-line-triggered';
    }
    return isSlashCommandLine(t)
      ? 'agent-line agent-line-prompt agent-line-cmd'
      : 'agent-line agent-line-prompt';
  }
  // Substitution advisory (mc/artifact_coverage.py) — reads as a warning,
  // not as the green status lines, because it is a claim about the answer
  // the user is about to trust.
  if (t.startsWith('[coverage]')) return 'agent-line agent-line-coverage';
  // Stop-hook block/resend boundary (server-side: agent_runtime.is_stop_hook_
  // feedback). conversation.js's two render paths intercept this marker
  // BEFORE agentLineCls to collapse the preceding draft into a toggle; this
  // fallback is for renderers that don't (agent-console.js, project-forms.js)
  // so the raw marker never shows up as a visible line there either.
  if (isStopHookRedoLine(t)) return 'agent-line agent-line-hidden';
  // MC-1059: the agent-read request card's marker; renderers without the card never show it raw.
  if (t.startsWith('[agent-read-request:')) return 'agent-line agent-line-hidden';
  if (t.startsWith('[tool:')) return 'agent-line agent-line-tool';
  // Rollover / starting-fresh notices keep -status (so every existing
  // :not(.agent-line-status) rule still excludes them) and add the marker
  // class — static/js/context-rollover-marker.js, MC-1101.
  if (window.isRolloverLine && window.isRolloverLine(t)) return 'agent-line agent-line-status agent-line-rollover';
  // Clayrune's own Codex notices, such as a switch between the subscription and
  // the OpenAI API key (mc/codex_key_billing.py _say).
  if (t.startsWith('[codex] ')) return 'agent-line agent-line-status';
  if (t.startsWith('[Skill warning:')) return 'agent-line agent-line-status agent-line-skill-warning';
  if (t.startsWith('[') && t.endsWith(']')) return 'agent-line agent-line-status';
  if (t.startsWith('[exited') || t.startsWith('[stream error')) return 'agent-line agent-line-error';
  return 'agent-line';
}

function collapseIntoPlanButton(sessionId, container) {
  // Walk backwards from end, collecting non-tool text lines until we hit a [tool:] line
  const children = Array.from(container.children);
  const planLines = [];
  const planElements = [];

  for (let i = children.length - 1; i >= 0; i--) {
    const child = children[i];
    const txt = (child.textContent || '').trim();
    // Stop at tool lines, prompt lines, or existing plan buttons
    if (child.classList.contains('agent-line-tool') ||
        child.classList.contains('agent-line-prompt') ||
        child.classList.contains('plan-show-btn')) break;
    // Skip the ExitPlanMode tool line itself (already handled above)
    if (txt === '[tool: ExitPlanMode]') continue;
    planLines.unshift(child.textContent || child.innerText || '');
    planElements.unshift(child);
  }

  if (planLines.length < 2) return; // Too few lines, not a real plan

  // Store plan content
  planViewerContent[sessionId] = planLines;

  // Wrap plan elements in a hidden container
  const wrapper = document.createElement('div');
  wrapper.className = 'plan-hidden-block';
  wrapper.dataset.sessionId = sessionId;
  const insertBefore = planElements[0];
  container.insertBefore(wrapper, insertBefore);
  for (const el of planElements) wrapper.appendChild(el);

  // Insert "Show Plan" button before the hidden block
  const btn = document.createElement('button');
  btn.className = 'plan-show-btn';
  btn.innerHTML = '&#128196; Show Plan';
  btn.onclick = () => openPlanViewer(sessionId);
  container.insertBefore(btn, wrapper);
}

// A Stop hook (reply-length/permission-ask/turn-guard) blocked the draft that
// just streamed; the server marks the boundary with a '[stop-hook-redo:<kind>]'
// line (see agent_runtime.stop_hook_marker). The draft is whatever narration/
// output landed since the last tool/prompt line. It is hidden in a native
// <details> toggle ("Show earlier draft") ONLY once the follow-up has arrived
// and stopHookDraftReplaced() says it replaces the draft — until then (and for
// good when it does not) the draft stays visible and the follow-up appends
// below it. Mirrors collapseIntoPlanButton's walk-back shape.
const _draftPending = new Map();  // sessionId -> {kind, container, els, draft, follow}

function _trailingDraftElements(container) {
  const children = Array.from(container.children);
  const draftElements = [];
  for (let i = children.length - 1; i >= 0; i--) {
    const child = children[i];
    if (child.classList.contains('agent-line-tool') ||
        child.classList.contains('agent-line-prompt') ||
        child.classList.contains('plan-show-btn') ||
        child.classList.contains('draft-block')) break;
    draftElements.unshift(child);
  }
  return draftElements;
}

// Marker arrived: remember the draft, decide when the follow-up text shows up.
function armDraftCollapse(sessionId, container, kind) {
  _draftPending.delete(sessionId);
  const els = _trailingDraftElements(container);
  if (els.length === 0) return; // nothing to collapse — never hide a bare marker
  _draftPending.set(sessionId, {
    kind, container, els,
    draft: els.map((e) => e.textContent || '').join('\n'), follow: '',
  });
}

// Every line appended after the marker: feed it to the pending decision.
function noteDraftFollowup(sessionId, line) {
  const p = _draftPending.get(sessionId);
  if (!p) return;
  const cls = agentLineCls(line);
  if (cls.includes('agent-line-prompt')) {
    _draftPending.delete(sessionId); // a new turn: the draft stays
    return;
  }
  if (cls.includes('agent-line-tool')) {
    p.follow = ''; // work between draft and re-send: only the text after it is the final answer
    return;
  }
  if (cls !== 'agent-line' || !line.trim()) return;
  p.follow += '\n' + line;
  if (!stopHookDraftReplaced(p.kind, p.draft, p.follow)) return;
  _draftPending.delete(sessionId);
  collapseIntoDraftBlock(p.container, p.els);
}

// Codex's `exec --json` agent messages carry no commentary/final_answer phase
// (only the rollout file does), so the only signal that a narration block is a
// preamble rather than the answer is what follows it: a tool line. Applies to
// codex sessions only for now; Claude and the rest render unchanged.
function isInterimDimProvider(provider) {
  return provider === 'codex';
}

// A tool line just landed after `toolEl`: the narration/table blocks directly
// above it (back to the previous tool/prompt/divider) are interim. Marked with
// a class rather than wrapped, so the flex bubble layout is untouched. Same
// walk-back shape as _trailingDraftElements. History twin: the
// .agent-interim-wrap in conversation.js agentPanelHTML.
function markInterimNarration(container, toolEl) {
  for (let el = toolEl.previousElementSibling; el; el = el.previousElementSibling) {
    const c = el.classList;
    if (c.contains('agent-line-tool') || c.contains('agent-line-prompt') ||
        c.contains('chat-date-divider') || c.contains('plan-show-btn') ||
        c.contains('draft-block') || c.contains('agent-interim')) break;
    if (c.contains('hl-table') || c.contains('hl-table-pre') || el.className === 'agent-line') {
      c.add('agent-interim');
    }
  }
}

function collapseIntoDraftBlock(container, draftElements) {
  if (!draftElements.length || draftElements[0].parentNode !== container) return;
  const details = document.createElement('details');
  details.className = 'draft-block';
  const summary = document.createElement('summary');
  summary.textContent = 'Show earlier draft';
  details.appendChild(summary);
  container.insertBefore(details, draftElements[0]);
  for (const el of draftElements) details.appendChild(el);
}


function expandAgentOutput(sessionId) {
  expandedOutputSessions.add(sessionId);
  refreshModal();
}

// "Pinned to bottom" detection: only auto-scroll when the user is already within
// ~80 px of the bottom. Otherwise leave their scroll position alone — they're
// reading earlier output and don't want to be yanked back.
// rAF-batched scroll-to-bottom for streaming agent output.
// Each `appendAgentLine` call used to do `el.scrollTop = el.scrollHeight`
// synchronously — that's a forced layout reflow per line. On Android WebView
// during a 50-line streaming burst that's 50 reflows back-to-back, blocking
// the input handler for hundreds of ms (keyboard delete drops, typing lag).
// Coalescing all writes within a frame into one rAF callback collapses 50
// reflows into 1.
const _pinScrollQueue = new Map();  // sessionId -> {el, freshMount}

function _isAgentOutputPinned(el, sessionId) {
  if (!el) return true;
  if (chatSelectionActive(el)) return false;
  // If we have a pending pin-scroll for this session, treat as still pinned —
  // the DOM read below would return the pre-write state during a streaming
  // burst and report "not at bottom" even though we're about to scroll there.
  if (sessionId && _pinScrollQueue.has(sessionId)) return true;
  return (el.scrollHeight - el.scrollTop - el.clientHeight) < 80;
}

function _scheduleAgentPinScroll(sessionId, el, freshMount) {
  if (!el) return;
  const wasQueued = _pinScrollQueue.has(sessionId);
  _pinScrollQueue.set(sessionId, { el, freshMount: !!freshMount });
  if (wasQueued) return;
  requestAnimationFrame(() => {
    const entry = _pinScrollQueue.get(sessionId);
    _pinScrollQueue.delete(sessionId);
    if (!entry) return;
    const target = entry.el;
    if (!target || !target.isConnected || chatSelectionActive(target)) return;
    target.scrollTop = target.scrollHeight;
    if (entry.freshMount && target.scrollHeight > 0) {
      target.dataset.scrollInitialized = '1';
    }
  });
}

// Forget a queued scroll-to-bottom: the caller has just put the reader back.
function _dropAgentPinScroll(sessionId) { _pinScrollQueue.delete(sessionId); }
window._dropAgentPinScroll = _dropAgentPinScroll;

// ── interop: window re-exposure for inline/generated/cross-module callers ──
window.formatAgentText = formatAgentText;
window.isTableLine = isTableLine;
window.formatTableLine = formatTableLine;
window.isPipeTable = isPipeTable;
window.buildPipeTable = buildPipeTable;
window.agentLineCls = agentLineCls;
// Exported for the optimistic-echo paths in conversation.js, which build the
// bubble className directly instead of going through agentLineCls().
window.isSlashCommandLine = isSlashCommandLine;
window.SLASH_COMMAND_RE = SLASH_COMMAND_RE;
window.collapseIntoPlanButton = collapseIntoPlanButton;
window.collapseIntoDraftBlock = collapseIntoDraftBlock;
window.isInterimDimProvider = isInterimDimProvider;
window.markInterimNarration = markInterimNarration;
window.armDraftCollapse = armDraftCollapse;
window.noteDraftFollowup = noteDraftFollowup;
window.isStopHookRedoLine = isStopHookRedoLine;
window.stopHookRedoKind = stopHookRedoKind;
window.stopHookDraftReplaced = stopHookDraftReplaced;
window.expandAgentOutput = expandAgentOutput;
window._isAgentOutputPinned = _isAgentOutputPinned;
window._scheduleAgentPinScroll = _scheduleAgentPinScroll;
