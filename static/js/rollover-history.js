import { splitLineIds, withSplitIds } from './split-send.js';
import { findOlderConversation } from './conversation-older.js';

// rolled_from describes lineage. Only the current buffer can show whether a
// transcript is still available after an engine change, rebuild or trim.
const requestedRows = new Set();
const histories = new Map();
const ENGINE_BOUNDARY = /^\[(?:Now on |Moved on from ).+\]$/;
const AGENT_CLOCK_SKEW_MS = 1000;

export function clearRolloverHistory(sessionId) {
  histories.delete(sessionId);
}

export function resetRolloverLoads(sessionId) {
  const history = histories.get(sessionId);
  if (!history) return;
  history.loaded.clear();
  history.loading = null;
}

export function hasLoadedRolloverHistory(sessionId) {
  return !!histories.get(sessionId)?.loaded.size;
}

function chainFor(projectId, sessionId) {
  const status = agentStatusCache[sessionId] || {};
  const nativeId = status.claudeSessionId || status.providerSessionId;
  if (!projectId) return [];
  const rows = conversationsCache[projectId];
  const matches = row => {
    if (status.claudeSessionId) return row.claude_session_id === nativeId;
    if (nativeId) return row.provider_session_id === nativeId && row.provider === status.provider;
    // A reconstructed engine handoff can only have the Clayrune chat ID.
    return row.mc_session_id === sessionId;
  };
  const find = () => (conversationsCache[projectId] || []).find(matches)
    || findOlderConversation(projectId, matches);
  const row = find();
  // Claude's include parameter can recover an open chat outside the first page.
  if (!row && rows && status.claudeSessionId && activeAgentTab[projectId] === sessionId) {
    const key = `${projectId}:${nativeId}`;
    if (!requestedRows.has(key)) {
      requestedRows.add(key);
      setTimeout(async () => {
        await loadConversations(projectId);
        // The first call may have joined a request sent before this tab opened.
        if (!find()) await loadConversations(projectId);
      }, 0);
    }
  }
  return [...new Set(row?.rolled_from || [])];
}

function isBoundary(line) {
  return window.isRolloverLine?.(line) || ENGINE_BOUNDARY.test(line)
    || line === '[Starting a regular chat turn with the prior conversation]';
}

function bufferFor(sessionId) {
  return [agentOutputBuffers[sessionId] || [], agentOutputTimestamps[sessionId] || []];
}

function transcriptLines(lines, times) {
  const result = [];
  let segment = 0;
  let usersBefore = 0;
  for (const [index, line] of lines.entries()) {
    const text = line.trim();
    if (!text) continue;
    if (isBoundary(text)) {
      result.push({ kind: 'boundary', index, rolled: !!window.isRolloverLine?.(text) });
      segment++;
      continue;
    }
    const cls = window.agentLineCls(text);
    if (cls.includes('agent-line-tool')) continue;
    const time = Date.parse(times[index]);
    const marker = window.isStopHookRedoLine(text) || cls.includes('agent-line-status')
      || cls.includes('agent-line-hidden') || cls.includes('agent-line-queued');
    if (marker && !Number.isFinite(time)) continue;
    const kind = marker ? 'marker' : cls.includes('agent-line-prompt') ? 'user' : 'agent';
    result.push({ kind, text, time, index, segment, usersBefore });
    if (kind === 'user') usersBefore++;
  }
  return result;
}

function edgeWithUsers(buffer, anchor, needed) {
  let edge = anchor;
  while (needed > 0) {
    const kind = buffer[--edge]?.kind;
    if (kind === 'user') needed--;
    else if (kind !== 'marker') return -1;
  }
  return edge;
}

// A mid-task rollover writes the next part's first prompt itself. That prompt
// is in the transcript but never in the chat, so its marker stands in for it.
function startWithUsers(buffer, anchor, needed) {
  const edge = edgeWithUsers(buffer, anchor, needed);
  if (edge >= 0) return edge;
  const shown = edgeWithUsers(buffer, anchor, needed - 1);
  let before = shown - 1;
  while (buffer[before]?.kind === 'marker') before--;
  return shown >= 0 && buffer[before]?.rolled ? shown : -1;
}

function matchingOffsets(buffer, offsets, line) {
  return (offsets.get(line.text) || []).filter(index => {
    const shown = buffer[index];
    return shown.kind === line.kind && Math.abs(shown.time - line.time) <= AGENT_CLOCK_SKEW_MS;
  });
}

