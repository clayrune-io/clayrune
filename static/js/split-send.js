const marker = /^(\s*> )\[split-send:([\da-f-]{36})\] /;
const outputs = new WeakMap();

export function waitingLine(text) {
  const match = marker.exec(text);
  return match ? { id: match[2], text: text.replace(marker, '$1').replace(/^(\s*> )\[queued\] /, '$1') } : null;
}

function button(label, run) {
  const control = document.createElement('button');
  control.type = 'button';
  control.className = 'btn-fresh';
  control.textContent = label;
  control.addEventListener('click', run);
  return control;
}

function actionRow(record, move, open) {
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
      add('Send to new chat', 'move');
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

export function mountSplitSend(project, session, output, render) {
  if (!project || !session || !output) return;
  const cached = outputs.get(output);
  if (cached) {
    cached.repaint();
    if (!cached.active) cached.schedule(0);
    return;
  }
  const endpoint = `/api/project/${encodeURIComponent(project)}/agent/split-send/${encodeURIComponent(session)}`;
  let records = [];
  let parent = '';
  let parentLive = false;
  let busy = false;
  let focused = '';
  let timer;
  let requesting = false;
  const open = (sid, live) => window.openConversation(project, '', sid, !!live);
  const schedule = delay => {
    clearTimeout(timer);
    view.active = true;
    timer = setTimeout(refresh, delay);
  };
  const view = { active: false, repaint, schedule };
  outputs.set(output, view);

  async function move(id, action) {
    if (busy) return;
    if (action === 'anyway' && !window.confirm(
      'The original agent may still run this message. Send it to a new chat as well?')) return;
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
    } catch (error) {
      window.showToast?.(error.message || 'Could not move this message', 4000);
    } finally {
      busy = false;
      repaint();
      schedule(0);
    }
  }

  function repaint() {
    if (parent && !output.querySelector('.mc-split-parent')) {
      const backlink = button('Back to original chat', () => open(parent, parentLive));
      backlink.classList.add('mc-split-parent');
      output.prepend(backlink);
    }
    const bubbles = new Map([...output.querySelectorAll('[data-split-message]')]
      .map(bubble => [bubble.dataset.splitMessage, bubble]));
    const byId = new Map(records.map(record => [record.id, record]));
    for (const [id, bubble] of bubbles) {
      if (!byId.has(id)) {
        bubble.querySelector('.mc-split-actions')?.remove();
        delete bubble.dataset.splitState;
      }
    }
    for (const record of records) {
      let bubble = bubbles.get(record.id);
      if (!bubble && record.text && record.phase !== 'picked_up') {
        render(record.text);
        bubble = output.lastElementChild;
        if (bubble) bubble.dataset.splitMessage = record.id;
      }
      if (!bubble) continue;
      const phase = busy && focused === record.id && record.phase === 'waiting' ? 'withdrawing' : record.phase;
      const state = `${phase}:${record.child || ''}:${record.child_live || ''}`;
      if (bubble.dataset.splitState === state) continue;
      bubble.dataset.splitState = state;
      bubble.querySelector('.mc-split-actions')?.remove();
      bubble.append(actionRow({ ...record, phase }, move, open));
    }
  }

  async function refresh() {
    view.active = false;
    if (!output.isConnected) return;
    if (requesting || busy) {
      schedule(500);
      return;
    }
    requesting = true;
    try {
      const response = await fetch(endpoint);
      if (!response.ok) return;
      const data = await response.json();
      records = data.items || [];
      parent = data.parent;
      parentLive = data.parent_live;
      repaint();
    } catch (error) {
      // An open chat will retry on its next repaint or stream update.
      console.warn('Could not refresh waiting messages', error);
    } finally {
      requesting = false;
    }
    if (records.some(record => ['waiting', 'withdrawing', 'unconfirmed', 'launching', 'launch_unknown', 'left'].includes(record.phase))) {
      schedule(500);
    }
  }
  schedule(0);
}
