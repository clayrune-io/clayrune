// Says why a project the user sees in the Codex, ChatGPT or Claude app is not in
// the import list (MC-1319). `app_projects` comes from mc/desktop_app_projects.py.
import { matchesText } from './project-import-search.js';

const SKIPPED = {
  missing: ['folder that no longer exists', 'folders that no longer exist'],
  registered: ['already in Clayrune', 'already in Clayrune'],
  worktree: ['Clayrune agent worktree', 'Clayrune agent worktrees'],
  install_dir: ['Clayrune install folder', 'Clayrune install folders'],
  home_or_root: ['home or root folder', 'home or root folders'],
  no_cwd: ['unreadable history entry', 'unreadable history entries'],
  clayrune_data: ['Clayrune data folder', 'Clayrune data folders'],
  temp: ['temporary folder', 'temporary folders'],
  claude_working: ['Claude app working folder', 'Claude app working folders'],
  system_dir: ['Windows system folder', 'Windows system folders'],
  codex_exec: ['folder with only scripted Codex runs', 'folders with only scripted Codex runs'],
  codex_empty_chat: ['empty Codex chat folder', 'empty Codex chat folders'],
};
// The same reasons, worded for one named project.
const BLOCKED = {
  missing: 'its folder no longer exists',
  home_or_root: 'it is your whole home folder or a whole drive',
  worktree: 'it is a Clayrune agent worktree',
  install_dir: 'it is inside the Clayrune install folder',
  clayrune_data: 'it is a Clayrune data folder',
  temp: 'it is a temporary folder',
  claude_working: 'it is a Claude app working folder',
  system_dir: 'it is a Windows system folder',
};

const notListed = (data) => data.app_projects || [];

function why(project) {
  if (project.reason === 'registered') {
    return project.clayrune_name && project.clayrune_name !== project.name
      ? `already in Clayrune as ${project.clayrune_name}` : 'already in Clayrune';
  }
  if (project.reason === 'continued') {
    return `this chat continued in ${project.into}, so add that instead. Its earlier files are in ${project.path}`;
  }
  if (project.reason === 'chatgpt_account') return 'in your ChatGPT account, with no folder on this computer';
  return BLOCKED[project.reason] || 'its folder cannot be used';
}

const line = (project) => `<li><strong>${esc(project.name)}</strong>: ${esc(why(project))}</li>`;

// Shown under the list while searching, so a name typed from the app gets an answer.
export function explainMatches(data, text) {
  if (!text.trim()) return '';
  const hits = notListed(data).filter((p) => matchesText(text, p.name, p.path || '', p.clayrune_name || '', p.into || ''));
  return hits.length ? `<div class="ci-matches" role="status">Found in your apps, but not available to add:
    <ul>${hits.map(line).join('')}</ul></div>` : '';
}

function skippedLine(skipped = {}) {
  const parts = Object.keys(SKIPPED).filter((key) => skipped[key] > 0)
    .map((key) => `${skipped[key]} ${SKIPPED[key][skipped[key] === 1 ? 0 : 1]}`);
  return parts.length ? `<p class="ci-skipped">Also left out of the folder history: ${esc(parts.join(', '))}.</p>` : '';
}

export function explainPanel(data, open) {
  const local = notListed(data).filter((p) => p.reason !== 'chatgpt_account');
  const account = notListed(data).filter((p) => p.reason === 'chatgpt_account');
  const parts = [];
  if (local.length) parts.push(`<h4>In the Codex app</h4><ul>${local.map(line).join('')}</ul>`);
  if (account.length) {
    parts.push(`<h4>In your ChatGPT account</h4><p>These have no folder on this computer, so they cannot be added yet:
      ${esc(account.map((p) => p.name).join(', '))}.</p>`);
  }
  if (data.claude_app) {
    parts.push(`<h4>On the Claude app's Projects page</h4><p>Those projects are kept in your Claude account, not in
      folders on this computer. Clayrune cannot see their names or add them yet.</p>`);
  }
  parts.push(skippedLine(data.skipped));
  const body = parts.join('');
  if (!body) return '';
  const count = notListed(data).length;
  return `<details class="ci-explain" ${open ? 'open' : ''} ontoggle="claudeImportExplain(this.open)">
    <summary data-ci-focus="explain">Don't see a project?${count ? ` ${count} from your apps ${count === 1 ? 'is' : 'are'} not listed.` : ''}
      <span class="ci-why">See why</span></summary>
    <div class="ci-explain-body">${body}</div></details>`;
}
