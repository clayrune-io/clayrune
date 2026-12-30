import { boxHTML, draftId, hasFiles, paintBox, withFiles } from './agent-timeline-box.js';
import { timelineReplyHTML } from './agent-timeline-reply.js';
import { dateKeyLocal, formatDateDivider } from './chat-date.js';

const preference = 'mc_conversation_view';
const visits = new Map();
const active = new Map();
const openers = new Map();
const recent = 'mc_timeline_seen:';
const growsWithText = CSS.supports('field-sizing', 'content');

export const timelineEnabled = () => localStorage.getItem(preference) === 'timeline';

export function timelineSettingHTML() {
  const selected = timelineEnabled() ? 'timeline' : 'classic';
  return `<div class="settings-row">
    <label class="settings-label" for="mc-conversation-view">Conversation view</label>
    <select id="mc-conversation-view" class="settings-select" onchange="setConversationView(this.value)">
      <option value="classic" ${selected === 'classic' ? 'selected' : ''}>Classic</option>
      <option value="timeline" ${selected === 'timeline' ? 'selected' : ''}>One timeline</option>
    </select>
  </div>`;
}

function refresh(project) {
  if (typeof window.refreshModalById === 'function') window.refreshModalById(project);
  else window.refreshModal?.();
}

window.setConversationView = value => {
  localStorage.setItem(preference, value === 'timeline' ? 'timeline' : 'classic');
  if (!timelineEnabled()) {
    for (const project of active.keys()) closeTimeline(project);
  }
  window.refreshModal?.();
};

export function openTimeline(project, agent, name, openChat) {
  if (!timelineEnabled() || !agent) return false;
  const key = JSON.stringify([project, agent]);
  if (active.get(project) === key) return true;
  closeTimeline(project);
  const state = visits.get(key) || {
    key, project, agent, name, target: '', picked: '', draft: '', topics: [], items: [], pending: [],
  };
  Object.assign(state, {
    threshold: Number(localStorage.getItem(recent + key)) || 0,
    filter: '', items: [], cursor: null, loaded: false, lastSeen: 0, reading: null,
  });
  visits.set(key, state);
  active.set(project, key);
  openers.set(key, openChat);
  window.mcPushConvHistory?.();   // the phone's Back returns to the chat list
  refresh(project);
  return true;
}

export function closeTimeline(project) {
  const key = active.get(project);
  if (!key) return;
  const state = visits.get(key);
  if (state.lastSeen) localStorage.setItem(recent + key, String(state.lastSeen));
  active.delete(project);
  openers.delete(key);
}

window.isTimelineOpen = project => active.has(project);

export function timelinePanelHTML(project) {
  const key = timelineEnabled() && active.get(project);
  return key ? `<div class="agent-panel agent-timeline-panel"><mc-agent-timeline data-key="${esc(key)}"></mc-agent-timeline></div>` : '';
}

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}

const score = (a, b) => a.time - b.time || compare(a.session, b.session) || compare(a.id, b.id);
const compare = (a, b) => a < b ? -1 : a > b ? 1 : 0;
const itemKey = item => JSON.stringify([item.session, item.id]);
const tone = topic => topic.waiting ? 'waiting' : topic.working ? 'working' : 'recent';

function choice(state) {
  const latestWaiting = state.topics.filter(t => t.waiting).sort((a, b) => b.time - a.time)[0];
  const newest = [...state.topics].sort((a, b) => b.time - a.time)[0];
  return latestWaiting?.id || newest?.id || '';
}

function topicButton(topic, selected) {
  return `<button type="button" data-filter="${esc(topic.id)}" aria-pressed="${selected}"
    class="timeline-chip" title="${topic.waiting ? 'Waiting for you' : topic.working ? 'Working' : 'Recent'}">
    <span class="timeline-dot ${tone(topic)}" aria-hidden="true"></span><span class="timeline-chip-title">${esc(topic.title)}</span></button>`;
}

