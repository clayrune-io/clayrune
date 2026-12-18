// Per-character rollover limits (MC-1178): the Settings surface for the
// `context_rollover_by_character` map. Saved through PUT /api/config and its
// passcode gate; resolution stays in mc/rollover_threshold.py.
const KEY = 'context_rollover_by_character';
let limits = {};
let facts = null;       // {min_threshold, floors}; null until loaded
let characters = null;  // [{ref, label}]; null until loaded
let status = '';
let saving = false;
let loading = 0;

const fmt = (n) => Number(n).toLocaleString('en-US');
const asMap = (value) =>
  value && typeof value === 'object' && !Array.isArray(value) ? value : {};

function render(cfg) {
  limits = asMap(cfg[KEY]);
  setTimeout(load, 0);   // the section is in the DOM once this render returns
  return `<div class="settings-section" id="rollover-limit-section">
    <div class="settings-section-title">Per-character rollover limits</div>
    <div class="settings-hint">A chat moves to fresh context when it reaches this many tokens. A limit here overrides the computed one for that character. It is ignored if it leaves too little room above what a new chat of that character already starts with.</div>
    <div id="rollover-limit-body">${body()}</div>
    <div class="settings-hint" id="rollover-limit-status" role="status">${esc(status)}</div>
  </div>`;
}

async function getJSON(path) {
  const response = await fetch(API_BASE + path);
  if (!response.ok) throw new Error(path + ' answered ' + response.status);
  return response.json();
}

async function loadCharacters() {
  const projects = typeof allProjects === 'undefined' ? [] : allProjects;
  const [globals, ...locals] = await Promise.all([
    getJSON('/api/characters'),
    ...projects.map(p => getJSON('/api/characters?project_id=' + encodeURIComponent(p.id))
      .then(list => ({name: p.name || p.id, list}))),
  ]);
  const found = new Map();
  for (const c of globals) {
    found.set('global:' + c.name, (c.agent_name ? c.agent_name + ' — ' : '') + 'global:' + c.name);
  }
  // A limit is keyed by scope:name, so same-named project agents share one.
  const byRef = new Map();
  for (const {name, list} of locals) {
    for (const c of list.filter(x => x.scope === 'project')) {
      const ref = 'project:' + c.name;
      byRef.set(ref, [...(byRef.get(ref) || []), name]);
    }
  }
  for (const [ref, names] of byRef) found.set(ref, `${ref} (${names.join(', ')})`);
  return [...found].map(([ref, label]) => ({ref, label}))
    .sort((a, b) => a.label.localeCompare(b.label));
}

async function load() {
  const run = ++loading;
  const [floors, list] = await Promise.allSettled(
    [getJSON('/api/rollover/character-floors'), loadCharacters()]);
  if (run !== loading) return;
  facts = floors.status === 'fulfilled' ? floors.value : null;
  characters = list.status === 'fulfilled' ? list.value : null;
  if (!facts) status = 'Could not load the rollover data, so limits cannot be edited here.';
  else if (!characters) status = 'Could not load the characters list.';
  draw();
}

// What the resolver will do with this value, as far as the log can tell.
function warning(ref, value) {
  if (!facts) return '';
  const min = facts.min_threshold;
  const tokens = Number(value);
  if (!Number.isInteger(tokens)) return 'Ignored: this is not a whole number.';
  const seen = facts.floors[ref];
  if (!seen) {
    return tokens < min ? `Below the ${fmt(min)} minimum.`
      : 'Cannot check this yet: no rollover has recorded a starting size for this character.';
  }
  const lowest = seen.high + min;
  if (tokens >= lowest) return '';
  const size = seen.low === seen.high ? fmt(seen.high) : `${fmt(seen.low)} to ${fmt(seen.high)}`;
  const what = tokens < seen.low + min ? 'This limit is ignored.' : 'This limit is ignored in some chats.';
  return `${what} Recent chats started at ${size} tokens, and a limit must be at least ${fmt(min)} above that. Lowest value that works: ${fmt(lowest)}.`;
}

const rowStyle = 'display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0';
const inputStyle = 'width:130px;flex:0 0 auto';

