import { connectGemini } from './voice-gemini.js';

const PROJECT = 'voice_test';
const ENGINES = { gemini: connectGemini };
const NOTICE = 'Google may use free-tier audio and responses to improve its products. Use synthetic test content only.';
let call;
let status = '';

function api(path, body, keepalive = false) {
  return fetch(`${window.API_BASE || ''}/api/project/${PROJECT}/voice${path}`, {
    method: 'POST', keepalive,
    ...(body === undefined ? {} : {
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    }),
  }).then(async response => {
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `Voice Test request failed (${response.status}).`);
    return data;
  });
}

export function voiceChatHTML(projectId, sessionId, desktop) {
  if (!desktop || window.Capacitor?.isNativePlatform?.() || projectId !== PROJECT
      || !/^[A-Za-z0-9_-]{1,128}$/.test(sessionId)) return '';
  return `<clayrune-voice-chat data-session="${sessionId}"></clayrune-voice-chat>`;
}

function show(message) {
  status = message;
  for (const panel of document.querySelectorAll('clayrune-voice-chat')) panel.renderStatus();
}

function saveTurn(active, role, text) {
  const event = { id: crypto.randomUUID(), role, text };
  active.saving = active.saving.then(async () => {
    await api(`/call/${active.id}/transcript`, event, true);
    for (const panel of document.querySelectorAll('clayrune-voice-chat')) {
      if (panel.dataset.session === active.sid && !panel.history.hidden) void panel.loadHistory();
    }
  }).catch(error => show(`Voice transcript could not be saved. ${error.message}`));
}

async function stop(active, message = 'Voice call ended.') {
  if (active.ending) return;
  active.ending = true;
  clearTimeout(active.poll);
  clearTimeout(active.expiry);
  active.engine?.close();
  active.stream?.getTracks().forEach(track => track.stop());
  if (active.context.state !== 'closed') {
    void active.context.close().catch(() => show('Voice audio could not close cleanly.'));
  }
  if (call === active) {
    call = undefined;
    show(message);
  }
  await active.saving;
  if (active.id) {
    await api(`/call/${active.id}/stop`, {}, true).catch(error => show(error.message));
    active.id = '';
  }
}

async function getUpdates(active) {
  if (active.ending) return;
  try {
    const update = await api(`/call/${active.id}/updates`, {});
    if (active.ending) return;
    if (!update.kind) return;
    if (update.kind !== 'progress') {
      active.engine.update(update);
      window.fetchAgentStatus?.(PROJECT);
      return;
    }
    if (active.steps !== update.steps) {
      active.steps = update.steps;
      active.engine.update(update);
    }
  } catch (error) {
    if (!active.ending) await stop(active, error.message);
  } finally {
    if (!active.ending) active.poll = setTimeout(() => void getUpdates(active), 1500);
  }
}

async function start(sid) {
  if (call) {
    if (call.sid === sid) await stop(call);
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext) {
    show('Talk needs a desktop browser on localhost or HTTPS.');
    return;
  }
  const active = { sid, context: new AudioContext(), saving: Promise.resolve() };
  call = active;
  show('Connecting…');
  try {
    await active.context.resume();
    active.stream = await navigator.mediaDevices.getUserMedia({ audio: {
      echoCancellation: true, noiseSuppression: true, channelCount: 1,
    } });
    if (active.ending) {
      active.stream.getTracks().forEach(track => track.stop());
      return;
    }
    const session = await api('/session', { session_id: sid });
    active.id = session.call_id;
    if (active.ending) {
      await api(`/call/${active.id}/stop`, {}, true);
      return;
    }
    active.engine = await ENGINES[session.engine](session, active.context, active.stream, {
      closed: message => { void stop(active, message); },
      transcript: (role, text) => saveTurn(active, role, text),
      relay: async tool => {
        if (active.ending) return { error: 'The call ended.' };
        try {
          const result = await api(`/call/${active.id}/relay`, { call_id: tool.id, message: tool.args?.message });
          window.fetchAgentStatus?.(PROJECT);
          active.steps = 0;
          return result;
        } catch (error) {
          show(error.message);
          return { error: error.message };
        }
      },
    });
    if (active.ending) {
      active.engine.close();
      return;
    }
    show('Listening');
    active.poll = setTimeout(() => void getUpdates(active), 1000);
    active.expiry = setTimeout(() => void stop(active, 'The 15-minute voice test ended.'), 14 * 60 * 1000 + 45000);
  } catch (error) {
    await stop(active, error.name === 'NotAllowedError' ? 'Microphone access was denied.' : error.message);
  }
}