function messageHTML(item, named) {
  const date = new Date(item.time * 1000);
  const time = date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const unknown = item.who === 'unknown';
  const agent = item.who === 'agent';
  return `<article data-item="${esc(itemKey(item))}" data-topic="${esc(item.topic_id)}" class="timeline-message${agent ? '' : ' is-human'}${unknown ? ' is-unknown' : ''}"
    ${unknown ? 'title="Sender unconfirmed"' : ''}>
    <div class="timeline-message-meta">
      ${named ? `<button type="button" data-open="${esc(item.topic_id)}">${esc(item.topic_title)}</button>` : ''}
      <time datetime="${date.toISOString()}">${esc(time)}</time>
      ${item.delivery ? `<span class="timeline-delivery">${esc(item.delivery)}</span>` : ''}
    </div>
    <div class="timeline-message-text is-rich">${agent
      ? timelineReplyHTML(item.text, item.topic_id) : window.escPromptWithImages(item.text, false)}</div>
  </article>`;
}

function workingHTML(state, lastTopic) {
  return state.topics.filter(t => t.working && !t.waiting && (!state.filter || t.id === state.filter))
    .map(t => `<div class="timeline-working" role="status" aria-label="${esc(state.name || 'Agent')} is working in ${esc(t.title)}">
      <div class="typing-indicator" aria-hidden="true">${'<span class="act-dot"></span>'.repeat(3)}</div>
      ${t.id === lastTopic ? '' : `<button type="button" data-open="${esc(t.id)}">${esc(t.title)}</button>`}</div>`).join('');
}

function messagesHTML(items, threshold) {
  const now = new Date();
  let lastDay;
  let lastTopic;
  let markUnread = threshold > 0;
  return items.map(item => {
    const date = new Date(item.time * 1000);
    const day = dateKeyLocal(date);
    let html = '';
    if (day !== lastDay) {
      html += `<div class="timeline-day">${formatDateDivider(date, now)}</div>`;
      lastDay = day;
    }
    if (markUnread && !item.delivery && item.time > threshold) {
      html += '<div class="timeline-unread">New since you left</div>';
      markUnread = false;
    }
    // The topic is named once, above the first of its messages in a row.
    html += messageHTML(item, item.topic_id !== lastTopic);
    lastTopic = item.topic_id;
    return html;
  }).join('');
}

function reconcileSends(state) {
  const used = new Set();
  state.pending = state.pending.filter(send => {
    const item = state.items.find(candidate => candidate.who !== 'agent' && !used.has(itemKey(candidate))
      && (candidate.session === send.session || candidate.topic_id === send.topic_id)
      && (send.timeline_send_at != null ? candidate.timeline_send_at === send.timeline_send_at
        : candidate.timeline_send_at == null && candidate.time >= send.time && candidate.text === send.text));
    if (item) used.add(itemKey(item));
    return !item;
  });
}

