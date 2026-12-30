// Search and source filter for the "Bring in your existing projects" list (MC-1319).
// Pure: claude-import.js owns the state and the rendering.

const SOURCES = [['all', 'All'], ['claude', 'Claude Code'], ['codex', 'Codex']];

export const freshFilter = () => ({ text: '', source: 'all' });

export const isFiltering = (filter) => !!filter.text.trim() || filter.source !== 'all';

const sourcesOf = (candidate) => candidate.sources || ['claude'];

// Every typed word must appear somewhere, in any order.
export function matchesText(text, ...fields) {
  const haystack = fields.join('\n').toLowerCase();
  return text.toLowerCase().split(/\s+/).every((word) => haystack.includes(word));
}

export function isShown(candidate, filter) {
  return (filter.source === 'all' || sourcesOf(candidate).includes(filter.source))
    && matchesText(filter.text, candidate.name, candidate.path, candidate.about || '', candidate.clayrune_name || '');
}

export const searchBox = (filter) => `<label class="ci-search">
  <svg aria-hidden="true"><use href="#ic-search"/></svg>
  <input type="search" id="ci-search" value="${esc(filter.text)}" placeholder="Search by name or folder"
    aria-label="Search projects" autocomplete="off" spellcheck="false" oninput="claudeImportSearch(this.value)">
</label>`;

export function sourceFilter(candidates, filter) {
  const buttons = SOURCES.map(([id, label]) => {
    const count = candidates.filter((c) => isShown(c, { text: filter.text, source: id })).length;
    const on = filter.source === id;
    return `<button type="button" class="${on ? 'active' : ''}" aria-pressed="${on}" data-ci-focus="source:${id}"
      onclick="claudeImportSource('${id}')">${label} <span class="ci-tally">${count}</span></button>`;
  }).join('');
  return `<div class="mc-seg ci-source-filter" role="group" aria-label="Show projects from">${buttons}</div>`;
}