function matchingEnd(buffer, matches, anchors, first, trailingUsers) {
  let previous = first;
  for (let i = 1; i < anchors.length; i++) {
    const shown = buffer[previous];
    // The CLI can rewrite a prompt and stamps it when it reads it. Count
    // prompts between matched replies. Live-only lines may also be there.
    const needed = anchors[i].usersBefore - anchors[i - 1].usersBefore;
    const candidates = matches[i].filter(index => index > previous
      && buffer[index].segment === shown.segment && buffer[index].usersBefore - shown.usersBefore >= needed);
    if (candidates.length > 1) return null;
    if (!candidates.length) return -1;
    previous = candidates[0];
  }
  // Notices the transcript does not keep can follow the last reply too.
  while (trailingUsers > 0) {
    const kind = buffer[++previous]?.kind;
    if (!kind || kind === 'boundary') return -1;
    if (kind === 'user') trailingUsers--;
  }
  return previous;
}

function retainedRange(buffer, offsets, part) {
  if (part.some(line => line.kind === 'boundary')
      || !part.some(line => line.kind === 'agent' && Number.isFinite(line.time))) return null;
  const anchors = part.filter(line => line.kind !== 'user');
  const last = part.at(-1);
  const trailingUsers = last.usersBefore + Number(last.kind === 'user') - anchors.at(-1).usersBefore;
  const matches = anchors.map(line => matchingOffsets(buffer, offsets, line));
  let range = null;
  for (const anchor of matches[0]) {
    const start = startWithUsers(buffer, anchor, anchors[0].usersBefore);
    if (start < 0) continue;
    const end = matchingEnd(buffer, matches, anchors, anchor, trailingUsers);
    if (end === null) return null;
    if (end < 0) continue;
    if (range) return null;
    range = { start: buffer[start].index, end: buffer[end].index };
  }
  return range;
}

function retainedParts(chain, parts, buffer) {
  const offsets = new Map();
  for (const [index, line] of buffer.entries()) {
    if (line.kind !== 'agent' && line.kind !== 'marker') continue;
    if (!offsets.has(line.text)) offsets.set(line.text, []);
    offsets.get(line.text).push(index);
  }
  const matches = [];
  for (const id of chain) {
    const part = parts.get(id);
    const range = part && retainedRange(buffer, offsets, part.comparable);
    if (range) matches.push({ id, ...range });
  }
  // One run of visible messages cannot certify two transcript parts.
  return new Map(matches.filter(match => !matches.some(other => other !== match
    && other.start <= match.end && match.start <= other.end)).map(({ id, end }) => [id, end]));
}

async function readPart(projectId, id, signal) {
  const url = `${API_BASE}/api/project/${encodeURIComponent(projectId)}/transcript/${encodeURIComponent(id)}/full-buffer`;
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data = await response.json();
  if (!Array.isArray(data.log_lines) || !data.log_lines.length) throw new Error('Empty transcript');
  const lines = data.log_lines;
  const times = lines.map((_, i) => data.log_line_ts?.[i] || null);
  return { lines, times, comparable: transcriptLines(lines, times) };
}

function nextUncheckedPart(chain, history, retained) {
  const id = chain.findLast(id => history.loaded.has(id) || !retained.has(id));
  if (id !== undefined && !history.loaded.has(id) && !history.parts.has(id)) return id;
}

async function checkParts(projectId, sessionId, history, id) {
  history.checking = true;
  const signal = AbortSignal.timeout(5000);
  while (id !== undefined) {
    try {
      history.parts.set(id, await readPart(projectId, id, signal));
    } catch {
      // Display the control if a check fails. A click retries the read.
      history.parts.set(id, null);
    }
    if (histories.get(sessionId) !== history) return;
    const chain = chainFor(projectId, sessionId);
    const retained = retainedParts(chain, history.parts, transcriptLines(...bufferFor(sessionId)));
    // Leave the first unproven part and everything older available on demand.
    id = nextUncheckedPart(chain, history, retained);
  }
  history.checking = false;
  restoreRolloverButton(sessionId);
}

