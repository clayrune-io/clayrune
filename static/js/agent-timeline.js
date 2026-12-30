import { newFeed } from './agent-timeline-feed.js';
import { listThreads } from './agent-timeline-cards.js';
import { TimelinePane } from './agent-timeline-thread.js';

const preference = 'mc_conversation_view';
const recent = 'mc_timeline_seen:';
const visits = new Map();
const active = new Map();
const mobile = () => window.innerWidth <= 960;

export const timelineEnabled = () => localStorage.getItem(preference) === 'timeline';

export function timelineSettingHTML() {
  return `<div class="settings-row">
    <label class="settings-label" for="mc-conversation-view">Conversation view</label>
    <select id="mc-conversation-view" class="settings-select" onchange="setConversationView(this.value)">
      <option value="classic" ${timelineEnabled() ? '' : 'selected'}>Classic</option>
      <option value="timeline" ${timelineEnabled() ? 'selected' : ''}>Main chat and threads</option>
    </select>
  </div>`;
}

function refresh(project) {
  if (typeof window.refreshModalById === 'function') window.refreshModalById(project);
  else window.refreshModal?.();
}

window.setConversationView = value => {
  localStorage.setItem(preference, value === 'timeline' ? 'timeline' : 'classic');
  if (!timelineEnabled()) for (const project of active.keys()) closeTimeline(project);
  window.refreshModal?.();
};

function current(project) {
  return visits.get(active.get(project));
}

function remember(state) {
  if (state.main.lastSeen) localStorage.setItem(recent + state.key, String(state.main.lastSeen));
}

function navHistory(state, method, depth) {
  if (!mobile()) return;
  history[method]({ ...history.state, hybrid: { key: state.key, detail: state.detail, work: state.work, depth } }, '');
}

export function openTimeline(project, agent, name, openChat) {
  if (!timelineEnabled() || !agent || agent === 'unnamed:') return false;
  const key = JSON.stringify([project, agent]);
  if (active.get(project) === key) return true;
  closeTimeline(project);
  const state = visits.get(key) || {
    key, project, agent, main: newFeed(), threads: new Map(), topics: [], cards: [], mainId: '',
  };
  Object.assign(state, {
    name: name || 'Agent', openChat, detail: '', work: false,
    threshold: Number(localStorage.getItem(recent + key)) || 0,
  });
  state.main.reading = null;
  visits.set(key, state);
  active.set(project, key);
  window.mcPushConvHistory?.();
  if (history.state?.mc === 'conv') navHistory(state, 'replaceState', 0);
  refresh(project);
  return true;
}

export function closeTimeline(project) {
  const state = current(project);
  if (!state) return;
  remember(state);
  active.delete(project);
}

window.isTimelineOpen = project => active.has(project);
window.timelineWorkOpen = project => !!current(project)?.work;

window.restoreTimelineHistory = () => {
  const nav = history.state?.hybrid;
  if (!nav || !timelineEnabled()) return false;
  const state = visits.get(nav.key);
  if (!state || active.get(state.project) !== nav.key || !openModals.has(state.project)) return false;
  if (nav.work) return false;
  if (state.work) window.clearTimelineWorkView?.(state.project);
  state.detail = nav.detail;
  state.work = false;
  refresh(state.project);
  return true;
};

window.backFromTimelineWork = project => {
  const state = current(project);
  if (!state?.work) return false;
  if (mobile() && history.state?.hybrid?.work) history.back();
  else {
    window.clearTimelineWorkView?.(project);
    state.work = false;
    refresh(project);
  }
  return true;
};

export function timelinePanelHTML(project) {
  const state = timelineEnabled() && current(project);
  return state && !state.work
    ? `<div class="agent-panel agent-timeline-panel"><mc-agent-timeline data-key="${esc(state.key)}"></mc-agent-timeline></div>` : '';
}

class AgentTimeline extends HTMLElement {
  connectedCallback() {
    this.state = visits.get(this.dataset.key);
    if (!this.state) return;
    this.addEventListener('click', this.clickTimeline);
    this.main = new TimelinePane(this, this.state, this.state.main, this.options(true));
    this.showDetail();
    void this.main.load();
    this.interval = setInterval(() => {
      if (!document.hidden && this.getClientRects().length) {
        void this.main.load();
        void this.thread?.load();
      } else remember(this.state);
    }, 2500);
  }

  disconnectedCallback() {
    clearInterval(this.interval);
    this.removeEventListener('click', this.clickTimeline);
    this.main?.disconnect();
    this.thread?.disconnect();
    this.directory?.remove();
    if (this.state) remember(this.state);
  }

