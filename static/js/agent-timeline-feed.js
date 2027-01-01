import { timelineReplyHTML } from './agent-timeline-reply.js';
import { dateKeyLocal, formatDateDivider } from './chat-date.js';
import { clockTime, dotsHTML, threadCardHTML, threadSeen } from './agent-timeline-cards.js';

const itemKey = item => JSON.stringify([item.session, item.id]);
const compare = (a, b) => a < b ? -1 : a > b ? 1 : 0;
const order = (a, b) => a.time - b.time || compare(a.session, b.session) || compare(a.id, b.id);

export function newFeed() {
  return { items: [], cursor: null, loaded: false, pending: [], reading: null, lastSeen: 0 };
}

// What an automatic run was told to do. Nobody typed it in this chat.
function taskHTML(item) {
  return `<details data-item="${esc(itemKey(item))}" class="timeline-task"${item.text.length < 400 ? ' open' : ''}>
    <summary>Instructions <time datetime="${new Date(item.time * 1000).toISOString()}">${esc(clockTime(item.time))}</time></summary>
    <div class="timeline-message-text is-rich">${window.escPromptWithImages(item.text, false)}</div></details>`;
}

export function messageHTML(item) {
  if (item.who === 'task') return taskHTML(item);
  const agent = item.who === 'agent';
  const unknown = item.who === 'unknown';
  return `<article data-item="${esc(itemKey(item))}" class="timeline-message${agent ? '' : ' is-human'}${unknown ? ' is-unknown' : ''}"
    ${item.waiting_message_id ? `data-split-message="${esc(item.waiting_message_id)}"` : ''}
    ${unknown ? 'title="Sender unconfirmed"' : ''}>
    <div class="timeline-message-meta"><time datetime="${new Date(item.time * 1000).toISOString()}">${esc(clockTime(item.time))}</time>
      ${item.delivery ? `<span class="timeline-delivery">${esc(item.delivery)}</span>` : ''}</div>
    <div class="timeline-message-text is-rich">${agent
      ? timelineReplyHTML(item.text, item.topic_id) : window.escPromptWithImages(item.text, false)}</div>
  </article>`;
}

export function reconcilePending(view) {
  const used = new Set();
  view.pending = view.pending.filter(send => {
    const item = view.items.find(item => item.kind !== 'thread' && item.who !== 'agent' && !used.has(itemKey(item))
      && item.session === send.session
      && (send.timeline_send_at != null ? item.timeline_send_at === send.timeline_send_at
        : item.time >= send.time - 2 && item.text === send.text));
    if (item) used.add(itemKey(item));
    return !item;
  });
}

export function mergeFeed(state, view, data, { main, older }) {
  const snapshot = data.items;
  let retained = view.items;
  if (main) {
    const current = new Map(data.threads.map(card => [card.topic_id, card]));
    retained = retained.flatMap(item => item.kind === 'thread'
      ? (current.has(item.topic_id) ? [current.get(item.topic_id)] : [])
      : item.session === data.main_id ? [item] : []);
    if (state.mainId && state.mainId !== data.main_id) view.pending = [];
    state.mainId = data.main_id;
    state.cards = data.threads;
    for (const card of state.cards) threadSeen(state, card);
    state.topics = data.topics;
  } else if (!data.topics.some(topic => topic.id === view.sid)) {
    retained = [];
    view.pending = [];
  }
  // Before a chat has a transcript the server stands in for its messages under
  // other ids. Once the real ones arrive, keeping both would show each twice.
  const real = new Set(snapshot.filter(item => item.kind !== 'thread' && !item.stand_in).map(item => item.session));
  retained = retained.filter(item => !item.stand_in || !real.has(item.session));
  const combined = new Map([...retained, ...snapshot].map(item => [itemKey(item), item]));
  view.items = [...combined.values()].sort(order);
  if (!view.loaded || older) view.cursor = data.next_cursor;
  view.loaded = true;
  reconcilePending(view);
}

