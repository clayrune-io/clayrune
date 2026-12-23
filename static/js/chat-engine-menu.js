// The model control in a chat's header, its menu, and moving a chat to another
// vendor (mc/chat_engine_switch.py, mc/blueprints/chat_engine_routes.py).
//
// A pick never touches the running turn: the server stores it and applies it on
// the person's next message. For another vendor that message starts the new CLI
// under the same chat, with the conversation so far handed over.
//
// The menu is rendered into document.body (NOT nested in the chat header) so
// the chat-output's overflow can't clip it, and so refreshModalById's periodic
// rebuild of the header can't blow it away. Only one is ever open.

const POP_ID = 'chat-model-menu-pop';
let openFor = null;

const providersKnown = () => window._agentProvidersList?.() || [];
const shortModel = id => window._modelShortLabel?.(id) || id;
const vendorName = provider => ({ claude: 'Claude', codex: 'Codex', gemini: 'Gemini', qwen: 'Qwen' }[provider]
  || providersKnown().find(x => x.name === provider)?.display_name || provider);
const vendorOf = session => (session?.provider || 'claude').toLowerCase();

/** The fields a status or reconstruct reply adds to the session cache. */
export function chatEngineFields(data) {
  // A cold non-Claude chat names its vendor only here.
  return { engineChoice: data.engine_choice || null, ...(data.provider ? { provider: data.provider } : {}) };
}

/** The header control. `moved` is Claude's safeguard having changed the model. */
export function chatModelControl(session, sid, projectId, { provider, model, title, suffix }) {
  const move = session && session.modelFallback;
  // Claude's safeguard can move a chat to another model (mc/model_refusal.py):
  // until the user chooses again, show the model that answers, not the pin.
  const moved = move && !move.rechosen ? move : null;
  const next = session && session.engineChoice;
  const pinned = (!moved && session && session.pinnedModel) || '';
  // Pinned wins, else the routed/configured model, else "Default". Friendly
  // label (Opus 5, not the id). Another vendor's name always shows.
  let label = moved ? moved.to_label : pinned ? shortModel(pinned) : model ? shortModel(model) : 'Default';
  if (provider !== 'claude') label = `${vendorName(provider)} · ${label}`;
  if (next) label = `${vendorName(next.provider)} · ${next.model ? shortModel(next.model) : 'Default'}`;
  const shown = next ? next.provider : provider;
  const mark = next
    ? ' <span class="cms-next">from your next message</span>'
    : pinned ? ' <span class="cms-pin" title="Pinned to this chat">&#128204;</span>' : '';
  const state = next
    ? `This chat moves to ${vendorName(next.provider)} on your next message.`
    : moved ? `Claude's safeguard moved this chat from ${moved.from_label} to ${moved.to_label}` : title;
  const tip = `Model for THIS conversation${pinned && !next ? ' (pinned)' : ''} — click to switch. ${state}`;
  return `<button type="button" class="provider-badge model-switch prov-${esc(shown.replace(/[^a-z]/g, ''))}${pinned || next ? ' pinned' : ''}" title="${esc(tip)}" onclick="toggleChatModelMenu(event,'${window.jsAttr(projectId)}','${esc(sid)}')"><span class="cms-key">Model</span><span class="cms-val">${esc(label)}</span>${pinned || moved || next ? '' : suffix}${mark} <span class="cms-caret" aria-hidden="true">&#9662;</span></button>`;
}

function closeMenu() {
  openFor = null;
  document.getElementById(POP_ID)?.remove();
}

