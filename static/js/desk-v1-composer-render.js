import { ask as askAgent } from './desk-v1-post-fill.js';
import { ensureSubject } from './desk-v1-composer-subject.js';

const slots = new WeakMap();
const store = () => window.DeskV1Store;
const api = (...args) => store().api(...args);
const esc = (value) => window.esc(String(value ?? ''));
const words = { image: 'picture', video: 'video' };
const terminal = ['ready', 'failed', 'held'];

function remembered(draft) {
  try {
    return JSON.parse(sessionStorage.getItem(`desk-post-render:${draft.id}`)) || {};
  } catch (error) {
    console.warn('Could not restore the post render', error);
    return {};
  }
}

function remember(draft, panel) {
  const { kind, itemId, jobId } = panel;
  try { sessionStorage.setItem(`desk-post-render:${draft.id}`, JSON.stringify({ kind, itemId, jobId })); }
  catch (error) { console.warn('Could not remember the post render', error); }
}

function openStudio(asset, draft) {
  const studio = store().state().studio ||= {};
  const items = studio.items ||= [];
  if (!items.some((item) => item.id === asset.studioItem)) {
    items.unshift({ id: asset.studioItem, kind: asset.kind, title: asset.title, src: asset.src, path: asset.path,
      status: asset.kind === 'video' ? 'draft' : 'saved' });
  }
  window.deskV1Nav('studio-create', { itemId: asset.studioItem, projectId: draft.fam?.projectId || draft.projectId });
}

