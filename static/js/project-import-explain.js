// Explains moved chats, skipped folders and Claude account projects (MC-1319).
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
function continuedChats(data, filter) {
  if (filter.source === 'claude') return [];
  return (data.app_projects || []).filter((chat) => chat.reason === 'continued'
    && matchesText(filter.text, chat.name, chat.path, chat.into));
}

const line = (chat) => `<li><strong>${esc(chat.name)}</strong>: this chat continued in ${esc(chat.into)}, so add that instead. Its earlier files are in ${esc(chat.path)}</li>`;

export function explainMatches(data, filter) {
  if (!filter.text.trim()) return '';
  const hits = continuedChats(data, filter);
  return hits.length ? `<div class="ci-matches" role="status">Chats that continued in another folder
    <ul>${hits.map(line).join('')}</ul></div>` : '';
}

function skippedLine(skipped = {}) {
  const parts = Object.keys(SKIPPED).filter((key) => skipped[key] > 0)
    .map((key) => `${skipped[key]} ${SKIPPED[key][skipped[key] === 1 ? 0 : 1]}`);
  return parts.length ? `<p class="ci-skipped">Also left out of the folder history: ${esc(parts.join(', '))}.</p>` : '';
}

export function explainPanel(data, filter, open) {
  const parts = [];
  const moved = filter.text.trim() ? [] : continuedChats(data, filter);
  if (moved.length) parts.push(`<h4>Chats that continued in another folder</h4><ul>${moved.map(line).join('')}</ul>`);
  if (data.claude_app) {
    parts.push(`<h4>On the Claude app's Projects page</h4><p>Those projects are kept in your Claude account, not in
      folders on this computer. Clayrune cannot see their names or add them yet.</p>`);
  }
  parts.push(skippedLine(data.skipped));
  const body = parts.join('');
  if (!body) return '';
  return `<details class="ci-explain" ${open ? 'open' : ''} ontoggle="claudeImportExplain(this.open)">
    <summary data-ci-focus="explain">Don't see a project?
      <span class="ci-why">See why</span></summary>
    <div class="ci-explain-body">${body}</div></details>`;
}