// Anchor the fixed popover just under the pill, clamped into the viewport.
function position(pop, anchor) {
  if (!anchor) return;
  pop.style.maxHeight = '';
  const r = anchor.getBoundingClientRect();
  const w = pop.offsetWidth || 200;
  let left = Math.round(r.left);
  if (left + w > window.innerWidth - 8) left = window.innerWidth - w - 8;
  let top = Math.round(r.bottom + 6);
  const below = window.innerHeight - 8 - top;
  if (pop.offsetHeight > below && below < 220) top = Math.max(8, window.innerHeight - 8 - pop.offsetHeight);
  pop.style.top = top + 'px';
  pop.style.left = Math.max(8, left) + 'px';
  pop.style.maxHeight = (window.innerHeight - 8 - top) + 'px';
}

// What "Follow default" resolves to right now (mirrors the +New picker).
function defaultLabel(projectId, group) {
  const project = (typeof allProjects !== 'undefined' ? allProjects : []).find(x => x.id === projectId) || {};
  if (group.provider !== (project.provider || 'claude')) return 'Your default';
  if (group.provider === 'claude' && !project.agent_model
      && typeof _globalConfig !== 'undefined' && _globalConfig.auto_model_enabled) return 'Auto-router';
  const known = group.models.find(m => m.id === project.agent_model);
  return project.agent_model && known ? known.label : 'Project / global default';
}

function item(label, sub, active, blocked, choose) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'cms-item' + (active ? ' active' : '');
  button.disabled = blocked;
  button.append(label);
  if (sub) {
    const note = document.createElement('span');
    note.className = 'cms-sub';
    note.textContent = sub;
    button.append(note);
  }
  button.addEventListener('click', choose);
  return button;
}

function draw(pop, projectId, sid, groups, note) {
  const session = agentStatusCache[sid] || {};
  // While the safeguard has another model answering, no choice in this list is in
  // effect, so none is marked: the first model reads as something to choose.
  const moved = session.modelFallback && !session.modelFallback.rechosen;
  const next = session.engineChoice;
  const picked = next || (moved ? null : { provider: vendorOf(session), model: session.pinnedModel || '' });
  const head = document.createElement('div');
  head.className = 'cms-head';
  head.textContent = 'Model · this chat';
  pop.replaceChildren(head);
  for (const group of groups) {
    const box = document.createElement('div');
    box.className = 'cms-group';
    box.dataset.provider = group.provider;
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', group.label);
    const name = document.createElement('div');
    name.className = 'cms-vendor';
    name.textContent = group.label;
    if (group.current) {
      const here = document.createElement('span');
      here.className = 'cms-sub';
      here.textContent = 'This chat is here';
      name.append(here);
    }
    box.append(name);
    if (group.blocked) {
      const why = document.createElement('div');
      why.className = 'cms-note';
      why.textContent = group.blocked;
      box.append(why);
    }
    const isPicked = model => !!picked && picked.provider === group.provider && picked.model === model;
    box.append(item('Follow default', defaultLabel(projectId, group), isPicked(''), !!group.blocked,
      () => switchChatModel(projectId, sid, '', group.provider)));
    for (const model of group.models) {
      box.append(item(model.label, '', isPicked(model.id), !!group.blocked,
        () => switchChatModel(projectId, sid, model.id, group.provider)));
    }
    pop.append(box);
  }
  if (note) {
    const line = document.createElement('div');
    line.className = 'cms-note';
    line.textContent = note;
    pop.append(line);
  }
}

