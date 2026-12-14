// Why "Render selected" / "Render this scene" is off, in words, beside the button.
// A disabled button was the only signal when the price check refused seven scenes
// with pictures (2026-12-13, studio-mxljs7m01). Pure functions: no DOM, no network.

// The server numbers scenes within the SELECTION it was asked to price, so
// "scene 1" of a two-scene request is not the board's first card. `numbers` maps
// request position -> the number of that card on the board.
const PICTURE = /^scene (\d+) \((.*?)\) (?:cannot use this picture|has a picture, but .*? takes no picture): (.*)$/;

const list = (xs) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`);

export function readRefusal(error, numbers) {
  const problems = (error && error.body && error.body.problems) || String((error && error.message) || error).split('; ');
  const pictures = [], reasons = [], others = [];
  problems.forEach((text) => {
    const m = PICTURE.exec(text);
    if (!m) {
      others.push(String(text).replace(/^scene (\d+)\b/, (all, n) => `scene ${numbers[n - 1] ?? n}`));
      return;
    }
    pictures.push(numbers[m[1] - 1] ?? Number(m[1]));
    if (!reasons.includes(m[3])) reasons.push(m[3]);
  });
  return { pictures, reasons, others };
}

// Connected, renderable video models that take a picture and can do this shape,
// the current engine's first. Switching only re-prices; the user presses it.
export function pictureModels(engines, current) {
  const fits = (m) => !(m.aspect_ratios || []).length || m.aspect_ratios.includes(current.ratio)
    || (current.ratio === '1:1' && m.aspect_ratios.includes('16:9'));
  const takes = (m) => !!(m.inputs && (m.inputs.first_frame || m.inputs.reference_images_max > 0));
  const out = [];
  (engines || []).filter((e) => e.connected && e.connected.ready)
    .sort((a, b) => Number(b.id === current.engineId) - Number(a.id === current.engineId))
    .forEach((e) => (e.models || []).forEach((m) => {
      if (m.kind !== 'video' || m.render_supported === false || !takes(m) || !fits(m)) return;
      if (e.id === current.engineId && m.model_id === current.modelId) return;
      out.push({ engineId: e.id, modelId: m.model_id, label: `${e.label} · ${m.label || m.model_id}`,
        unit: e.currency === 'credits' ? 'credits' : 'dollars' });
    }));
  return out.slice(0, 3);
}

// The block under the toolbar buttons. `state` is one of
//   { error, numbers, modelName, alternatives }   the price check refused
//   { text }                                      any other reason the button is off
export function refusalHTML(state, esc) {
  if (!state) return '';
  if (state.text) return `<div class="desk-v1-engine-est-detail" data-scene-render-reason role="status">${esc(state.text)}</div>`;
  const { pictures, reasons, others } = readRefusal(state.error, state.numbers);
  const model = state.modelName || 'this model';
  const alternatives = state.alternatives || [];
  const lines = [];
  if (pictures.length) {
    lines.push(`<strong>Render is off: ${esc(model)} can’t use the picture${pictures.length === 1 ? '' : 's'} on scene${pictures.length === 1 ? '' : 's'} ${esc(list(pictures.map(String)))}.</strong>`);
    lines.push(`<span>${esc(reasons.join('; '))}.</span>`);
    lines.push(`<span>Remove ${pictures.length === 1 ? 'that picture' : 'those pictures'} (or untick the scene${pictures.length === 1 ? '' : 's'}), or pick a model that takes pictures.</span>`);
  } else {
    lines.push('<strong>Render is off: the selected scenes could not be priced.</strong>');
  }
  others.forEach((text) => lines.push(`<span>${esc(text)}</span>`));
  const switches = pictures.length && alternatives.length
    ? `<div class="desk-v1-scene-switches">${alternatives.map((a, i) => `<button type="button" class="btn-secondary" data-scene-render-switch="${i}">Switch to ${esc(a.label)} (${esc(a.unit)})</button>`).join('')}</div>
      <span class="desk-v1-engine-est-detail">Switching only re-prices. Nothing is sent until you press Render and enter your passcode.</span>`
    : '';
  return `<div class="desk-v1-engine-refusal desk-v1-scene-refusal" data-scene-render-reason role="alert">${lines.join('')}${switches}</div>`;
}

// The engine panel's price line prices the whole board, so the server's numbers
// are the card numbers there. One sentence instead of one per refused scene;
// null = not a picture refusal, show the server's words as they are.
export function panelRefusalText(error, modelName) {
  const { pictures, reasons, others } = readRefusal(error, []);
  if (!pictures.length) return null;
  const many = pictures.length > 1;
  return [`${modelName || 'This model'} can’t use the picture${many ? 's' : ''} on scene${many ? 's' : ''} ${list(pictures.map(String))}: ${reasons.join('; ')}.`, ...others].join(' ');
}

// The short form for the card whose own "Render this scene" was refused.
export function cardRefusalText(error, modelName) {
  return readRefusal(error, []).pictures.length
    ? `${modelName || 'This model'} can’t use this picture. Remove it or pick another model.`
    : String((error && error.message) || error);
}