class AgentTimeline extends HTMLElement {
  connectedCallback() {
    const state = visits.get(this.dataset.key);
    if (!state) return;
    this.state = state;
    this.chips = this.options = this.messageMarkup = this.workingMarkup = null;
    this.innerHTML = `<header class="timeline-header">
        <button type="button" data-back aria-label="Back to chats">‹</button>
        <div><strong>${esc(state.name || 'Agent')}</strong><div data-waiting></div></div>
      </header>
      <nav class="timeline-topics" aria-label="Topics" data-topics></nav>
      <section class="timeline-scroll" aria-label="Conversation timeline" tabindex="0">
        <div class="timeline-messages" data-messages></div>
        <div data-working></div>
      </section>
      <form class="timeline-composer">
        <div class="timeline-target"><button type="button" data-open-target title="Open this chat">Replying in <strong data-target></strong></button>
          <button type="button" data-change aria-expanded="false">Change</button>
        </div>
        <select data-pick aria-label="Reply topic" hidden></select>
        ${boxHTML(state, `Message ${esc(state.name || 'agent')}`)}
        <p data-error role="status" hidden></p>
      </form>`;
    this.scroll = this.querySelector('.timeline-scroll');
    this.messages = this.querySelector('[data-messages]');
    this.input = this.querySelector('textarea');
    this.picker = this.querySelector('[data-pick]');
    this.change = this.querySelector('[data-change]');
    this.input.dataset.project = state.project;
    this.input.value = state.draft;
    this.input.addEventListener('input', () => {
      state.draft = this.input.value;
      if (!state.draft && !state.sending) state.target = state.picked || choice(state);
      this.paintComposer();
    });
    this.input.addEventListener('keydown', event => {
      if (event.key !== 'Enter' || event.isComposing || event.shiftKey) return;
      const enterSends = (localStorage.getItem('enter_mode') || 'enter') === 'enter';
      if (event.ctrlKey || event.metaKey || enterSends) {
        event.preventDefault();
        this.querySelector('form').requestSubmit();
      }
    });
    this.addEventListener('click', this.clickTimeline);
    this.picker.addEventListener('change', () => {
      if (!this.picker.value) return;
      state.target = state.picked = this.picker.value;
      this.picker.hidden = true;
      this.change.setAttribute('aria-expanded', 'false');
      this.paintComposer();
    });
    this.querySelector('form').addEventListener('submit', event => {
      event.preventDefault();
      void this.send();
    });
    this.paint();
    // Saved while scrolling: a modal refresh removes this element first, and a
    // removed scroller always reports 0.
    this.scroll.addEventListener('scroll', () => {
      // Our own scroll reports late, after a picture may have grown the page.
      if (!this.scroll.clientHeight || this.scroll.scrollTop === this.placed) return;
      this.placed = null;
      state.reading = this.reading();
    }, { passive: true });
    this.resized = new ResizeObserver(() => this.place());
    this.resized.observe(this.scroll);
    this.resized.observe(this.messages);
    void this.load();
    this.interval = setInterval(() => {
      if (!document.hidden && this.getClientRects().length) void this.load();
      else if (state.lastSeen) localStorage.setItem(recent + state.key, String(state.lastSeen));
    }, 2500);
  }

  disconnectedCallback() {
    clearInterval(this.interval);
    this.abort?.abort();
    this.removeEventListener('click', this.clickTimeline);
    this.resized?.disconnect();
    if (this.state?.lastSeen) localStorage.setItem(recent + this.state.key, String(this.state.lastSeen));
  }

  // The message at the top of the screen, or null at the newest message.
  reading() {
    const { scrollHeight, scrollTop, clientHeight } = this.scroll;
    if (scrollHeight - scrollTop - clientHeight < 48) return null;
    const top = this.scroll.getBoundingClientRect().top;
    const item = [...this.messages.querySelectorAll('article')].find(el => el.getBoundingClientRect().bottom > top);
    return item ? { key: item.dataset.item, offset: item.getBoundingClientRect().top - top } : null;
  }

  // Hold that message still while pictures load and messages arrive.
  place() {
    if (!this.scroll.clientHeight) return;
    const reading = this.state.reading;
    if (!reading) this.scroll.scrollTop = this.scroll.scrollHeight;
    else {
      const item = [...this.messages.querySelectorAll('article')].find(el => el.dataset.item === reading.key);
      if (item) {
        this.scroll.scrollTop += item.getBoundingClientRect().top - this.scroll.getBoundingClientRect().top - reading.offset;
      }
    }
    this.placed = this.scroll.scrollTop;
  }

