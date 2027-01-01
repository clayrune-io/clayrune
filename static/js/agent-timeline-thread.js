import { draftId } from './agent-timeline-box.js';
import { composerHTML, TimelineComposer } from './agent-timeline-composer.js';
import { FeedView, loadFeed, messageHTML } from './agent-timeline-feed.js';
import { mountSplitSend } from './split-send.js';

function panelHTML(state, view, main, topic) {
  const title = main ? state.name : topic?.title || 'New thread';
  const placeholder = main ? `Message ${state.name}` : 'Reply in this thread';
  return `<section class="timeline-pane ${main ? 'timeline-main' : 'timeline-side'}" ${main ? 'aria-label="Main chat"' : 'aria-label="Thread"'}>
    <header class="timeline-header">
      <button type="button" class="timeline-back" data-back aria-label="${main ? 'Back to chats' : 'Back to Main'}">
        <span aria-hidden="true">‹</span>${main ? '' : '<span aria-hidden="true">×</span>'}</button>
      <div class="timeline-heading"><strong data-pane-title dir="auto">${esc(title)}</strong>
        ${main ? '<button type="button" data-waiting hidden></button>' : '<span data-pane-kind></span>'}</div>
      <div class="timeline-header-actions">
        <button type="button" data-work>Show work</button>
        ${main ? '<button type="button" data-directory>Threads</button><button type="button" data-new>New thread</button>' : ''}
      </div>
    </header>
    <section class="timeline-scroll" aria-label="${main ? 'Main messages and thread cards' : 'Thread messages'}" tabindex="0">
      <div class="timeline-messages" data-messages></div>
    </section>
    <p class="timeline-load-error" data-load-error role="status" hidden></p>
    ${composerHTML(draftId(state, view, main), placeholder)}
  </section>`;
}

export class TimelinePane {
  constructor(host, state, view, { main, open, sent, changed }) {
    this.state = state;
    this.view = view;
    this.main = main;
    this.open = open;
    this.changed = changed;
    host.insertAdjacentHTML('beforeend', panelHTML(state, view, main, this.topic));
    this.node = host.lastElementChild;
    this.feed = new FeedView(this.node.querySelector('.timeline-scroll'), view, state);
    this.composer = new TimelineComposer(this.node.querySelector('form'), state, view, { main, sent });
  }

  get topic() {
    const sid = this.main ? this.state.mainId : this.view.sid;
    return this.state.topics.find(topic => topic.id === sid);
  }

  async load(older = false) {
    if (this.abort || (!this.main && !this.view.sid) || (older && !this.view.cursor)) return;
    const abort = this.abort = new AbortController();
    const error = this.node.querySelector('[data-load-error]');
    try {
      await loadFeed(this.state, this.view, abort.signal, { main: this.main, older });
      if (!abort.signal.aborted && this.node.isConnected) {
        error.hidden = true;
        this.changed();
      }
    } catch (failure) {
      if (!abort.signal.aborted && this.node.isConnected) {
        error.textContent = failure.message;
        error.hidden = false;
      }
    } finally {
      if (this.abort === abort) this.abort = null;
    }
  }

  reload() {
    this.abort?.abort();
    this.abort = null;
    void this.load();
  }

  paint() {
    const { state, view } = this;
    const topic = this.topic;
    this.node.querySelector('[data-work]').hidden = !topic;
    if (this.main) {
      if (this.node.getClientRects().length) view.lastSeen = view.items.at(-1)?.time || view.lastSeen;
      const waiting = state.cards.filter(card => card.waiting).length;
      const line = this.node.querySelector('[data-waiting]');
      line.hidden = !waiting;
      line.textContent = `${waiting} ${waiting === 1 ? 'thread' : 'threads'} waiting for you`;
    } else {
      this.node.querySelector('[data-pane-title]').textContent = topic?.title || (view.sid ? 'Thread' : 'New thread');
      this.node.querySelector('[data-pane-kind]').textContent = `${topic?.run ? 'Automatic run by' : 'Thread with'} ${state.name}`;
    }
    this.feed.paint({ main: this.main, threshold: this.main ? state.threshold : 0,
      working: topic?.working && !topic.waiting,
      step: topic?.step || '',
      note: topic?.note || '',
      empty: this.main ? 'Send a message to start Main.' : view.sid ? 'No messages in this thread.' : 'Send a message to start this thread.',
    });
    if (this.main && state.mainId && (topic?.working || this.splitSession === state.mainId)) {
      this.mountWaiting(state.mainId);
    }
    this.composer.paint();
  }

  mountWaiting(sid) {
    this.splitSession = sid;
    mountSplitSend(this.state.project, sid, this.feed.messages, text => {
      this.feed.messages.insertAdjacentHTML('beforeend', messageHTML({
        session: sid, id: `waiting:${this.feed.messages.childElementCount}`, who: 'human', text,
        time: Date.now() / 1000, delivery: 'Waiting for its turn',
      }));
      this.feed.place();
    }, {
      moveLabel: 'Move to its own thread',
      open: this.open,
      changed: record => {
        // The moved message is now a thread card, so Main drops its own copy.
        if (record.phase === 'moved') {
          this.view.pending = this.view.pending.filter(item => item.waiting_message_id !== record.id);
        }
        this.reload();
      },
      hideParent: true,
      hideMoved: true,
      includeWaitingText: true,
    });
  }

  disconnect() {
    this.abort?.abort();
    this.feed.disconnect();
    this.node.remove();
  }
}
