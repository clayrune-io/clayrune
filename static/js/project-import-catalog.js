// App projects which have no checkbox in Bring in projects.
import { isShown } from './project-import-search.js';

const BLOCKED = {
  missing: 'Its folder no longer exists',
  home_or_root: 'Clayrune cannot add your home folder or a whole drive',
  worktree: 'Its folder is a Clayrune agent worktree',
  install_dir: 'Its folder is inside the Clayrune install folder',
  clayrune_data: 'Its folder is used to store Clayrune data',
  temp: 'Its folder is temporary',
  claude_working: 'Its folder is used by the Claude app',
  system_dir: 'Its folder is used by Windows',
};

export const catalogProjects = (data) => (data.app_projects || [])
  .filter((project) => project.reason !== 'continued')
  .map((project) => ({ ...project, sources: ['codex'] }));

function projectStatus(project) {
  if (project.reason === 'registered') {
    return project.clayrune_name && project.clayrune_name !== project.name
      ? `Already in Clayrune as ${project.clayrune_name}` : 'Already in Clayrune';
  }
  if (project.reason === 'chatgpt_account') return 'In your ChatGPT account, with no folder on this computer';
  return BLOCKED[project.reason] || 'Its folder cannot be added';
}

export function renderProjectCatalog(projects, filter) {
  const shown = projects.filter((project) => isShown(project, filter));
  if (!shown.length) return '';
  return `<section class="ci-catalog" aria-label="Other projects from the Codex app">
    <h3>Other projects from the Codex app (${shown.length})</h3>
    <ul class="ci-catalog-list" tabindex="0" aria-label="Codex app project statuses">${shown.map((project) => `
      <li class="ci-catalog-row">
        <div class="ci-catalog-info">
          <strong>${esc(project.name)}</strong>
          <span>${esc(projectStatus(project))}</span>
        </div>
        ${project.clayrune_id && typeof window.openProjectModal === 'function'
          ? `<button type="button" class="ci-link" aria-label="Open ${esc(project.clayrune_name || project.name)}"
              onclick="openImportCatalogProject(this, '${jsAttr(project.clayrune_id)}')">Open</button>` : ''}
      </li>`).join('')}
    </ul></section>`;
}

window.openImportCatalogProject = (button, id) => {
  window.openProjectModal(id);
  // Setup normally sits above project windows. Raise the modal layer while
  // the project opened from setup has focus, then return to the same step.
  if (button.closest('.ci-setup')) openModals.get(id)?.element.classList.add('ci-catalog-project');
};
