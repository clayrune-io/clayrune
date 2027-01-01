import { draftId, hasFiles } from './agent-timeline-box.js';
import { newFeed } from './agent-timeline-feed.js';
import { listThreads } from './agent-timeline-cards.js';
import { TimelinePane } from './agent-timeline-thread.js';
import { nameRailThreads } from './rail-threads.js';

const preference = 'mc_conversation_view';
const recent = 'mc_timeline_seen:';
const visits = new Map();
const active = new Map();
const mobile = () => window.innerWidth <= 960;

// Projects where the user opened something the timeline does not show (a new
// chat, an exact run). A wide window keeps that instead of the default agent.
const plain = new Set();

export const timelineEnabled = () => localStorage.getItem(preference) === 'timeline'
  && !document.documentElement.classList.contains('mc-popout');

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
  plain.clear();
  if (!timelineEnabled()) for (const project of active.keys()) closeTimeline(project);
  window.refreshModal?.();
  window.dispatchEvent(new Event('clayrune:conversation-view'));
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

const allowed = (project, agent) => timelineEnabled() && agent && agent !== 'unnamed:'
  && project !== '_incognito';

// The feed leaves automatic runs out unless one is asked for by name.
const runOf = focus => focus?.session || focus?.native_id || '';

function mount(project, agent, name, openChat, focus) {
  const key = JSON.stringify([project, agent]);
  closeTimeline(project);
  plain.delete(project);
  const state = visits.get(key) || {
    key, project, agent, main: newFeed(), threads: new Map(), topics: [], cards: [], mainId: '', run: '',
  };
  Object.assign(state, {
    name: name || 'Agent', openChat, detail: '', work: false, focus, run: runOf(focus),
    threshold: Number(localStorage.getItem(recent + key)) || 0,
  });
  state.main.reading = null;
  visits.set(key, state);
  active.set(project, key);
  return state;
}

// `focus` ({ session, native_id, live }) is the chat behind a clicked list row.
// `liveRun()` names the chat to show when the feed has none of this person's own.
export function openTimeline(project, agent, name, openChat, focus = null, liveRun = null) {
  if (!allowed(project, agent)) return false;
  if (active.get(project) === JSON.stringify([project, agent])) {
    if (mobile()) return true;
    const state = current(project);
    if (state.work) window.clearTimelineWorkView?.(project);
    Object.assign(state, { work: false, detail: '', focus, run: runOf(focus) });
    focusChat(state, false);
  } else {
    const state = mount(project, agent, name, openChat, focus);
    window.mcPushConvHistory?.();
    if (history.state?.mc === 'conv') navHistory(state, 'replaceState', 0);
    focusChat(state, false);
  }
  current(project).liveRun = focus ? null : liveRun;
  refresh(project);
  return true;
}

// Called while the panel renders on a wide window, so it must not refresh.
export function openDefaultTimeline(project, pick) {
  if (active.has(project) || plain.has(project) || !allowed(project, 'default')) return;
  const person = pick();
  if (person && allowed(project, person.agent)) mount(project, person.agent, person.name, person.openChat, null);
}

// The first render can come before the agent's chosen name has loaded.
export function renameTimeline(project, name) {
  const state = current(project);
  if (state && name) state.name = name;
}

// The chat asked for by name in the open timeline.
export const timelineRun = project => current(project)?.run || '';

export function showPlainChat(project) {
  if (mobile() || !timelineEnabled()) return;
  closeTimeline(project);
  plain.add(project);
}
window.showPlainChat = showPlainChat;

// Show the clicked chat: its thread, an automatic run, Main itself, or the exact
// chat when the timeline cannot show it. Topics kept from an earlier visit can
// miss a new chat, so only a feed that was asked for it may decide that.
function focusChat(state, fresh) {
  const { focus } = state;
  if (!focus) return false;
  const topic = state.topics.find(topic => (focus.session && topic.session === focus.session)
    || (focus.native_id && topic.native_id === focus.native_id));
  if (!topic && !fresh) return false;
  state.focus = null;
  state.detail = topic && topic.id !== state.mainId ? topic.id : '';
  if (!topic) {
    state.work = true;
    state.openChat(focus);
  }
  return true;
}

export function closeTimeline(project) {
  const state = current(project);
  if (!state) return;
  remember(state);
  active.delete(project);
}

export function resetTimeline(project) {
  closeTimeline(project);
  plain.delete(project);
}

// A practice replay reuses fixture session IDs but starts with an empty feed.
export function forgetTimeline(project) {
  resetTimeline(project);
  for (const [key, state] of visits) {
    if (state.project !== project) continue;
    visits.delete(key);
    localStorage.removeItem(recent + key);
  }
}

window.isTimelineOpen = project => active.has(project);
// The agent whose timeline is on screen; '' while an exact chat is.
export const timelineAgent = project => {
  const state = timelineEnabled() && current(project);
  return state && !state.work ? state.agent : '';
};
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
  return timelineAgent(project)
    ? `<mc-agent-timeline data-key="${esc(active.get(project))}"></mc-agent-timeline>` : '';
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
    return { main, open: sid => this.navigate(sid), changed: () => this.loaded(main),
      sent: result => this.sent(main, result) };
  }

  // Asked until a run is found, which can be after the person was opened. Then not
  // again in this visit, so leaving the run for an empty Main stays possible.
  openOnlyRun() {
    const { state } = this;
    if (!state.liveRun || state.mainId || state.topics.length || state.detail || state.work) return false;
    if (state.main.draft?.trim() || state.main.sending || hasFiles(draftId(state, state.main, true))) return false;
    const run = state.liveRun();
    if (!run) return false;
    Object.assign(state, { liveRun: null, focus: run, run: runOf(run) });
    return true;
  }

  loaded(main) {
    if (main && this.openOnlyRun()) return this.main.reload();
    if (!main || !focusChat(this.state, this.state.fedRun === this.state.run)) this.paint();
    else if (this.state.work) refresh(this.state.project);
    else this.showDetail();
  }

  paint() {
    this.main.paint();
    this.thread?.paint();
    if (this.directory) listThreads(this.directory, this.state);
    this.markRow();
  }

  // The list beside a wide timeline highlights the chat being read.
  markRow() {
    const { state } = this;
    nameRailThreads(state, this.closest('.agent-3pane')?.querySelector('.agent-rail-list'));
    const rows = [...this.closest('.agent-3pane')?.querySelectorAll('.agent-rail-list .conv-row:not(.channel-row)') || []];
    const topic = state.topics.find(topic => topic.id === (state.threads.get(state.detail)?.sid || state.mainId));
    const shown = topic && (rows.find(row => row.dataset.csid && row.dataset.csid === topic.native_id)
      || rows.find(row => row.dataset.mcsid && row.dataset.mcsid === topic.session));
    for (const row of rows) row.classList.toggle('active', row === shown);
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

  sent(main, { session, fresh, message, at, dispatch }) {
    const { state } = this;
    if (main && dispatch) state.mainId = session;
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
