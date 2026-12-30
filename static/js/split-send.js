const bufferIds = new WeakMap();
const outputs = new WeakMap();

// Indices belong to a particular buffer, including through browser replay.
export function splitLineIds(lines) {
  return bufferIds.get(lines) || [];
}

export function rememberSplitId(lines, index, id) {
  if (!id) return;
  if (!bufferIds.has(lines)) bufferIds.set(lines, []);
  bufferIds.get(lines)[index] = id;
}

export function withSplitIds(lines, ids, offset = 0) {
  for (const [index, id] of Object.entries(ids || {})) {
    rememberSplitId(lines, Number(index) + offset, id);
  }
  return lines;
}

export function trimSplitLines(lines, times, keep) {
  const cut = lines.length - keep;
  if (cut <= 0) return [lines, times];
  const ids = splitLineIds(lines);
  const kept = [];
  const keptTimes = [];
  lines.forEach((line, index) => {
    if (index < cut && !ids[index]) return;
    rememberSplitId(kept, kept.length, ids[index]);
    kept.push(line);
    keptTimes.push(times[index]);
  });
  return [kept, keptTimes];
}

export function splitDisplayLine(text) {
  // A steer's framing newlines otherwise add blank rows to the prompt bubble.
  if (text.startsWith('\n> ') && text.endsWith('\n')) text = text.slice(1, -1);
  return text.replace(/^> \[queued\] /, '> ');
}

export function splitPollDelay(items) {
  if (items.some(({ phase }) => ['waiting', 'withdrawing', 'launching'].includes(phase))) return 500;
  if (items.some(({ phase }) => ['unconfirmed', 'left', 'launch_unknown'].includes(phase))) return 5000;
  return null;
}

function button(label, run) {
  const control = document.createElement('button');
  control.type = 'button';
  control.className = 'btn-fresh';
  control.textContent = label;
  control.addEventListener('click', run);
  return control;
}

function actionRow(record, move, open, moveLabel) {
  const actions = document.createElement('div');
  actions.className = 'mc-split-actions';
  const tell = text => {
    const line = document.createElement('span');
    line.textContent = text;
    line.setAttribute('role', 'status');
    actions.append(line);
  };
  const add = (label, action) => actions.append(button(label, () => move(record.id, action)));
  switch (record.phase) {
    case 'waiting':
      add(moveLabel, 'move');
      break;
    case 'withdrawing':
      tell('Taking back this message…');
      break;
    case 'launching':
      tell('Opening a new chat…');
      break;
    case 'moved':
      actions.append(button('Moved to a new chat', () => open(record.child, record.child_live)));
      break;
    case 'picked_up':
      tell('The agent already has this message.');
      break;
    case 'unconfirmed':
      tell('Couldn’t confirm this message was taken back');
      add('Send to new chat anyway', 'anyway');
      add('Leave it here', 'leave');
      break;
    case 'left':
      tell('Left here for the agent.');
      break;
    case 'withdrawn':
    case 'left_withdrawn':
    case 'retry':
      tell('The message was taken back. The new chat hasn’t started.');
      add('Retry', 'retry');
      break;
    case 'launch_unknown': {
      tell('Couldn’t confirm whether the new chat started. Your message is saved.');
      const retry = button('Retry', () => {});
      retry.disabled = true;
      actions.append(retry);
      break;
    }
  }
  return actions;
}

// The chat list otherwise learns about a new chat on its next 15 s look.
async function addChatRow(project, parent, record) {
  const add = () => {
    const rows = conversationsCache[project];
    // An unloaded list stays unloaded: a one-row cache would pass for a full one.
    if (!Array.isArray(rows) || rows.some(row => row.mc_session_id === record.child)) return;
    const from = agentStatusCache[parent] || {};
    window.upsertConversationCache(project, '', record.text, 'running', {
      mcSessionId: record.child, provider: from.provider, live: true, spawnedBy: parent,
      triggerType: 'manual', source: 'split-send',
      character: from.character, identity: from.identity,
    });
    window.paintChatList(project);
  };
  add();
  // A load that started before the move replaces the list without this chat.
  await window.loadConversations(project);
  add();
}

