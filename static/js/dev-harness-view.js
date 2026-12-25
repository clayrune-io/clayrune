// Developer harness panel (DH-M6): state to HTML. Every value from the server or
// a repository goes through esc(). No listeners and no network here: controls
// carry data-dh attributes that dev-harness-panel.js handles.

import { MODE_WORDS, nextStep, cannotEnforce, sourcesDigest } from './dev-harness-model.js';

const txt = (s) => esc(String(s ?? ''));
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

export const INTRO = 'For projects with code: this checks what agents change against practices you pick. '
  + 'While it is off or in Preview nothing is blocked. In Enforce, a change that fails a required check '
  + 'is held instead of being merged by Clayrune. It does not change your CI or deploy settings.';

const CAP_WORDS = {
  file_lines: 'Most lines in one file',
  class_lines: 'Most lines in one class',
  function_lines: 'Most lines in one function',
  changed_line_floor_percent: 'Least percent of changed lines covered by tests',
  budget: 'Performance budget',
};

const STATUS_WORDS = {
  pass: 'Passed', fail: 'Failed', review_required: 'Needs review', error: 'Could not run',
  pending: 'Running', unsupported: 'Nothing to run',
};

const COMMANDS_EXAMPLE = `{
  "native_checks": {"unit": {"enabled": true, "severity": "required", "practice_ids": ["P02"]}},
  "steps": [{"id": "unit", "recipe_id": "pytest", "launcher": ["python", "-m", "pytest"],
             "targets": [], "configs": [], "tool_roots": ["C:/path/to/python/site-packages/pytest"],
             "command_args": ["-q", "tests"], "coverage": null, "timeout_seconds": 600}],
  "groups": [{"id": "all", "include": ["*"], "check_ids": ["unit"],
              "not_applicable_check_ids": [], "reason_code": "source_change"}]
}`;

function section(state, id, title, note, body) {
  const open = state.open.has(id);
  return `<details class="dh-section" data-dh-section="${id}"${open ? ' open' : ''}>
    <summary id="dh-sum-${id}"><span class="dh-title">${title}</span><span class="dh-note">${note}</span></summary>
    <div class="dh-body">${body}</div></details>`;
}

function profiles(state) {
  const { catalogue, draft } = state;
  const options = Object.values(catalogue.profiles).map((p) =>
    `<option value="${txt(p.id)}"${p.id === draft.profile ? ' selected' : ''}>${txt(p.title)}</option>`).join('');
  const blocked = new Set(cannotEnforce(catalogue, draft.practices));
  const rows = Object.entries(draft.practices).map(([id, s]) => {
    const item = catalogue.practices[id];
    const coverage = item.delivered_coverage.deterministic === 'native_command' ? 'Has a check' : 'Guidance only';
    return `<li class="dh-practice">
      <label class="dh-practice-name">
        <input type="checkbox" id="dh-on-${txt(id)}" data-dh="enabled" data-id="${txt(id)}"${s.enabled ? ' checked' : ''}>
        <span>${txt(item.title)}<span class="settings-hint">${coverage}${blocked.has(id) ? '. Cannot be enforced as Required yet.' : ''}</span></span>
      </label>
      <select class="settings-input dh-severity" id="dh-sev-${txt(id)}" data-dh="severity" data-id="${txt(id)}"
        aria-label="How strict: ${txt(item.title)}"${s.enabled ? '' : ' disabled'}>
        <option value="required"${s.severity === 'required' ? ' selected' : ''}>Required</option>
        <option value="warning"${s.severity === 'warning' ? ' selected' : ''}>Warning</option>
      </select></li>`;
  }).join('');
  const relax = blocked.size
    ? `<button type="button" class="btn-secondary" id="dh-relax" data-dh="relax">Set ${plural(blocked.size, 'practice', 'practices')} to Warning</button>`
    : '';
  const caps = Object.entries(draft.practices).filter(([id, s]) =>
    s.enabled && catalogue.practices[id].numeric_requirements.length).map(([id, s]) =>
    catalogue.practices[id].numeric_requirements.map((key) =>
      `<div class="dh-cap"><label class="settings-label" for="dh-cap-${txt(id)}-${txt(key)}">${txt(CAP_WORDS[key] || key)}
        <span class="settings-hint">${txt(catalogue.practices[id].title)}</span></label>
        <input class="settings-input" type="number" min="0" step="any" inputmode="decimal" id="dh-cap-${txt(id)}-${txt(key)}"
          data-dh="cap" data-id="${txt(id)}" data-key="${txt(key)}" value="${txt(s.caps[key])}" placeholder="not set"></div>`).join('')).join('');
  return `<div class="dh-cap"><label class="settings-label" for="dh-profile">Profile</label>
      <select class="settings-input" id="dh-profile" data-dh="profile">${options}</select></div>
    ${state.overview.from_repo_draft ? '<p class="settings-hint">Starting values come from the policy file in this project. Nothing is saved until you press Activate.</p>' : ''}
    ${relax}
    <ul class="dh-practices">${rows}</ul>
    <h4 class="settings-section-title">Your measured limits</h4>
    <p class="settings-hint">Enter numbers you measured on this code. Nothing is filled in for you.</p>
    ${caps || '<p class="settings-hint">None of the switched on practices takes a number.</p>'}`;
}