  clickTimeline = event => {
    const btn = event.target.closest('button');
    if (!btn || !this.contains(btn)) return;
    const state = this.state;
    if (btn.hasAttribute('data-back')) {
      if (window.innerWidth <= 960) window.mcBackFromConv(state.project);
      else {
        closeTimeline(state.project);
        refresh(state.project);
      }
    } else if (btn.hasAttribute('data-filter') && state.filter !== btn.dataset.filter) {
      this.setFilter(btn.dataset.filter);
      this.paint(true);
      void this.load();
    } else if (btn.hasAttribute('data-older')) {
      void this.load(true);
    } else if (btn.hasAttribute('data-change')) {
      this.picker.hidden = !this.picker.hidden;
      this.change.setAttribute('aria-expanded', String(!this.picker.hidden));
      if (!this.picker.hidden) this.picker.focus();
    } else if (btn.dataset.open || btn.hasAttribute('data-open-target')) {
      const topic = state.topics.find(item => item.id === (btn.dataset.open || state.target));
      if (!topic) return;
      const openChat = openers.get(state.key);
      closeTimeline(state.project);
      openChat?.(topic);
      refresh(state.project);
    }
  };

  setFilter(filter) {
    Object.assign(this.state, { filter, items: [], loaded: false, cursor: null });
    this.abort?.abort();
  }

  async load(older = false) {
    if (this.abort && !this.abort.signal.aborted) return;
    const s = this.state;
    if (older && !s.cursor) return;
    const params = new URLSearchParams({ agent: s.agent });
    if (s.filter) params.set('topic', s.filter);
    if (older) params.set('before', JSON.stringify(s.cursor));
    const abort = this.abort = new AbortController();
    try {
      const res = await fetch(`${window.API_BASE || ''}/api/project/${encodeURIComponent(s.project)}/agent-timeline?${params}`,
        { signal: abort.signal });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Conversation history is unavailable.');
      if (abort.signal.aborted || !this.isConnected) return;
      const retained = new Map(s.items.filter(item => data.topics.some(t => t.id === item.topic_id))
        .map(item => [itemKey(item), item]));
      for (const item of data.items) retained.set(itemKey(item), item);
      const updated = [...retained.values()].sort(score);
      const changed = JSON.stringify([updated, data.topics]) !== JSON.stringify([s.items, s.topics]);
      if (!s.loaded || older) s.cursor = data.next_cursor;
      const first = !s.loaded;
      s.items = updated;
      s.topics = data.topics;
      s.loaded = true;
      const pendingCount = s.pending.length;
      reconcileSends(s);
      if (!s.draft && !s.sending) s.target = s.picked || choice(s);
      if (!s.filter) s.lastSeen = s.items.at(-1)?.time || s.lastSeen;
      if (first || changed || older || s.pending.length !== pendingCount) this.paint(first);
      if (!s.sendError) this.error('');
    } catch (error) {
      if (!abort.signal.aborted && this.isConnected) this.error(error.message);
    } finally {
      if (this.abort === abort) this.abort = null;
    }
  }

  paint(first = false) {
    const s = this.state;
    const waiting = s.topics.filter(topic => topic.waiting).length;
    this.querySelector('[data-waiting]').textContent = waiting ? `${waiting} waiting for you` : '';
    const nav = this.querySelector('[data-topics]');
    const chips = `<button type="button" class="timeline-chip" data-filter="" aria-pressed="${!s.filter}">All</button>`
      + s.topics.map(topic => topicButton(topic, topic.id === s.filter)).join('');
    if (this.chips !== chips) {
      const scrollLeft = nav.scrollLeft;
      nav.innerHTML = chips;
      nav.scrollLeft = scrollLeft;
      this.chips = chips;
    }
    const items = [...s.items];
    for (const pending of s.pending) {
      const topic = s.topics.find(t => t.id === pending.topic_id || t.session === pending.session);
      if (topic && (!s.filter || topic.id === s.filter)) {
        items.push({ ...pending, topic_id: topic.id, topic_title: topic.title });
      }
    }
    const html = (s.cursor ? '<button type="button" class="timeline-older" data-older>Load older messages</button>' : '')
      + (items.length ? messagesHTML(items, s.threshold)
        : `<p class="timeline-empty">${s.loaded ? 'No messages in this timeline.' : 'Loading conversation…'}</p>`);
    if (this.messageMarkup !== html) {
      this.messages.innerHTML = html;
      this.messageMarkup = html;
      if (this.messages.querySelector('.mermaid-block')) window._renderAllMermaidPlaceholders?.(this.messages);
    }
    const working = workingHTML(s, items.at(-1)?.topic_id);
    if (this.workingMarkup !== working) {
      this.querySelector('[data-working]').innerHTML = this.workingMarkup = working;
    }
    if (first) s.reading = null;
    this.place();
    this.paintComposer();
  }

