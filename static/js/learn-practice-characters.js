// ── Learn practice: agent types (browser only) ───────────────────────────────
// The part of the practice store that stands in for agent creation: the
// character records a practice run saves, the routes the real editor calls
// (create, read, edit, move, delete), the character workshop's answer, and the
// vendor list the save form offers. learn-practice.js owns the fetch routing
// and asks this module first; nothing here reaches the server.
//
// Scoped to the run id like the roster, so a Replay starts with no agents.

import { RESEARCHER } from './learn-practice-researcher.js';

const LS_CHARACTERS = 'learn.practice.characters';
const NAME_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;
const RESERVED_NAME = 'Practice already has a type called researcher. Pick another name.';
const IDENTITY_EXAMPLES = {
  helper: { agent_name: 'Robin', avatar: 'fig:librarian' },
  planner: { agent_name: 'Mira', avatar: 'fig:navigator' },
};
const WORKSHOP_IDENTITY = { agent_name: 'Ellis', avatar: 'fig:prospector' };

// What the character workshop answers in practice. The real one asks a model;
// practice has to work with no provider signed in, so the draft is fixed and
// says so. The marker and fenced block are the workshop's own hand-off shape.
const DRAFT = [
  'This is a practice draft. No model ran, so no provider sign-in was needed.',
  '',
  '```markdown',
  '---',
  'name: scout',
  'description: Looks around a project and reports what it finds. A practice agent.',
  '---',
  '',
  'You are Scout. Read before you answer, and report what you found in a short list.',
  '```',
  '',
  '[clayrune:character-ready name="scout"]',
].join('\n');

// Only used if this install's provider list cannot be read.
const FALLBACK_PROVIDERS = [{ name: 'claude', display_name: 'Claude', models: [] }];

let _runId = '';
let _providersSaved;          // the real list, restored on leave
let _providersSwapped = false;
let _providersGen = 0;

function _load() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_CHARACTERS) || 'null');
    if (s && Array.isArray(s.characters)) return s;
  } catch (e) { /* fall through to an empty list */ }
  return { runId: '', characters: [] };
}
function _save(characters) {
  try { localStorage.setItem(LS_CHARACTERS, JSON.stringify({ runId: _runId, characters })); }
  catch (e) { console.warn('[learn] could not save the practice agents:', e); }
}
function _list(runId) {
  const s = _load();
  return s.runId === (runId || _runId) ? s.characters : [];
}
const _ref = (c) => c.scope + ':' + c.name;