function guidance(state) {
  const g = state.overview.guidance;
  if (!g) return '<p class="settings-hint">Set the code folder first.</p>';
  const list = g.selected.map((s) =>
    `<li>${txt(s.name)} <span class="settings-hint">${txt(s.licence)} licence, version ${txt(String(s.pin).slice(0, 8))}</span></li>`).join('');
  if (!g.selected.length) return '<p class="settings-hint">No practice is switched on, so there is nothing to install.</p>';
  const head = `<p class="settings-hint">${g.installed_digest
    ? 'Installed and verified in this project.'
    : 'Not installed yet.'} Source: ${txt(g.selected[0].origin)}</p><ul class="dh-list">${list}</ul>`;
  if (g.installed_digest) return head;
  const plan = state.install;
  if (!plan) {
    return head + `<button type="button" class="btn-secondary" id="dh-fetch" data-dh="fetch">Download and show the install plan</button>
      <p class="settings-hint">Downloads that exact version and lists what would be written. It installs nothing. Your passcode is asked first.</p>`;
  }
  const chats = state.overview.chats;
  const picker = chats.length ? chatPicker(state, 'dh-install-chat') : '<p class="settings-hint">Open a chat in this project first: the install runs as a job in it.</p>';
  return head + `<div class="dh-box">
      <p><strong>Install plan</strong></p>
      <ul class="dh-list">
        <li>Writes ${plural(Object.keys(plan.lock.files).length, 'file', 'files')} (${Math.ceil(plan.disk_bytes / 1024)} KB) to <code>${txt(plan.destination)}</code></li>
        <li>Also writes <code>.clayrune/dev-harness/sources.lock.json</code> in the project</li>
        <li>No further downloads and no cost. It does not switch anything on.</li>
        ${plan.already_exists ? '<li>Files already exist there; changed files are never overwritten.</li>' : ''}
      </ul>
      ${picker}
      <div class="dh-actions">
        <button type="button" class="btn-add" id="dh-install" data-dh="install"${chats.length ? '' : ' disabled'}>Install</button>
        <button type="button" class="btn-secondary" id="dh-refresh" data-dh="refresh">Check again</button>
      </div></div>`;
}

function chatPicker(state, id) {
  return `<div class="dh-cap"><label class="settings-label" for="${id}">Report to chat</label>
    <select class="settings-input" id="${id}" data-dh="chat">${state.overview.chats.map((c) =>
      `<option value="${txt(c.session_id)}"${c.session_id === state.chat ? ' selected' : ''}>${txt(c.title)}</option>`).join('')}</select></div>`;
}

