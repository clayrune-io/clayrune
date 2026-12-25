// "Suggest a model" above the video panel's model picker (MC-1304). The server
// does the ruling out, matching and ranking (mc/desk_model_suggest.py); this file
// asks, shows the answer, and says when the answer is no longer about what is on
// screen. It picks nothing by itself and renders nothing: a tap goes through the
// panel's own switchModel, and Render keeps its passcode and price confirmation.

export const SUGGEST_ENGINE = 'higgsfield_mcp';
const URL = `/api/desk/engines/${SUGGEST_ENGINE}/models/suggest`;
const WAIT_MS = 1200;

const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const sceneMark = (s) => JSON.stringify([s.id, String(s.label || '').trim(), String(s.line || '').trim(),
  Number(s.duration_sec) || 0, s.picture?.path || '']);

// Every free request is asked once more when the connection drops before the
// answer (a phone on the move). A server's own answer has a `status`.
async function ask(api, url, body) {
  try { return await api('POST', url, body); } catch (e) { if (e && e.status) throw e; }
  await new Promise((done) => setTimeout(done, WAIT_MS));
  try { return await api('POST', url, body); } catch (e) {
    if (e && e.status) throw e;
    throw new Error('The connection to Clayrune dropped. Nothing was sent or charged.');
  }
}

// Is what was answered still about what is on screen? `asked` is what the server
// read; `now` is the pick on screen and the storyboard as last saved or loaded.
export function stillCurrent(asked, now) {
  if (!asked || asked.ratio !== now.ratio || JSON.stringify(asked.ids) !== JSON.stringify(now.ids)) return false;
  if (!now.board || !asked.scenes) return true;
  if (typeof now.board.story === 'string' && now.board.story.trim() !== String(asked.story || '').trim()) return false;
  const latest = new Map(now.board.scenes.map((s) => [s.id, sceneMark(s)]));
  return asked.scenes.every(([id, label, line, duration_sec, path]) =>
    latest.get(id) === sceneMark({ id, label, line, duration_sec, picture: { path } }));
}

function priceText(card) {
  const n = Number(card.credits);
  return Number.isFinite(n) && card.credits != null ? `${Number(n.toFixed(2))} credits` : 'Not priced';
}

function cardNotes(card) {
  const notes = [];
  if (card.picture_pending) notes.push('Text-only price. Your pictures are priced after you press Render.');
  if (card.longer) notes.push('Some clips come out longer than you asked.');
  if (card.over_limit) notes.push('Over your limit per job, so Render would refuse it.');
  return notes;
}

// The part of the box that changes; the button and the status line stay in place.
function resultHTML(st, picked) {
  const r = st.result;
  if (!r) return '';
  const note = r.note ? `<p class="desk-v1-suggest-note" data-suggest-note>${esc(r.note)}</p>` : '';
  if (st.stale) {
    const names = r.cards.map((c) => c.label).join(', ');
    return `<p class="desk-v1-suggest-note" data-suggest-stale>Out of date: the scenes or shape changed, so the earlier prices are gone.${names ? ` Suggested before: ${esc(names)}.` : ''}</p>`;
  }
  const cards = r.cards.map((c) => {
    const on = picked === c.model_id;
    return `<li class="desk-v1-suggest-card" data-suggest-card data-model-id="${esc(c.model_id)}">
      <div class="desk-v1-suggest-title">${esc(c.title)}</div>
      <div class="desk-v1-suggest-model"><strong>${esc(c.label)}</strong> <span data-suggest-price>${esc(priceText(c))}</span></div>
      <div class="desk-v1-suggest-reason">${esc(c.reason)}</div>
      ${cardNotes(c).map((n) => `<div class="desk-v1-suggest-warn">${esc(n)}</div>`).join('')}
      <button type="button" class="btn-secondary" data-suggest-pick="${esc(c.model_id)}" aria-pressed="${on}"
        aria-label="${on ? 'Picked' : 'Use'} ${esc(c.label)}, ${esc(c.title)}, ${esc(priceText(c))}">${on ? 'Picked' : 'Use this model'}</button>
    </li>`;
  }).join('');
  return (cards ? `<ul class="desk-v1-suggest-cards">${cards}</ul>` : '') + note;
}