function availableParts(projectId, sessionId) {
  const chain = chainFor(projectId, sessionId);
  if (!chain.length) return null;
  let history = histories.get(sessionId);
  if (!history) {
    history = { parts: new Map(), loaded: new Set(), loading: null, checking: false };
    histories.set(sessionId, history);
  }
  const [lines, times] = bufferFor(sessionId);
  const retained = history.parts.size ? retainedParts(chain, history.parts, transcriptLines(lines, times)) : new Map();
  // Reopening an ordinary head-only transcript has no carryover marker. Keep
  // the existing click-to-fetch behavior in that case.
  if (!history.checking && times.some(time => time) && lines.some(line => isBoundary(line.trim()))) {
    const id = nextUncheckedPart(chain, history, retained);
    if (id !== undefined) void checkParts(projectId, sessionId, history, id);
  }
  const missing = chain.filter(id => !retained.has(id) && !history.loaded.has(id));
  const loaded = chain.filter(id => history.loaded.has(id)).length;
  return { chain, history, retained, missing, total: missing.length + loaded + 1, pending: history.checking };
}

function buttonHTML(projectId, sessionId, parts) {
  if (!parts?.missing.length || parts.pending) return '';
  const count = `${parts.missing.length} of ${parts.total}`;
  const busy = parts.history.loading ? ';pointer-events:none;opacity:0.4' : '';
  return `<div class="agent-line rollover-load-part" id="rollover-load-${esc(sessionId)}" data-part-count="${count}" style="text-align:center;padding:8px;opacity:0.7;cursor:pointer${busy}" onclick="loadEarlierConversationPart('${window.jsAttr(projectId)}','${esc(sessionId)}')">&#x25B2; Load earlier conversation (part ${count}) &#x25B2;</div>`;
}

export function rolloverHistoryHTML(projectId, sessionId) {
  return buttonHTML(projectId, sessionId, availableParts(projectId, sessionId));
}

export function restoreRolloverButton(sessionId) {
  const output = document.getElementById(`agent-output-${sessionId}`);
  if (!output) return;
  const projectId = agentStatusCache[sessionId]?.projectId
    || agentHistory.find(h => h.sessionId === sessionId)?.projectId;
  const button = document.getElementById(`rollover-load-${sessionId}`);
  const parts = availableParts(projectId, sessionId);
  if (button && parts?.missing.length && !parts.pending
      && button.dataset.partCount === `${parts.missing.length} of ${parts.total}`
      && (button.style.pointerEvents === 'none') === !!parts.history.loading) return;
  button?.remove();
  const html = buttonHTML(projectId, sessionId, parts);
  if (html) output.insertAdjacentHTML('afterbegin', html);
}

async function loadEarlierConversationPart(projectId, sessionId) {
  const parts = availableParts(projectId, sessionId);
  const id = parts?.missing.at(-1);
  if (!id || parts.pending || parts.history.loading) return;
  const { history } = parts;
  const request = { id };
  history.loading = request;
  restoreRolloverButton(sessionId);
  try {
    const part = history.parts.get(id) || await readPart(projectId, id);
    if (histories.get(sessionId) !== history || history.loading !== request) return;
    const current = availableParts(projectId, sessionId);
    if (!current?.missing.includes(id)) return;
    const [lines, times] = bufferFor(sessionId);
    // If an earlier part is already on screen, keep it before this newly
    // loaded part. With a head-only buffer, every click is a prepend.
    const previous = current.chain.slice(0, current.chain.indexOf(id)).findLast(link => current.retained.has(link));
    const insert = previous === undefined ? 0 : current.retained.get(previous) + 1;
    const alignedTimes = lines.map((_, i) => times[i] || null);
    const ids = splitLineIds(lines);
    const combined = lines.slice(0, insert).concat(part.lines, lines.slice(insert));
    withSplitIds(combined, ids.slice(0, insert));
    agentOutputBuffers[sessionId] = withSplitIds(combined, ids.slice(insert), insert + part.lines.length);
    agentOutputTimestamps[sessionId] = alignedTimes.slice(0, insert).concat(part.times, alignedTimes.slice(insert));
    history.loaded.add(id);
    expandedOutputSessions.add(sessionId);
    refreshModal();
    window._repaintAgentOutput?.(sessionId, true);
    const status = agentStatusCache[sessionId] || {};
    if (status.status === 'running' && !status.waitingForPlanApproval && !status.waitingForQuestion) {
      showTypingIndicator(sessionId);
    }
  } catch {
    if (histories.get(sessionId) === history && history.loading === request) {
      showToast('Could not load earlier conversation', 3000);
    }
  } finally {
    if (histories.get(sessionId) === history && history.loading === request) {
      history.loading = null;
      restoreRolloverButton(sessionId);
    }
  }
}

window._restoreRolloverButton = restoreRolloverButton;
window.loadEarlierConversationPart = loadEarlierConversationPart;