export async function toggleChatModelMenu(event, projectId, sid) {
  if (event) { event.stopPropagation(); event.preventDefault(); }
  if (openFor === sid && document.getElementById(POP_ID)) { closeMenu(); return; }
  closeMenu();
  openFor = sid;
  const anchor = event && event.currentTarget;
  const pop = document.createElement('div');
  pop.className = 'chat-model-menu open';
  pop.id = POP_ID;
  pop.addEventListener('click', e => e.stopPropagation());
  // The chat's own models are known already; the other vendors need the server
  // to say who is signed in and has allowance.
  const current = vendorOf(agentStatusCache[sid]);
  const own = {
    provider: current, label: vendorName(current), current: true, blocked: '',
    models: (window._providerModelChoices?.(current) || []).map(([id, label]) => ({ id, label })),
  };
  draw(pop, projectId, sid, [own], 'Checking your other engines…');
  document.body.appendChild(pop);
  position(pop, anchor);
  let groups = [own];
  let note = '';
  try {
    const res = await fetch(`${API_BASE}/api/project/${projectId}/agent/${sid}/engine`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    groups = data.groups;
    note = data.fixed || (groups.length > 1
      ? 'Picking another engine carries this conversation over on your next message.' : '');
  } catch (error) {
    note = `Could not check your other engines: ${error.message}`;
  }
  if (!pop.isConnected) return;
  draw(pop, projectId, sid, groups, note);
  // The header can be redrawn while the server answers; the old button is gone then.
  position(pop, anchor?.isConnected ? anchor
    : [...document.querySelectorAll('.model-switch')].find(el => el.getAttribute('onclick')?.includes(`'${sid}'`)));
}

// Pin (model set) or un-pin (model === '') the model for THIS conversation, or
// move it to another vendor. Optimistic: the control updates instantly; the
// server persists the choice and applies it on the next turn. We deliberately do
// NOT touch the running `model`/`provider` — they catch up when the next turn
// actually starts, so the pill can't flip-flop against the status poll.
export async function switchChatModel(projectId, sid, model, provider) {
  closeMenu();
  const s = agentStatusCache[sid];
  const target = provider || vendorOf(s);
  const before = s && { pinnedModel: s.pinnedModel, modelFallback: s.modelFallback, engineChoice: s.engineChoice };
  const moving = target !== vendorOf(s);
  if (s) {
    s.engineChoice = moving ? { provider: target, model } : null;
    if (!moving) {
      s.pinnedModel = model;
      if (s.modelFallback) s.modelFallback = { ...s.modelFallback, rechosen: true };
    }
  }
  refreshModalById(projectId);
  // A refused request (404 session not found for a detached or transcript-keyed
  // tab, 400 invalid model id, 409 vendor cannot run) or a network error puts the
  // old choice back, so the pill never shows one the server did not take.
  const refused = why => {
    if (s) Object.assign(s, before);
    refreshModalById(projectId);
    showToast('Could not change model' + (why ? ': ' + why : ''), moving ? 6000 : 3500);
  };
  try {
    const res = await fetch(`${API_BASE}/api/project/${projectId}/agent/${sid}/engine`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider: target, model }),
    });
    if (!res.ok) {
      let why = '';
      try { why = ((await res.json()) || {}).error || ''; } catch (_) {}
      refused(why);
      return;
    }
    showToast(moving ? `${vendorName(target)} answers from your next message`
      : model ? 'Model pinned — applies on your next message' : 'Following the default model again', 2600);
  } catch (_) {
    refused('');
  }
}

/** Read what a /agent/send reply says about a move into the session cache. */
export function noteEngineSwitch(projectId, sid, data) {
  const s = agentStatusCache[sid];
  if (!s || !(data?.engine_switched || data?.engine_switch_refused)) return;
  s.engineChoice = null;   // done, or refused and spent: the next send goes to the current engine
  if (data.engine_switched) {
    Object.assign(s, { provider: data.provider, agentModel: data.model || '', model: '', modelSource: 'manual',
      pinnedModel: data.pinned_model || '', modelFallback: null, claudeSessionId: '', providerSessionId: '' });
  }
  refreshModalById(projectId);
}

// Close on any outside click or resize (bound once).
if (!window._chatModelMenuCloserBound) {
  window._chatModelMenuCloserBound = true;
  document.addEventListener('click', e => {
    if (openFor == null) return;
    if (e.target.closest?.('.provider-badge.model-switch') || e.target.closest?.('#' + POP_ID)) return;
    closeMenu();
  });
  window.addEventListener('resize', closeMenu);
}

window.toggleChatModelMenu = toggleChatModelMenu;
window.switchChatModel = switchChatModel;