// opts: state (kept per storyboard by the panel, so it survives a redraw), owner,
// projectId, root (the scene list), api, ready() (signed in to Higgsfield),
// ratio(), selected(), picked() (the model on screen), pick(modelId) -> bool.
export function wireModelSuggestions(host, opts) {
  if (!opts.root) return null;
  const st = opts.state;
  const box = document.createElement('section');
  box.className = 'desk-v1-suggest';
  box.setAttribute('data-suggest', '');
  box.setAttribute('aria-label', 'Model suggestions');
  box.innerHTML = `<button type="button" class="btn-secondary" data-suggest-ask>Suggest a model</button>
    <div class="desk-v1-suggest-status" data-suggest-status role="status" aria-live="polite"></div>
    <div data-suggest-result></div>`;
  host.before(box);
  const button = box.querySelector('[data-suggest-ask]');
  const status = box.querySelector('[data-suggest-status]');
  const result = box.querySelector('[data-suggest-result]');
  const storyboard = () => window.DeskV1Store.storyboard;
  const now = () => ({ ids: [...(opts.selected() || [])], ratio: opts.ratio(), board: storyboard().seen?.(opts.owner) });
  const say = (text) => { if (status.textContent !== text) status.textContent = text; };

  function paint() {
    if (!box.isConnected) return;
    box.hidden = !opts.ready();
    // An answer, or a question still being asked, stops counting the moment the screen moves on.
    if (st.asked && !st.stale && !stillCurrent(st.asked, now())) {
      st.stale = true;
      if (st.busy) { st.seq += 1; st.busy = false; st.progress = ''; }
    }
    const ids = opts.selected() || [];
    button.disabled = !!st.busy || !ids.length;
    button.textContent = st.busy ? 'Checking…' : (st.result || st.stale ? 'Suggest again' : 'Suggest a model');
    say(st.busy ? st.progress
      : st.error ? st.error
        : st.stale ? 'Suggestions are out of date. Press Suggest again.'
          : st.result ? (st.result.cards.length ? `${plural(st.result.cards.length, 'suggestion')} ready.` : 'No suggestion.')
            : ids.length ? '' : 'Tick Select on the scenes you want suggestions for.');
    const html = st.busy ? '' : resultHTML(st, opts.picked());
    if (result.dataset.html !== html) {
      const had = result.contains(document.activeElement) && document.activeElement.dataset.suggestPick;
      result.dataset.html = html; result.innerHTML = html;
      if (had) result.querySelector(`[data-suggest-pick="${CSS.escape(had)}"]`)?.focus({ preventScroll: true });
    }
  }
  const repaint = () => st.repaint?.();

  async function run() {
    const ids = [...(opts.selected() || [])];
    if (st.busy || !ids.length) return;
    const seq = (st.seq = (st.seq || 0) + 1);
    const current = () => st.seq === seq;
    Object.assign(st, { busy: true, stale: false, error: '', result: null, asked: null,
      progress: `Checking which models can make ${plural(ids.length, 'scene')}…` });
    paint();
    try {
      await storyboard().settled?.(opts.owner);     // a save still on its way counts
      const ratio = opts.ratio();
      const body = { owner: opts.owner, scene_ids: ids, aspect_ratio: ratio, project_id: opts.projectId || undefined };
      const list = await ask(opts.api, URL, body);
      if (!current()) return;
      st.asked = { ids, ratio, scenes: list.scenes_seen, story: list.story };
      repaint();
      if (!current()) return;
      let answer = { cards: [], note: list.note || '' };
      const models = list.finalists.map((f) => f.model_id);
      const priced = [];
      for (let i = 0; i < models.length; i += 1) {
        st.progress = `Asking the price of model ${i + 1} of ${models.length}…`;
        repaint();
        const out = await ask(opts.api, `${URL}/price`,
          { ...body, basis: list.basis, model_id: models[i], model_ids: models, priced });
        if (!current()) return;
        priced.push(out.priced);
        if (out.cards) answer = { cards: out.cards, note: out.note };
      }
      st.result = answer;
    } catch (e) {
      if (!current()) return;
      st.error = `No suggestion: ${e && e.message ? e.message : e} The model picker below works as before.`;
      st.asked = null;
    }
    st.busy = false; st.progress = '';
    repaint();
  }

  button.onclick = run;
  result.onclick = (ev) => {
    const pick = ev.target.closest('[data-suggest-pick]');
    if (!pick) return;
    paint();                                        // never pick from an outdated list
    if (st.stale) return;
    st.error = opts.pick(pick.dataset.suggestPick) ? ''
      : 'That model is not in the list on screen. Reload the page and ask again.';
    paint();
    if (!st.error) say('Model picked. Check the price below before you render.');
  };
  // Ticking or unticking a scene, and a saved or reloaded storyboard.
  opts.root.addEventListener('change', (ev) => { if (ev.target.matches?.('[data-scene-render-select]')) repaint(); });
  const onBoard = () => {
    if (!box.isConnected) document.removeEventListener('desk-storyboard-changed', onBoard);
    else repaint();
  };
  document.addEventListener('desk-storyboard-changed', onBoard);
  st.repaint = paint;
  paint();
  return { sync: paint };
}