export async function loadFeed(state, view, signal, { main, older = false }) {
  const params = new URLSearchParams({ agent: state.agent });
  if (!main) params.set('topic', view.sid);
  const { run } = state;
  if (run) params.set('run', run);
  if (older) params.set('before', JSON.stringify(view.cursor));
  const res = await fetch(`${window.API_BASE || ''}/api/project/${encodeURIComponent(state.project)}/agent-timeline?${params}`, { signal });
  const data = await res.json();
  if (data.code === 'feed_expired' && older) {
    view.cursor = null;
    view.loaded = false;
    return loadFeed(state, view, signal, { main });
  }
  if (!res.ok) throw new Error(data.error || 'Conversation history is unavailable.');
  if (signal.aborted) return;
  mergeFeed(state, view, data, { main, older });
  if (main) state.fedRun = run;
}

export class FeedView {
  constructor(scroll, view, state) {
    this.scroll = scroll;
    this.messages = scroll.querySelector('[data-messages]');
    this.view = view;
    this.state = state;
    this.scroll.addEventListener('scroll', () => {
      if (!this.scroll.clientHeight || this.scroll.scrollTop === this.placed) return;
      this.placed = null;
      this.view.reading = this.reading();
    }, { passive: true });
    this.resized = new ResizeObserver(() => this.place());
    this.resized.observe(scroll);
    this.resized.observe(this.messages);
  }

  disconnect() {
    this.resized.disconnect();
  }

  reading() {
    const { scrollHeight, scrollTop, clientHeight } = this.scroll;
    if (scrollHeight - scrollTop - clientHeight < 48) return null;
    const top = this.scroll.getBoundingClientRect().top;
    const item = [...this.messages.querySelectorAll('[data-item]')].find(el => el.getBoundingClientRect().bottom > top);
    return item ? { key: item.dataset.item, offset: item.getBoundingClientRect().top - top } : null;
  }

  place() {
    if (!this.scroll.clientHeight) return;
    const reading = this.view.reading;
    if (!reading) this.scroll.scrollTop = this.scroll.scrollHeight;
    else {
      const item = [...this.messages.querySelectorAll('[data-item]')].find(el => el.dataset.item === reading.key);
      if (item) this.scroll.scrollTop += item.getBoundingClientRect().top - this.scroll.getBoundingClientRect().top - reading.offset;
    }
    this.placed = this.scroll.scrollTop;
  }

  paint({ working, step = '', note = '', threshold = 0, empty, main }) {
    const { view, state } = this;
    const items = [...view.items, ...view.pending].sort(order);
    const now = new Date();
    let previousDay;
    let markUnread = threshold > 0;
    let html = view.cursor ? '<button type="button" class="timeline-older" data-older>Load older messages</button>' : '';
    for (const item of items) {
      const date = new Date(item.time * 1000);
      const day = dateKeyLocal(date);
      if (day !== previousDay) {
        html += `<div class="timeline-day">${formatDateDivider(date, now)}</div>`;
        previousDay = day;
      }
      if (markUnread && !item.delivery && item.time > threshold) {
        html += '<div class="timeline-unread">New since you left</div>';
        markUnread = false;
      }
      html += item.kind === 'thread' ? threadCardHTML(item, state) : messageHTML(item);
    }
    if (!items.length) html += `<p class="timeline-empty">${esc(view.loaded || !main && !view.sid ? empty : 'Loading conversation…')}</p>`;
    if (working) html += `<div class="timeline-message timeline-note" data-note hidden><div class="timeline-message-text is-rich"></div></div>
      <div class="timeline-working" role="status" aria-label="${esc(state.name)} is working">${dotsHTML}<span data-step></span></div>`;
    if (this.markup !== html) {
      this.messages.innerHTML = html;
      this.markup = html;
      if (this.messages.querySelector('.mermaid-block')) window._renderAllMermaidPlaceholders?.(this.messages);
    }
    // Set apart from the markup, so a new step does not redraw every message.
    const line = this.messages.querySelector('[data-step]');
    if (line && line.textContent !== step) {
      line.textContent = step;
      line.parentElement.setAttribute('aria-label', `${state.name} is working${step ? `: ${step}` : ''}`);
    }
    const said = this.messages.querySelector('[data-note]');
    if (said && (said.dataset.note !== note)) {
      said.dataset.note = note;
      said.hidden = !note;
      said.firstElementChild.innerHTML = note ? timelineReplyHTML(note, '') : '';
    }
    this.place();
  }
}