export function mountSplitSend(project, session, output, render, options = {}) {
  if (!project || !session || !output) return;
  const cached = outputs.get(output);
  if (cached?.session === session) {
    cached.repaint();
    if (!cached.active) cached.schedule(0);
    return;
  }
  cached?.stop();
  const endpoint = `/api/project/${encodeURIComponent(project)}/agent/split-send/${encodeURIComponent(session)}`;
  let records = [];
  let parent = '';
  let parentLive = false;
  let busy = false;
  let focused = '';
  let timer;
  let moveVersion = 0;
  const unmoved = new Set();
  let stopped = false;
  const open = options.open || ((sid, live) => window.openConversation(project, '', sid, !!live));
  const schedule = delay => {
    clearTimeout(timer);
    if (stopped) return;
    view.active = true;
    timer = setTimeout(refresh, delay);
  };
  const view = { active: false, session, repaint, schedule, stop() { stopped = true; clearTimeout(timer); } };
  outputs.set(output, view);

  async function move(id, action) {
    if (busy) return;
    if (action === 'anyway' && !window.confirm(
      'The original agent may still run this message. Send it to a new chat as well?')) return;
    moveVersion++;
    busy = true;
    focused = id;
    repaint();
    try {
      const response = await fetch(endpoint, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id, action }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.message || result.error);
      records = records.filter(record => record.id !== id).concat(result);
      listMoved();
      options.changed?.(result);
    } catch (error) {
      window.showToast?.(error.message || 'Could not move this message', 4000);
    } finally {
      busy = false;
      repaint();
      schedule(0);
    }
  }

  function repaint() {
    if (parent && !options.hideParent && !output.querySelector('.mc-split-parent')) {
      const backlink = button('Back to original chat', () => open(parent, parentLive));
      backlink.classList.add('mc-split-parent');
      output.prepend(backlink);
    }
    const bubbles = new Map([...output.querySelectorAll('[data-split-message]')]
      .map(bubble => [bubble.dataset.splitMessage, bubble]));
    const byId = new Map(records.map(record => [record.id, record]));
    for (const [id, bubble] of bubbles) {
      if (!byId.has(id)) {
        if (bubble.hasAttribute('data-split-copy')) {
          bubble.remove();
          continue;
        }
        bubble.querySelector('.mc-split-actions')?.remove();
        delete bubble.dataset.splitState;
      }
    }
    for (const record of records) {
      let bubble = bubbles.get(record.id);
      if (options.hideMoved && record.phase === 'moved') {
        bubble?.remove();
        continue;
      }
      if (!bubble && record.text && record.phase !== 'picked_up') {
        render(record.text);
        bubble = output.lastElementChild;
        if (bubble) {
          bubble.dataset.splitMessage = record.id;
          bubble.dataset.splitCopy = '';
        }
      }
      if (!bubble) continue;
      const phase = busy && focused === record.id && record.phase === 'waiting' ? 'withdrawing' : record.phase;
      const state = `${phase}:${record.child || ''}:${record.child_live || ''}`;
      if (bubble.dataset.splitState === state) continue;
      bubble.dataset.splitState = state;
      bubble.querySelector('.mc-split-actions')?.remove();
      bubble.append(actionRow({ ...record, phase }, move, open, options.moveLabel || 'Send to new chat'));
    }
  }

  function listMoved() {
    for (const record of records) {
      if (record.phase !== 'moved') unmoved.add(record.id);
      else if (unmoved.delete(record.id)) addChatRow(project, session, record);
    }
  }

  async function refresh() {
    if (stopped || !output.isConnected || busy) {
      view.active = false;
      return;
    }
    const version = moveVersion;
    try {
      // POST, not GET: the phone app strips a GET's browser headers, and the
      // server then refuses the page as if it were an agent.
      const response = await fetch(`${endpoint}/read`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: options.includeWaitingText ? '{"include_waiting_text":true}' : '{}',
      });
      if (response.ok) {
        const data = await response.json();
        if (!stopped && version === moveVersion) {
          records = data.items || [];
          parent = data.parent;
          parentLive = data.parent_live;
          listMoved();
          repaint();
        }
      }
    } catch (error) {
      // An open chat will retry on its next repaint or stream update.
      console.warn('Could not refresh waiting messages', error);
    }
    if (version !== moveVersion) return;
    view.active = false;
    const next = splitPollDelay(records);
    if (next !== null) schedule(next);
  }
  schedule(0);
}