class VoiceChat extends HTMLElement {
  connectedCallback() {
    if (this.childElementCount) return;
    this.innerHTML = `<details><summary>Voice Test</summary>
      <div>${NOTICE}</div>
      <div data-voice-controls hidden>
        <label data-tier><input type="checkbox"> I verified the Google project for this key is on the Free Tier.</label>
        <button type="button" class="btn-popout" data-setting disabled>Enable Talk</button>
        <button type="button" class="btn-popout" data-talk hidden>Talk</button>
        <button type="button" class="btn-popout" data-history>Voice transcript</button>
      </div>
      <div role="status" data-status></div>
      <ol data-turns hidden style="max-height:12rem;overflow:auto"></ol>
    </details>`;
    this.controls = this.querySelector('[data-voice-controls]');
    this.setting = this.querySelector('[data-setting]');
    this.talk = this.querySelector('[data-talk]');
    this.history = this.querySelector('[data-turns]');
    this.checkbox = this.querySelector('input');
    const details = this.querySelector('details');
    details.open = call?.sid === this.dataset.session;
    details.addEventListener('toggle', () => { if (details.open) void this.refresh(); });
    this.checkbox.addEventListener('change', () => this.renderStatus());
    this.setting.addEventListener('click', () => void this.toggleSetting());
    this.talk.addEventListener('click', () => void start(this.dataset.session));
    this.querySelector('[data-history]').addEventListener('click', () => {
      this.history.hidden = !this.history.hidden;
      if (!this.history.hidden) void this.loadHistory();
    });
    this.renderStatus();
  }

  disconnectedCallback() {
    const active = call;
    if (active?.sid !== this.dataset.session) return;
    queueMicrotask(() => {
      const visible = [...document.querySelectorAll('clayrune-voice-chat')]
        .some(panel => panel.dataset.session === active.sid && panel.getClientRects().length);
      if (!visible) void stop(active);
    });
  }

  async refresh() {
    try {
      const config = await api('/settings');
      this.controls.hidden = !config.eligible;
      this.enabled = config.enabled;
      this.renderStatus();
    } catch (error) {
      show(error.message);
    }
  }

  async toggleSetting() {
    this.setting.disabled = true;
    try {
      const enabled = !this.enabled;
      if (!enabled && call) await stop(call);
      await api('/settings', { enabled, free_tier_confirmed: this.checkbox.checked });
      this.enabled = enabled;
      show(enabled ? 'Talk enabled for Voice Test.' : 'Talk disabled.');
    } catch (error) {
      show(error.message);
    }
  }

  renderStatus() {
    if (!this.talk) return;
    this.talk.hidden = !this.enabled;
    this.talk.disabled = Boolean(call && call.sid !== this.dataset.session);
    this.talk.textContent = call?.sid === this.dataset.session ? 'End call' : 'Talk';
    this.setting.textContent = this.enabled ? 'Disable Talk' : 'Enable Talk';
    this.setting.disabled = !this.enabled && !this.checkbox.checked;
    this.querySelector('[data-tier]').hidden = Boolean(this.enabled);
    this.querySelector('[data-status]').textContent = status;
  }

  async loadHistory() {
    try {
      const { turns } = await api(`/history/${this.dataset.session}`, {});
      this.history.replaceChildren(...turns.map(turn => {
        const line = document.createElement('li');
        const labels = { speaker: 'You', voice: 'Voice', relay: 'Sent to agent' };
        line.textContent = `${labels[turn.role]}: ${turn.text}`;
        return line;
      }));
    } catch (error) {
      show(error.message);
    }
  }
}

customElements.define('clayrune-voice-chat', VoiceChat);
window.addEventListener('pagehide', () => { if (call) void stop(call); });
