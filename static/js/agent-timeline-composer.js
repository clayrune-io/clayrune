import { boxHTML, hasFiles, paintBox, withFiles } from './agent-timeline-box.js';
import { reconcilePending } from './agent-timeline-feed.js';
import { mountRunControls, runControlsHTML } from './agent-timeline-run-controls.js';
import { canSendFollowup, interrupt, postFollowup } from './send-intent.js';

const growsWithText = CSS.supports('field-sizing', 'content');
const composers = new WeakMap();
let echoId = 0;
export const timelineComposerFor = textarea => composers.get(textarea);

export function composerHTML(id, placeholder) {
  return `<form class="timeline-composer">${runControlsHTML}${boxHTML(id, placeholder)}
    <p data-send-error role="status" hidden></p></form>`;
}

export class TimelineComposer {
  constructor(form, state, view, { main, sent }) {
    this.form = form;
    this.input = form.querySelector('textarea');
    this.state = state;
    this.view = view;
    this.main = main;
    this.sent = sent;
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
    this.paintRunControls = mountRunControls(this);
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
    form.querySelector('[type="submit"]').disabled =
      !this.available || !(view.draft?.trim() || hasFiles(input.id)) || !!view.sending;
    paintBox(form, input.id);
    this.paintRunControls();
    input.readOnly = !!view.sending;
    if (!growsWithText) {
      input.style.height = 'auto';
      input.style.height = `${input.scrollHeight + 2}px`;
    }
    const error = form.querySelector('[data-send-error]');
    error.textContent = view.sendError || '';
    error.hidden = !view.sendError;
  }

  async send(quickReply = '', mode) {
    const { state, view, main, input } = this;
    const message = (quickReply || view.draft || '').trim();
    const attach = !quickReply && hasFiles(input.id);
    if (!this.available || view.sending) return;
    if (!(message || attach)) {
      if (mode === interrupt) input.focus();
      return;
    }
    const topic = this.topic;
    const interrupting = mode === interrupt;
    if (interrupting) {
      if (!topic?.working || !topic.session || !canSendFollowup(agentStatusCache[topic.session])) return;
      if (main && view.expected !== undefined && view.expected !== state.mainId) {
        view.sendError = 'Main changed while you were writing. Check the conversation before sending again.';
        view.expected = state.mainId;
        this.paint();
        return;
      }
    }
    const fresh = !main && !view.sid;
    const dispatch = (main || fresh) && !interrupting;
    const body = dispatch
      ? { character: state.agent, source: 'ui', conversation: main ? 'main' : 'thread' }
      : { session_id: topic.session, require_existing: true };
    if (main && dispatch) body.main_id = quickReply ? state.mainId : view.expected ?? state.mainId;
    if (!dispatch && !interrupting) body.send_mode = 'queue';
    if (interrupting && window.innerWidth <= 960) body.client = 'mobile';
    if (!dispatch && topic.provider === 'codex' && topic.native_id === topic.session) {
      Object.assign(body, { provider: topic.provider, provider_session_id: topic.native_id });
    }
    view.sending = true;
    view.sendError = '';
    this.paint();
    let files;
    try {
      if (attach) files = await withFiles(input.id, message);
      const text = files?.text ?? message;
      body[dispatch ? 'task' : 'message'] = text;
      if (!quickReply && message) body.typed = window.mcTyped?.take(input);
      const at = Date.now() / 1000;
      const res = dispatch
        ? await fetch(`${window.API_BASE || ''}/api/project/${encodeURIComponent(state.project)}/agent/dispatch`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        })
        : await postFollowup(state.project, body, { mode });
      const data = await res.json();
      if (!res.ok || data.delivered === false || (!data.ok && !data.queued)) {
        if (main && res.status === 409) view.expected = state.mainId;
        throw new Error(data.error || 'This conversation could not accept the message.');
      }
      const session = data.session_id || topic?.session;
      view.pending.push({
        id: `pending:${++echoId}`, session, topic_id: session,
        text: text.replace(/\r\n/g, '\n'), time: data.timeline_send_at ?? at, who: 'human',
        timeline_send_at: data.timeline_send_at,
        waiting_message_id: data.waiting_message_id,
        delivery: data.queued || data.route === 'queue' ? 'Waiting for its turn' : 'Sent',
      });
      reconcilePending(view);
      if (!quickReply) {
        view.draft = '';
        view.expected = undefined;
        delete textareaValues[input.id];
      }
      files?.done();
      files = undefined;
      view.reading = null;
      view.sending = false;
      this.sent({ session, fresh, message, at, dispatch });
    } catch (error) {
      view.sendError = error.message;
      files?.back();
    } finally {
      view.sending = false;
      const mounted = document.getElementById(input.id);
      if (mounted) {
        mounted.value = view.draft || '';
        timelineComposerFor(mounted)?.paint();
      }
    }
  }
}