  paintComposer() {
    const s = this.state;
    const target = s.topics.find(t => t.id === s.target);
    this.querySelector('[data-target]').textContent = target?.title || (s.target ? 'Unavailable topic' : 'No topic');
    this.change.disabled = !s.topics.length || !!s.sending;
    const options = s.topics.map(t => `<option value="${esc(t.id)}">${esc(t.title)}</option>`).join('');
    if (this.options !== options) {
      this.picker.innerHTML = '<option value="">Choose a topic</option>' + options;
      this.options = options;
    }
    this.picker.value = target?.id || '';
    this.querySelector('[type="submit"]').disabled = !target || !(s.draft.trim() || hasFiles(s)) || !!s.sending;
    paintBox(this, s);
    this.input.readOnly = !!s.sending;
    if (!growsWithText) {
      this.input.style.height = 'auto';
      this.input.style.height = `${this.input.scrollHeight + 2}px`;
    }
    if (s.sendError) this.error(s.sendError);
  }

  error(message) {
    const el = this.querySelector('[data-error]');
    el.textContent = message;
    el.hidden = !message;
  }

  // A quick reply passes its own text and leaves the typed draft alone.
  async send(quickReply = '') {
    const s = this.state;
    const topic = s.topics.find(t => t.id === s.target);
    const message = (quickReply || s.draft).trim();
    if (!topic || s.sending) return;
    if (!message) return this.input.focus();
    const body = { message, session_id: topic.session, require_existing: true, send_mode: 'queue' };
    if (topic.provider === 'codex' && topic.native_id && topic.session === topic.native_id) {
      Object.assign(body, { provider: topic.provider, provider_session_id: topic.native_id });
    }
    if (!quickReply) body.typed = window.mcTyped?.take(this.input);   // before the box is cleared
    s.sending = true;
    let files;
    const sentAt = Date.now() / 1000;
    s.sendError = '';
    this.error('');
    this.paintComposer();
    try {
      if (!quickReply && hasFiles(s)) {
        files = await withFiles(s, message);
        body.message = files.text;
      }
      const res = await fetch(`${window.API_BASE || ''}/api/project/${encodeURIComponent(s.project)}/agent/send`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok || data.delivered === false || (!data.ok && !data.queued)) {
        throw new Error(data.error || 'This conversation could not accept the reply.');
      }
      s.pending.push({
        session: data.session_id || topic.session, topic_id: topic.id, topic_title: topic.title,
        text: body.message.replace(/\r\n/g, '\n'), time: sentAt, who: 'human',
        timeline_send_at: data.timeline_send_at,
        delivery: data.queued || data.route === 'queue' ? 'Waiting for its turn' : 'Sent',
      });
      reconcileSends(s);
      if (!quickReply) {
        s.draft = '';
        // Or the next page refresh puts the sent words back in the box.
        delete textareaValues[draftId(s)];
      }
      files?.done();
      s.reading = null;
    } catch (error) {
      files?.back();
      s.sendError = error.message;
    } finally {
      s.sending = false;
      const mounted = [...document.querySelectorAll('mc-agent-timeline')].find(el => el.state === s);
      if (mounted) {
        mounted.input.value = s.draft;
        if (s.sendError) mounted.paintComposer();
        else {
          if (s.filter && s.filter !== topic.id) mounted.setFilter('');
          mounted.paint(true);
          void mounted.load();
        }
      }
    }
  }
}

customElements.define('mc-agent-timeline', AgentTimeline);