function _json(obj, status) {
  return new Response(JSON.stringify(obj), { status: status || 200, headers: { 'Content-Type': 'application/json' } });
}
function _sse(text) {
  const body = [{ type: 'delta', text }, { type: 'done', answer: text }]
    .map((e) => 'data: ' + JSON.stringify(e) + '\n\n').join('');
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

// ── The vendor list ──────────────────────────────────────────────────────────
// The save form offers only installed providers. Choosing one in practice
// starts nothing, so every provider this install knows is offered, installed or
// not. `_agentProviders` / `_ensureAgentProviders` are index.html's top-level
// bindings; the real value is put back on leave.
async function _useAllProviders() {
  if (_providersSwapped || typeof _ensureAgentProviders !== 'function') return;
  const gen = ++_providersGen;
  let list = [];
  try { list = await _ensureAgentProviders(); } catch (e) { console.warn('[learn] provider list failed:', e); }
  if (gen !== _providersGen) return;
  _providersSaved = _agentProviders;
  _providersSwapped = true;
  _agentProviders = ((list && list.length) ? list : FALLBACK_PROVIDERS)
    .map((p) => ({ ...p, installed: true, allowance_exhausted: '' }));
}
function _restoreProviders() {
  _providersGen++;
  if (!_providersSwapped) return;
  _agentProviders = _providersSaved;
  _providersSwapped = false;
}

// ── Writes ───────────────────────────────────────────────────────────────────
function _fields(body, prev) {
  const pick = (k) => (body[k] !== undefined ? String(body[k] || '') : (prev[k] || ''));
  return {
    description: pick('description'), body: pick('body'), agent_name: pick('agent_name').trim(),
    avatar: pick('avatar').trim(), provider: pick('provider'), model: pick('model'), effort: pick('effort'),
  };
}
function _create(body) {
  const name = String(body.name || '').trim().toLowerCase();
  const scope = body.scope === 'project' ? 'project' : 'global';
  if (!NAME_RE.test(name)) return _json({ error: 'Name must be kebab-case: letters, digits, hyphens.' }, 400);
  if (scope === RESEARCHER.scope && name === RESEARCHER.name) {
    return _json({ error: RESERVED_NAME }, 400);
  }
  // The lesson's own gate: the point of this step is an agent with an engine.
  if (!body.provider || !body.model) return _json({ error: 'For this practice, choose a vendor and a model before saving.' }, 400);
  const list = _list();
  const at = list.findIndex((c) => c.scope === scope && c.name === name);
  if (at >= 0 && !body.overwrite) return _json({ error: 'That name already exists.' }, 409);
  const rec = { name, scope, run_id: _runId, saved_at: new Date().toISOString(), ..._fields(body, {}) };
  if (at >= 0) list[at] = rec; else list.push(rec);
  _save(list);
  return _json({ ok: true, name, scope }, 201);
}

// ── Reads shaped like the real routes ────────────────────────────────────────
function _record(c, pid, projectName) {
  return {
    name: c.name, display_name: c.name, agent_name: c.agent_name, scope: c.scope,
    project_id: c.scope === 'project' ? pid : null, description: c.description, avatar: c.avatar,
    body: c.body, skills: [], emojis: '',
    engine: { provider: c.provider, model: c.model, effort: c.effort },
  };
}

export const practiceCharacters = {
  enter(runId, fresh) {
    _runId = runId;
    if (fresh || _load().runId !== runId) _save([]);
    else {
      // Before Nora, the workshop allowed a practice agent with this type ID.
      // Keep that user's agent under the first available ID in the same scope.
      const list = _list();
      const collision = list.find((c) => c.scope === RESEARCHER.scope && c.name === RESEARCHER.name);
      if (collision) {
        let suffix = 2;
        while (list.some((c) => c.scope === collision.scope && c.name === RESEARCHER.name + '-' + suffix)) suffix++;
        collision.name = RESEARCHER.name + '-' + suffix;
        collision.previous_name = RESEARCHER.name;
        _save(list);
      }
    }
    _useAllProviders();
  },
  leave() { _restoreProviders(); },
  list(runId) { return JSON.parse(JSON.stringify(_list(runId))); },
  // A type a lesson starts from (no name, face or engine yet). Kept if it is
  // already there, so a resume never undoes what the user saved on it.
  seed(type) {
    const list = _list();
    if (list.some((c) => _ref(c) === _ref(type))) return;
    list.push({ name: type.name, scope: type.scope, run_id: _runId, saved_at: new Date().toISOString(), ..._fields(type, {}) });
    _save(list);
  },
  has(ref) { return _list().some((c) => _ref(c) === ref); },
  previousResearcherRef(runId) {
    const renamed = _list(runId).find((c) => c.previous_name === RESEARCHER.name);
    return renamed ? _ref(renamed) : '';
  },
  // Rows for GET /api/characters.
  rows(pid, projectName) { return _list().map((c) => _record(c, pid, projectName)); },
  // Cards for the Floor payload's Bench.
  bench(pid, projectName, hired) {
    return _list().map((c) => ({
      scope: c.scope, name: c.name, display: c.agent_name || c.name, avatar: c.avatar,
      description: c.description, provider: c.provider, model: c.model, effort: c.effort,
      project_id: c.scope === 'project' ? pid : '', project_name: c.scope === 'project' ? projectName : '',
      rooms: hired.has(_ref(c)) ? [projectName] : [], skills: [],
    }));
  },
  // A Response for a request about agent types, or null when it is not one.
  route(method, path, body, pid, projectName) {
    if (method === 'POST' && path === '/api/guide/stream' && body.mode === 'character') return _sse(DRAFT);
    if (path === '/api/characters') return method === 'POST' ? _create(body) : null;
    if (method === 'POST' && path === '/api/characters/identity') return _json(WORKSHOP_IDENTITY);
    if (method === 'POST' && path === '/api/characters/voice') {
      return _json({ error: 'Generating uses a real model, so it is off in practice. Type your own or leave it blank.' }, 400);
    }
    const m = path.match(/^\/api\/characters\/(global|project)\/([^/]+)(?:\/(move|name|avatar))?$/);
    if (!m) return null;
    const scope = m[1], name = decodeURIComponent(m[2]), list = _list();
    const at = list.findIndex((c) => c.scope === scope && c.name === name);
    if (at < 0) return null;   // not a practice agent: the store's own rules apply (writes refused)
    const action = m[3];
    if (action) {
      if (method !== 'POST') return null;
      if (action === 'move') {
        const destination = body.to_scope === 'project' ? 'project' : 'global';
        if (destination === RESEARCHER.scope && name === RESEARCHER.name) return _json({ error: RESERVED_NAME }, 400);
        list[at].scope = destination;
        _save(list);
        return _json({ ok: true });
      }
      const example = scope === 'project' && Object.hasOwn(IDENTITY_EXAMPLES, name) && IDENTITY_EXAMPLES[name];
      if (!example) return null;
      const field = action === 'name' ? 'agent_name' : 'avatar';
      list[at][field] = example[field];
      _save(list);
      const { body: _instructions, ...record } = _record(list[at], pid, projectName);
      return _json({ ...record, picked_by: 'practice', fallback_reason: 'a ready-made example' });
    }
    if (method === 'GET' || method === 'HEAD') return _json(_record(list[at], pid, projectName));
    if (method === 'PUT') { list[at] = { ...list[at], ..._fields(body, list[at]) }; _save(list); return _json({ ok: true }); }
    if (method === 'DELETE') { list.splice(at, 1); _save(list); return _json({ ok: true }); }
    return null;
  },
};
