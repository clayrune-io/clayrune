// The chat list beside "Main chat and threads" on a wide window: one line per
// thread, under the name the thread view gives it. Runs nobody typed in are in
// the Chats list, and under their person only while there is something to follow.
// The classic view does not use this file.
//
// conversation.js still draws the rows; this decides which rows, their titles
// and which are left out. The thread names arrive with the timeline feed, after the
// list is first drawn, so the last known ones are kept per project.
import { timelineEnabled, timelineRun } from './agent-timeline.js';

const store = 'mc_thread_names:';
const cache = new Map();
const openFolds = new Set();

export const railSlim = () => timelineEnabled() && window.innerWidth > 960;

function namesOf(project) {
  if (!cache.has(project)) {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(store + project)) || {}; }
    catch (e) { console.error('[rail-threads] saved names unreadable', e); }
    cache.set(project, saved);
  }
  return cache.get(project);
}

const nameFor = (project, c) => {
  const names = namesOf(project);
  return names[c.claude_session_id] || names[c.mc_session_id] || '';
};

export const railTitle = (project, c) => railSlim() ? nameFor(project, c)?.title || '' : '';
export const railTime = text => railSlim() ? String(text || '').replace(/ ago$/, '') : text || '';
const isMain = (project, c) => !!nameFor(project, c)?.main;

// A resumed chat keeps its session id across several transcripts. The thread
// view shows it once, so the list does too: the newest transcript stands for it.
export function onePerSession(convos) {
  if (!railSlim()) return convos;
  const newest = new Map();
  for (const c of convos) {
    const had = newest.get(c.mc_session_id);
    if (c.mc_session_id && (!had || (c.mtime || 0) > (had.mtime || 0))) newest.set(c.mc_session_id, c);
  }
  return convos.filter(c => !c.mc_session_id || newest.get(c.mc_session_id) === c);
}

// Nobody typed in it: a timer or another agent started it. The thread view knows
// first when somebody has, and then it is a thread.
export const automaticRun = (project, c) => !c.human_joined && !!c.trigger_type
  && c.trigger_type !== 'manual' && !nameFor(project, c);

const isOpen = (project, c) => {
  const open = timelineRun(project);
  return !!open && (c.mc_session_id === open || c.claude_session_id === open);
};

// `shown(c)` is false for a chat the user hid. A hidden chat the user asked to
// see again stays in the plain list, where the reveal is visible. `live(c)` is
// true while a chat works or waits for an answer; `runs` counts those left out.
export function railThreads(project, all, shown, revealed, live) {
  const sessions = onePerSession(all);
  const rows = sessions.filter(c => !automaticRun(project, c) || live(c) || isOpen(project, c));
  const hiddenPool = rows.filter(c => !shown(c));
  const threads = revealed ? [...rows] : rows.filter(shown);
  threads.sort((a, b) => Number(isMain(project, b)) - Number(isMain(project, a)));
  return { threads, hiddenPool, runs: sessions.length - rows.length };
}

export const runsInChatsHTML = (project, runs) => !runs ? '' : `<div class="rail-runs-note">${runs === 1
  ? '1 chat started by a timer or another agent is' : `${runs} chats started by a timer or another agent are`} in
  <button type="button" onclick="setRailMode('${window.jsAttr(project)}','chats')">Chats</button>.</div>`;

// Scheduled runs, at the end of the Chats list.
export function railRunsHTML(key, runs, rowHTML) {
  if (!runs.length) return '';
  const rows = runs.map(rowHTML).join('');
  const open = openFolds.has(key) || /class="conv-row[^"]* active"/.test(rows);
  return `<details class="rail-runs" data-fold="${esc(key)}"${open ? ' open' : ''}>
    <summary>Scheduled runs<span class="rail-runs-count">${runs.length}</span></summary>
    <div class="conv-list">${rows}</div>
  </details>`;
}

// `toggle` does not bubble, and it also fires for a fold drawn open.
document.addEventListener('click', event => {
  const fold = event.target.closest?.('.rail-runs > summary')?.parentElement;
  if (!fold) return;
  if (fold.open) openFolds.delete(fold.dataset.fold);
  else openFolds.add(fold.dataset.fold);
});

// Called with every feed. Keeps the names and corrects the rows on screen, which
// may have been drawn before the names were known.
export function nameRailThreads(state, rail) {
  const names = namesOf(state.project);
  let changed = false;
  for (const topic of state.topics) {
    if (topic.run) continue;
    const main = topic.id === state.mainId;
    const title = main ? 'Main chat' : topic.title;
    for (const id of [topic.native_id, topic.session]) {
      if (!id || (names[id]?.title === title && !!names[id].main === main)) continue;
      names[id] = main ? { title, main } : { title };
      changed = true;
    }
  }
  if (changed) {
    try { localStorage.setItem(store + state.project, JSON.stringify(names)); }
    catch (e) { console.error('[rail-threads] names not saved', e); }
  }
  if (!rail || !railSlim()) return;
  for (const row of rail.querySelectorAll('.conv-row:not(.channel-row)')) {
    const known = names[row.dataset.csid] || names[row.dataset.mcsid];
    const label = known && row.querySelector('.conv-label');
    if (!label) continue;
    if (label.textContent !== known.title) {
      label.textContent = known.title;
      row.title = known.title;
    }
    const list = row.parentElement;
    if (known.main && row.closest('.channel-expanded') && list.firstElementChild !== row) list.prepend(row);
  }
}