export function mountRender(root, draft, media, updateMedia) {
  const section = document.createElement('section');
  section.className = 'desk-v1-composer-render';
  section.innerHTML = `<div data-composer-render-asks></div>
    <form data-composer-render-brief hidden><label>Describe the media<textarea rows="3" maxlength="2000"></textarea></label>
      <button class="btn-secondary" type="submit">Show price</button></form>
    <div role="status" data-composer-render-status hidden></div><div data-composer-render-engine></div>
    <div data-composer-render-results></div>`;
  media.append(section);
  const el = (key) => section.querySelector(`[data-composer-render-${key}]`);
  const input = el('brief').querySelector('textarea');
  const price = el('brief').querySelector('button');
  const panel = draft.renderPanel ||= remembered(draft);
  let enginesMounted = false, preparing = false, status = '', failed = false, actionKey, resultKey;
  const busy = () => preparing || (panel.status && !terminal.includes(panel.status));
  const attachable = () => !draft.fam?.archivedAt && !(draft.fam?.versions || []).some((item) => window.DeskV1ComposerChannels.sent(item));
  const kinds = () => {
    if (!draft.projectId || !store().live() || !attachable()) return [];
    const accounts = store().state().channels.filter((account) => draft.selected.has(account.id));
    const accepted = accounts.map((account) => window.DeskV1MediaFormats.postMedia(account, draft.fam?.assets || []).kinds);
    // Attachments are shared across versions. Every selected destination has to accept the result.
    return accepted[0]?.filter((kind) => accepted.every((row) => row.includes(kind))) || [];
  };

  function message(text, error = false) {
    status = text;
    failed = error;
    paint();
  }

  async function undo(asset) {
    const url = `/api/desk/pieces/${encodeURIComponent(draft.id)}/assets/${encodeURIComponent(asset.id)}`;
    try {
      await window.deskV1QueuePiece(draft.id, async () => {
        const post = await api('DELETE', url);
        Object.assign(draft.fam, { assets: post.assets, versions: post.versions });
        updateMedia();
      });
      message('Removed from this post. The file is still in Studio.');
      el('asks').querySelector('button:not(:disabled)')?.focus();
    } catch (error) { message(`Could not remove the media: ${error.message}`, true); }
  }

  function paint() {
    const allowed = kinds();
    const name = window.DeskV1AgentBar.agentName(draft.fam?.projectId || draft.projectId) || 'the Desk agent';
    const buttonKey = JSON.stringify([allowed, name, !!busy()]);
    if (buttonKey !== actionKey) {
      actionKey = buttonKey;
      el('asks').innerHTML = allowed.map((kind) => `<button class="btn-secondary" type="button" data-render-kind="${kind}"
        ${busy() ? 'disabled' : ''}>Ask ${esc(name)} for a ${words[kind]}</button>`).join('');
    }
    el('brief').hidden = !panel.kind || !allowed.includes(panel.kind) || preparing || enginesMounted;
    el('engine').hidden = !allowed.includes(panel.kind) && !busy();
    price.disabled = !input.value.trim();
    const guidance = el('status');
    guidance.textContent = status;
    guidance.hidden = !status;
    guidance.toggleAttribute('data-failed', failed);
    const results = (draft.fam?.assets || []).filter((asset) => asset.studioItem);
    const key = JSON.stringify([results.map(({ id }) => id), attachable()]);
    if (key === resultKey) return;
    resultKey = key;
    el('results').innerHTML = results.map((asset) => `<div data-composer-render-result="${esc(asset.id)}">
      <span>${esc(asset.title)}</span><button class="btn-secondary" type="button" data-render-open>Open in Studio</button>
      ${attachable() ? '<button class="btn-secondary" type="button" data-render-undo>Undo</button>' : ''}</div>`).join('');
    [...el('results').children].forEach((row, index) => {
      row.querySelector('[data-render-open]').onclick = () => openStudio(results[index], draft);
      const remove = row.querySelector('[data-render-undo]');
      if (remove) remove.onclick = async () => { remove.disabled = true; await undo(results[index]); remove.disabled = false; };
    });
  }

  async function onChange(job) {
    panel.status = job.status;
    if (job.job_id) panel.jobId = job.job_id;
    remember(draft, panel);
    if (job.status !== 'ready') { paint(); return; }
    const id = job.job_id || job.render_id;
    if (panel.loadedResult === id) return;
    panel.loadedResult = id;
    try {
      const outputs = job.outputs || [];
      if (!outputs.some((output) => output.attached_to === draft.id)) {
        throw new Error(outputs.find((output) => output.attach_error)?.attach_error || 'The engine returned no attached file.');
      }
      await window.deskV1QueuePiece(draft.id, async () => {
        const response = await api('GET', '/api/desk/pieces');
        const post = response.find((piece) => piece.id === draft.id);
        if (!post) throw new Error('The post could not be reloaded.');
        Object.assign(draft.fam, { assets: post.assets, versions: post.versions });
        updateMedia();
      });
      message('Media is ready.');
    } catch (error) {
      message(`Could not show media on this post: ${error.message}`, true);
    }
  }

  function mountEngine(prompt) {
    const host = el('engine');
    const projectId = draft.fam?.projectId || draft.projectId;
    const canSubmit = () => kinds().includes(panel.kind);
    enginesMounted = true;
    if (panel.kind === 'video') {
      window.DeskV1Engines.mountVideoRender(host, { owner: { kind: 'studio', id: panel.itemId }, projectId, onChange, canSubmit });
    } else {
      window.DeskV1Engines.mountImageGenerate(host, { key: `post:${draft.id}:${panel.itemId}`, pieceId: draft.id,
        projectId, prompt, jobId: panel.jobId, onChange, canSubmit });
    }
  }

  async function prepare(event) {
    event.preventDefault();
    const prompt = input.value.trim();
    if (!prompt || !kinds().includes(panel.kind) || busy() || enginesMounted) return;
    preparing = true;
    message('Preparing the Studio item…');
    try {
      const post = await ensureSubject(draft);
      panel.itemId ||= `studio-post-${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
      if (panel.kind === 'video') {
        const path = `/api/desk/studio/${panel.itemId}/storyboard`;
        await api('PUT', path, { rev: 0, title: `Video for ${post.title}`.slice(0, 128), post_id: post.id,
          scenes: [{ id: 'scene-1', label: 'Post video', line: prompt, duration_sec: 5 }] });
      }
      remember(draft, panel);
      if (root.isConnected) mountEngine(prompt);
      message('');
    } catch (error) { message(`Could not prepare the media: ${error.message}`, true); }
    finally { preparing = false; paint(); }
  }

  function choose(kind, prompt) {
    if (!kinds().includes(kind) || busy()) return false;
    Object.assign(panel, { kind, itemId: null, jobId: null, status: null, loadedResult: null });
    enginesMounted = false;
    el('engine').replaceChildren();
    remember(draft, panel);
    input.value = prompt || '';
    message('');
    input.scrollIntoView({ block: 'nearest' });
    return true;
  }

  function ask(trigger, kind = kinds()[0]) {
    if (choose(kind)) askAgent(trigger, draft, kind, updateMedia);
  }

  el('asks').onclick = (event) => {
    const button = event.target.closest('[data-render-kind]');
    if (button) ask(button, button.dataset.renderKind);
  };
  el('brief').onsubmit = prepare;
  input.oninput = () => { price.disabled = !input.value.trim(); };
  root.addEventListener('desk-agent-label', paint);
  slots.set(root, { ask, canAsk: () => !!kinds().length && !busy(), apply: (kind, prompt) => {
    if (!choose(kind, prompt)) return false;
    input.focus({ preventScroll: true });
    return true;
  } });
  if (panel.itemId && draft.fam) mountEngine();
  paint();
  return paint;
}

window.DeskV1ComposerRender = {
  canAsk: (root) => slots.get(root)?.canAsk(),
  ask: (root, button) => slots.get(root)?.ask(button),
  apply: (root, kind, prompt) => slots.get(root)?.apply(kind, prompt),
};