function body() {
  if (!facts) return '<div class="settings-hint">Loading…</div>';
  const labels = new Map((characters || []).map(c => [c.ref, c.label]));
  const off = saving ? 'disabled' : '';
  const rows = Object.keys(limits).sort().map(ref => {
    const note = warning(ref, limits[ref]);
    const gone = characters && !labels.has(ref) ? ' (no character by this name)' : '';
    return `<div class="rollover-limit-row" data-ref="${esc(ref)}" style="${rowStyle}">
      <div class="settings-label" style="flex:1 1 180px;min-width:0;overflow-wrap:anywhere">${esc(labels.get(ref) || ref)}${esc(gone)}</div>
      <input class="settings-input" style="${inputStyle}" type="text" inputmode="numeric" aria-label="Token limit for ${esc(ref)}" value="${esc(String(limits[ref]))}" ${off}>
      <button type="button" class="btn-dispatch" data-act="change" ${off}>Save</button>
      <button type="button" class="btn-dispatch" data-act="remove" ${off}>Remove</button>
      ${note ? `<div class="settings-hint rollover-limit-note" style="flex:1 1 100%;color:var(--warn,#c2410c)">${esc(note)}</div>` : ''}
    </div>`;
  }).join('');
  const choices = (characters || []).filter(c => !Object.hasOwn(limits, c.ref));
  const addOff = saving || !characters ? 'disabled' : '';
  return `${rows || '<div class="settings-hint">No per-character limits are saved.</div>'}
    <div class="rollover-limit-add" style="${rowStyle}">
      <select class="settings-input" style="flex:1 1 180px;min-width:0" aria-label="Character" ${addOff}>
        <option value="">Choose a character…</option>
        ${choices.map(c => `<option value="${esc(c.ref)}">${esc(c.label)}</option>`).join('')}
      </select>
      <input class="settings-input" style="${inputStyle}" type="text" inputmode="numeric" aria-label="Token limit" placeholder="Tokens" ${addOff}>
      <button type="button" class="btn-dispatch" data-act="add" ${addOff}>Add</button>
    </div>`;
}

function draw() {
  const host = document.getElementById('rollover-limit-body');
  if (!host) return;
  host.innerHTML = body();
  document.getElementById('rollover-limit-status').textContent = status;
}

function say(message) {
  status = message;
  const el = document.getElementById('rollover-limit-status');
  if (el) el.textContent = message;
}

function parse(text) {
  const clean = text.trim();
  if (!/^(\d+|\d{1,3}(,\d{3})+)$/.test(clean)) return null;
  const tokens = Number(clean.replaceAll(',', ''));
  return Number.isSafeInteger(tokens) ? tokens : null;
}

async function save(ref, tokens) {
  saving = true;
  draw();
  try {
    // Start from the saved map, so a change made elsewhere is not overwritten.
    const next = {...asMap((await getJSON('/api/config'))[KEY])};
    if (tokens === null) delete next[ref]; else next[ref] = tokens;
    const result = await humanProofFetch(API_BASE + '/api/config',
      {method: 'PUT', body: JSON.stringify({[KEY]: next})},
      {title: 'Save rollover limits', description: 'Re-enter your dashboard passcode to change rollover limits.'});
    if (result === null) { status = 'Save cancelled.'; return; }
    if (!result.ok) throw new Error(result.body.error || 'Could not save rollover limits.');
    limits = next;
    status = tokens === null ? 'Removed.' : 'Saved.';
  } catch (error) {
    status = error.message;
  } finally {
    saving = false;
    draw();
  }
}

document.addEventListener('click', (event) => {
  const button = event.target.closest('#rollover-limit-section button[data-act]');
  if (!button || saving || !facts) return;
  const row = button.parentElement;
  const act = button.dataset.act;
  if (act === 'remove') return void save(row.dataset.ref, null);
  const ref = act === 'add' ? row.querySelector('select').value : row.dataset.ref;
  if (!ref) return say('Choose a character first.');
  const tokens = parse(row.querySelector('input').value);
  if (tokens === null) return say('Not saved: enter a whole number of tokens.');
  if (tokens < facts.min_threshold) {
    return say(`Not saved: a limit must be at least ${fmt(facts.min_threshold)} tokens.`);
  }
  save(ref, tokens);
});

window.RolloverLimitSettings = {render};
