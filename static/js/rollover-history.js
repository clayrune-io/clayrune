// rolled_from describes lineage. Only the current buffer can show whether a
// transcript is still available after an engine change, rebuild or trim.
const requestedRows = new Set();
const histories = new Map();
const ENGINE_BOUNDARY = /^\[(?:Now on |Moved on from ).+\]$/;
const CLOCK_SKEW_MS = 3000; // Live receipt time versus the transcript event time.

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
  const find = () => (conversationsCache[projectId] || []).find(row => {
    if (status.claudeSessionId) return row.claude_session_id === nativeId;
    if (nativeId) return row.provider_session_id === nativeId && row.provider === status.provider;
    // A reconstructed engine handoff can only have the Clayrune chat ID.
    return row.mc_session_id === sessionId;
  });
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
  for (const [index, line] of lines.entries()) {
    const text = line.trim();
    if (!text || text.startsWith('[tool: ')) continue;
    result.push({ text, time: Date.parse(times[index]), index });
  }
  return result;
}

function retainedRange(buffer, offsets, part) {
  // Require every line, in order, with a timestamp on both sides. A lone
  // message or an ambiguous match gives insufficient evidence to hide a part.
  if (part.length < 2 || part.some(line => !Number.isFinite(line.time))) return null;
  let range = null;
  for (const start of offsets.get(part[0].text) || []) {
    if (start + part.length > buffer.length) break;
    if (!part.every(({ text, time }, i) => {
      const shown = buffer[start + i];
      return shown.text === text && Math.abs(shown.time - time) <= CLOCK_SKEW_MS;
    })) continue;
    if (range) return null;
    range = { start: buffer[start].index, end: buffer[start + part.length - 1].index };
  }
  return range;
}

function retainedParts(chain, parts, buffer) {
  const offsets = new Map();
  for (const [index, line] of buffer.entries()) {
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

async function checkParts(projectId, sessionId, history, ids) {
  // Limit concurrent reads so a long chain leaves room for the chat stream.
  const signal = AbortSignal.timeout(5000);
  for (let start = 0; start < ids.length; start += 2) {
    if (histories.get(sessionId) !== history) return;
    await Promise.all(ids.slice(start, start + 2).map(async id => {
      try {
        history.parts.set(id, await readPart(projectId, id, signal));
      } catch {
        // Display the control if a check fails. A click retries the read.
        history.parts.set(id, null);
      }
    }));
  }
  if (histories.get(sessionId) === history) restoreRolloverButton(sessionId);
}

function availableParts(projectId, sessionId) {
  const chain = chainFor(projectId, sessionId);
  if (!chain.length) return null;
  let history = histories.get(sessionId);
  if (!history) {
    history = { parts: new Map(), loaded: new Set(), loading: null };
    histories.set(sessionId, history);
  }
  const [lines, times] = bufferFor(sessionId);
  // Reopening an ordinary head-only transcript has no carryover marker. Keep
  // the existing click-to-fetch behavior in that case.
  if (times.some(time => time) && lines.some(line => isBoundary(line.trim()))) {
    const unchecked = chain.filter(id => !history.parts.has(id) && !history.loaded.has(id));
    if (unchecked.length) {
      for (const id of unchecked) history.parts.set(id, undefined);
      void checkParts(projectId, sessionId, history, unchecked);
    }
  }
  const retained = history.parts.size ? retainedParts(chain, history.parts, transcriptLines(lines, times)) : new Map();
  const pending = chain.some(id => history.parts.has(id) && history.parts.get(id) === undefined && !history.loaded.has(id));
  const missing = chain.filter(id => !retained.has(id) && !history.loaded.has(id));
  const loaded = chain.filter(id => history.loaded.has(id)).length;
  return { chain, history, retained, missing, total: missing.length + loaded + 1, pending };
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
    agentOutputBuffers[sessionId] = lines.slice(0, insert).concat(part.lines, lines.slice(insert));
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
