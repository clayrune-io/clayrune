import { reconcilePending } from './agent-timeline-feed.js';

const growsWithText = CSS.supports('field-sizing', 'content');
const composers = new WeakMap();
let echoId = 0;
export const timelineComposerFor = textarea => composers.get(textarea);

export function composerHTML(placeholder) {
  return `<form class="timeline-composer"><div class="timeline-input">
    <textarea rows="1" aria-label="${esc(placeholder)}" placeholder="${esc(placeholder)}"></textarea>
    <button type="submit" aria-label="Send message">↑</button>
  </div><p data-send-error role="status" hidden></p></form>`;
}

export class TimelineComposer {
  constructor(form, state, view, { main, sent }) {
    this.form = form;
    this.input = form.querySelector('textarea');
    this.state = state;
    this.view = view;
    this.main = main;
    this.sent = sent;
    const draftKey = main ? 'main' : view.sid || 'new';
    this.input.id = `timeline-draft-${encodeURIComponent(JSON.stringify([state.project, state.agent, draftKey]))}`;
    this.input.dataset.project = state.project;
    this.input.value = view.draft || '';
    composers.set(this.input, this);
    this.input.addEventListener('input', () => {
      if (main && !view.draft?.trim()) view.expected = state.mainId;
      view.draft = this.input.value;
      this.paint();
    });
    this.input.addEventListener('keydown', event => {
      if (event.key !== 'Enter' || event.isComposing || event.shiftKey) return;
      if (event.ctrlKey || event.metaKey || (localStorage.getItem('enter_mode') || 'enter') === 'enter') {
        event.preventDefault();
        form.requestSubmit();
      }
    });
    form.addEventListener('submit', event => {
      event.preventDefault();
      void this.send();
    });
    this.paint();
  }

  get topic() {
    const id = this.main ? this.state.mainId : this.view.sid;
    return this.state.topics.find(topic => topic.id === id);
  }

  get available() {
    return this.main ? this.view.loaded : !this.view.sid || !!this.topic;
  }

  paint() {
    const { form, input, view } = this;
    form.querySelector('[type="submit"]').disabled = !this.available || !view.draft?.trim() || !!view.sending;
    input.readOnly = !!view.sending;
    if (!growsWithText) {
      input.style.height = 'auto';
      input.style.height = `${input.scrollHeight + 2}px`;
    }
    const error = form.querySelector('[data-send-error]');
    error.textContent = view.sendError || '';
    error.hidden = !view.sendError;
  }

  async send(quickReply = '') {
    const { state, view, main } = this;
    const message = (quickReply || view.draft || '').trim();
    if (!this.available || !message || view.sending) return;
    const topic = this.topic;
    const fresh = !main && !view.sid;
    const dispatch = main || fresh;
    const body = dispatch
      ? { task: message, character: state.agent, source: 'ui', conversation: main ? 'main' : 'thread' }
      : { message, session_id: topic.session, require_existing: true, send_mode: 'queue' };
    if (main) body.main_id = quickReply ? state.mainId : view.expected ?? state.mainId;
    if (!dispatch && topic.provider === 'codex' && topic.native_id === topic.session) {
      Object.assign(body, { provider: topic.provider, provider_session_id: topic.native_id });
    }
    view.sending = true;
    view.sendError = '';
    this.paint();
    try {
      const at = Date.now() / 1000;
      const url = `${window.API_BASE || ''}/api/project/${encodeURIComponent(state.project)}/agent/${dispatch ? 'dispatch' : 'send'}`;
      const res = await fetch(url, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok || data.delivered === false || (!data.ok && !data.queued)) {
        if (main && res.status === 409) view.expected = state.mainId;
        throw new Error(data.error || 'This conversation could not accept the message.');
      }
      const session = data.session_id || topic?.session;
      view.pending.push({
        id: `pending:${++echoId}`, session, topic_id: session,
        text: message.replace(/\r\n/g, '\n'), time: data.timeline_send_at ?? at, who: 'human',
        timeline_send_at: data.timeline_send_at,
        waiting_message_id: data.waiting_message_id,
        delivery: data.queued || data.route === 'queue' ? 'Waiting for its turn' : 'Sent',
      });
      reconcilePending(view);
      if (!quickReply) {
        view.draft = '';
        view.expected = undefined;
        delete textareaValues[this.input.id];
      }
      view.reading = null;
      view.sending = false;
      this.sent({ session, fresh, message, at });
    } catch (error) {
      view.sendError = error.message;
    } finally {
      view.sending = false;
      const mounted = document.getElementById(this.input.id);
      if (mounted) {
        mounted.value = view.draft || '';
        timelineComposerFor(mounted)?.paint();
      }
    }
  }
}