function toolList(state) {
  const pre = state.overview.prerequisites;
  const row = (good, label, missing) =>
    `<li><span class="dh-mark ${good ? 'dh-good' : 'dh-miss'}">${good ? 'Ready' : 'Missing'}</span> ${label}${good || !missing ? '' : ` <span class="settings-hint">${missing}</span>`}</li>`;
  const tools = state.overview.tools.map((t) => row(t.found,
    t.approved ? `${txt(t.recipe_id)} (approved as "${txt(t.id)}")` : txt(t.recipe_id),
    t.approved ? 'The approved program is not where it was.' : 'Not on this computer\'s PATH. It may still exist inside the project.')).join('');
  return `<ul class="dh-list">
      ${row(pre.folder, 'Code folder')}
      ${row(pre.git, 'Git repository')}
      ${row(pre.passcode, 'Dashboard passcode', 'You are asked to set one the first time you press Activate.')}
      ${row(state.overview.chats.length > 0, 'An open chat for check runs')}
    </ul>
    <p class="settings-hint">${state.overview.commands ? 'Approved check tools:' : 'Tools that could run a check. You only need the ones you choose.'} Clayrune installs none of them.</p>
    <ul class="dh-list">${tools || '<li class="settings-hint">None apply to the switched on practices.</li>'}</ul>`;
}

function commands(state) {
  return `<p class="settings-hint">The exact commands that may run, as JSON. Nothing runs until you press Activate and enter your passcode. Format: User Guide, "Engineering practices".</p>
    <label class="dh-sr" for="dh-commands">Check commands</label>
    <textarea class="settings-input dh-commands" id="dh-commands" data-dh="commands" rows="10" spellcheck="false"
      placeholder="${txt(COMMANDS_EXAMPLE)}">${txt(state.draft.commandsText)}</textarea>`;
}

function outcomes(label, map) {
  const items = Object.entries(map || {});
  if (!items.length) return '';
  return `<span class="settings-hint">${label}: ${items.map(([id, v]) =>
    `${txt(id)} ${txt((STATUS_WORDS[v && v.status] || (v && v.status) || '').toLowerCase())}`).join(', ')}</span>`;
}

function runRow(run) {
  const held = run.standards_hold === true;
  const what = run.kind === 'preview' ? 'Check run, holds nothing'
    : held ? 'Held from merging' : run.status === 'pending' ? 'Merge check' : 'Not held by these checks';
  return `<li class="dh-run${held ? ' dh-held' : ''}" data-run="${txt(run.run_id)}">
    <span class="dh-status dh-status-${txt(run.status)}">${txt(STATUS_WORDS[run.status] || run.status)}</span>
    <span>${what}</span>
    <span class="settings-hint">${txt(run.at ? new Date(run.at).toLocaleString() : '')}${run.code ? ` (${txt(run.code)})` : ''}</span>
    ${outcomes('Required', run.required)}${outcomes('Warnings', run.warnings)}
    ${run.measured_evidence_id ? '<span class="settings-hint">This run counts for Enforce.</span>' : ''}</li>`;
}

function runs(state) {
  const o = state.overview;
  const canRun = o.mode && o.mode !== 'off' && o.commands && !o.drift;
  const rows = o.runs.map(runRow).join('');
  return `${canRun ? `${o.chats.length ? chatPicker(state, 'dh-run-chat') : ''}
      <button type="button" class="btn-secondary" id="dh-run" data-dh="run"${o.chats.length && !state.watching ? '' : ' disabled'}>${state.watching ? 'Running...' : 'Run the checks now'}</button>`
    : '<p class="settings-hint">Runs become available after check commands are approved in Preview.</p>'}
    <ul class="dh-runs">${rows || '<li class="settings-hint">No runs yet.</li>'}</ul>
    ${o.unreadable_runs ? `<p class="settings-hint">${plural(o.unreadable_runs, 'stored result', 'stored results')} could not be read and is not shown.</p>` : ''}`;
}