  options(main) {
    return { main, open: sid => this.navigate(sid), changed: () => this.paint(),
      sent: result => this.sent(main, result) };
  }

  paint() {
    this.main.paint();
    this.thread?.paint();
    if (this.directory) listThreads(this.directory, this.state);
  }

  showDetail() {
    const { state } = this;
    this.thread?.disconnect();
    this.directory?.remove();
    this.thread = this.directory = null;
    this.classList.toggle('has-detail', !!state.detail);
    if (state.detail === 'directory') {
      this.insertAdjacentHTML('beforeend', `<section class="timeline-pane timeline-side timeline-directory" aria-label="Threads">
        <header class="timeline-header"><button type="button" class="timeline-back" data-back aria-label="Back to Main">‹</button><strong>Threads</strong></header>
        <input type="search" aria-label="Filter threads by name" placeholder="Find a thread">
        <div class="timeline-scroll" data-thread-list></div></section>`);
      this.directory = this.lastElementChild;
      this.directory.querySelector('input').addEventListener('input', () => listThreads(this.directory, state));
    } else if (state.detail) {
      let view = state.threads.get(state.detail);
      if (!view) {
        view = { ...newFeed(), sid: state.detail === 'new' ? '' : state.detail };
        state.threads.set(state.detail, view);
      }
      this.thread = new TimelinePane(this, state, view, this.options(false));
      void this.thread.load();
    }
    this.paint();
  }

  navigate(detail) {
    const { state } = this;
    if (!detail || detail === state.detail) return;
    const method = state.detail && history.state?.hybrid?.depth ? 'replaceState' : 'pushState';
    state.detail = detail;
    if (mobile() && history.state?.mc === 'conv') navHistory(state, method, 1);
    this.showDetail();
  }

  back(fromMain) {
    const { state } = this;
    if (fromMain) {
      if (mobile()) window.mcBackFromConv(state.project);
      else window.backToConvList(state.project);
    } else if (mobile() && history.state?.hybrid?.depth) history.back();
    else {
      state.detail = '';
      this.showDetail();
    }
  }

  showWork(sid) {
    const { state } = this;
    const topic = state.topics.find(topic => topic.id === sid);
    if (!topic) return;
    state.work = true;
    if (mobile() && history.state?.mc === 'conv') navHistory(state, 'pushState', state.detail ? 2 : 1);
    state.openChat(topic);
    refresh(state.project);
  }

  sent(main, { session, fresh, message, at }) {
    const { state } = this;
    if (main) state.mainId = session;
    if (fresh) {
      const view = state.threads.get('new');
      view.sid = session;
      state.threads.set(session, view);
      state.threads.delete('new');
      const title = message.trim().replace(/\s+/g, ' ').slice(0, 60) || 'New thread';
      const topic = { id: session, session, title, time: at, working: true, waiting: false, live: true, native_id: '' };
      state.topics.push(topic);
      const card = { ...topic, id: `thread:${session}`, kind: 'thread', topic_id: session, message_count: 1,
        latest_line: title, who: 'human' };
      state.cards.unshift(card);
      state.main.items.push(card);
      if (state.detail === 'new') {
        state.detail = session;
        if (history.state?.hybrid?.depth === 1) navHistory(state, 'replaceState', 1);
      }
    }
    const mounted = [...document.querySelectorAll('mc-agent-timeline')].find(el => el.state === state);
    if (!mounted) return;
    if (fresh && state.detail === session) mounted.showDetail();
    else mounted.paint();
    mounted.main.reload();
    if (!fresh) mounted.thread?.reload();
  }

  clickTimeline = event => {
    const button = event.target.closest('button');
    if (!button || !this.contains(button)) return;
    const main = !!button.closest('.timeline-main');
    if (button.hasAttribute('data-back')) this.back(main);
    else if (button.hasAttribute('data-new')) this.navigate('new');
    else if (button.hasAttribute('data-directory')) this.navigate('directory');
    else if (button.dataset.thread) this.navigate(button.dataset.thread);
    else if (button.dataset.open) this.showWork(button.dataset.open);
    else if (button.hasAttribute('data-work')) this.showWork(main ? this.state.mainId : this.state.detail);
    else if (button.hasAttribute('data-older')) void (main ? this.main : this.thread)?.load(true);
    else if (button.hasAttribute('data-waiting')) this.navigate(this.state.cards.find(card => card.waiting)?.topic_id);
  };
}

customElements.define('mc-agent-timeline', AgentTimeline);