function confirmBox(state) {
  const c = state.confirm;
  if (!c) return '';
  const names = (ids) => ids.map((id) => state.catalogue.practices[id]
    ? state.catalogue.practices[id].title : id);
  const losses = [
    ...names(c.review.protection_losses).map((n) => `${n}: not enforced as Required`),
    ...c.review.native_losses.map((id) => `Check "${id}": the approved required check changes or stops holding`),
  ];
  return `<div class="dh-box dh-confirm" id="dh-confirm" tabindex="-1">
    <p><strong>Switch to ${txt(MODE_WORDS[c.mode])}</strong></p>
    ${c.commands.length ? `<p class="settings-hint">These commands will be allowed to run:</p>
      <ul class="dh-list">${c.commands.map((argv) => `<li><code>${txt(argv.join(' '))}</code></li>`).join('')}</ul>` : ''}
    ${losses.length ? `<p class="settings-hint">What you give up compared with the profile or what is active now:</p>
      <ul class="dh-list dh-losses">${losses.map((l) => `<li>${txt(l)}</li>`).join('')}</ul>
      <label class="dh-practice-name"><input type="checkbox" id="dh-ack" data-dh="ack"${c.ack ? ' checked' : ''}>
        <span>I have read all ${losses.length} and accept them</span></label>` : ''}
    <div class="dh-actions">
      <button type="button" class="btn-add" id="dh-confirm-go" data-dh="confirm"${losses.length && !c.ack ? ' disabled' : ''}>Confirm with passcode</button>
      <button type="button" class="btn-secondary" id="dh-confirm-no" data-dh="cancel">Back</button>
    </div></div>`;
}

export function headerHtml(name) {
  return `<div class="mc-dialog-header"><span id="dh-heading">Engineering practices: ${txt(name)}</span>
    <button type="button" class="mc-dialog-close" id="dh-close" data-dh="close" aria-label="Close">&#10005;</button></div>
    <p class="dh-intro">${INTRO}</p>`;
}

export function bodyHtml(state) {
  const { overview: o, catalogue, draft } = state;
  const next = nextStep(o, catalogue, draft);
  const installed = sourcesDigest(o);
  const passed = o.runs.filter((r) => r.status === 'pass').length;
  return `<div class="dh-next" data-dh-next="${next.code}"><span class="dh-next-label">Next step</span><span>${txt(next.text)}</span></div>
    <p class="dh-now">Now: <strong>${txt(o.mode ? MODE_WORDS[o.mode] : 'Not set up')}</strong></p>
    ${o.draft_error ? `<p class="settings-hint">${txt(o.draft_error)}. It is ignored.</p>` : ''}
    ${section(state, 'setup', 'Profile and practices', `${Object.values(draft.practices).filter((s) => s.enabled).length} on`, profiles(state))}
    ${section(state, 'guidance', 'Guidance for agents', installed ? 'Installed' : 'Not installed', guidance(state))}
    ${section(state, 'tools', 'What is needed', '', toolList(state))}
    ${section(state, 'commands', 'Check commands', o.commands ? (o.drift ? 'Changed since approval' : 'Approved') : 'None yet', commands(state))}
    ${section(state, 'runs', 'Results', o.runs.length ? `${passed} of ${o.runs.length} passed` : '', runs(state))}`;
}

export function footerHtml(state) {
  const modes = ['off', 'preview', 'enforce'].map((m) =>
    `<label class="dh-mode"><input type="radio" name="dh-mode" id="dh-mode-${m}" data-dh="mode" value="${m}"${state.mode === m ? ' checked' : ''}> ${m[0].toUpperCase() + m.slice(1)}</label>`).join('');
  return `<div class="dh-message" role="status" aria-live="polite">${state.message
    ? `<span class="${state.message.error ? 'dh-error' : ''}">${txt(state.message.text)}</span>` : ''}</div>
    ${state.confirm ? '' : `<div class="dh-footer-row"><fieldset class="dh-modes"><legend class="dh-sr">Mode</legend>${modes}</fieldset>
      <button type="button" class="btn-add" id="dh-activate" data-dh="activate"${state.busy ? ' disabled' : ''}>${state.busy ? 'Working...' : 'Activate'}</button></div>`}
    ${confirmBox(state)}`;
}
