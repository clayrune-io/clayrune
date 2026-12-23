// Assignment uses the same order and CSS tokens in mc/project_colors.py.
export const COLOR_PRESETS = [
  ['Orange', 'project-orange', 'project-orange-dim'],
  ['Green', 'green-text', 'green-dim'],
  ['Purple', 'purple-text', 'purple-dim'],
  ['Teal', 'project-teal', 'project-teal-dim'],
  ['Gold', 'amber-text', 'amber-dim'],
  ['Magenta', 'project-magenta', 'project-magenta-dim'],
  ['Olive', 'project-olive', 'project-olive-dim'],
  ['Cyan', 'project-cyan', 'project-cyan-dim'],
  ['Indigo', 'project-indigo', 'project-indigo-dim'],
  ['Copper', 'project-copper', 'project-copper-dim'],
  ['Plum', 'project-plum', 'project-plum-dim'],
  ['Lime', 'project-lime', 'project-lime-dim'],
  ['Gray', 'text-dim', 'surface3'],
  ['Blue', 'accent', 'accent-dim'],
].map(([label, color, bg]) => ({ label, color: `var(--${color})`, bg: `var(--${bg})` }));

export function paintProjectAccent(el, color) {
  if (color) el.style.setProperty('--project-accent', color);
  else el.style.removeProperty('--project-accent');
}

export function projectIdentityAttrs(project) {
  const color = project.modal_color?.color;
  return `data-project-identity="${esc(project.id)}"${color ? ` style="--project-accent:${esc(color)}"` : ''}`;
}

export function projectIconHTML(project) {
  const emoji = (project.emoji || '').trim();
  const initial = Array.from((project.name || project.id || '').trim())[0] || '?';
  return `<span class="project-chat-icon${emoji ? '' : ' project-chat-initial'}" aria-hidden="true">${esc(emoji || initial.toUpperCase())}</span>`;
}

export function projectChatCueHTML(project) {
  const name = esc(project.name || project.id);
  return `<span class="project-chat-cue" title="${name}">${projectIconHTML(project)}<span>${name}</span></span>`;
}

function repaintProjectIdentity(id, { color, bg }) {
  const project = allProjects.find(p => p.id === id);
  if (project) project.modal_color = { color, bg };
  for (const el of document.querySelectorAll('[data-project-identity]')) {
    if (el.dataset.projectIdentity === id) paintProjectAccent(el, color);
  }
}

// Pop-outs load the same SPA in another window. A confirmed menu change should
// repaint their visible chat before the next fetch or conversation redraw.
const colorChanges = typeof window.BroadcastChannel === 'function'
  ? new BroadcastChannel('mc-project-color') : null;
colorChanges?.addEventListener('message', ({ data }) => {
  if (typeof data?.id === 'string' && typeof data?.color === 'string') repaintProjectIdentity(data.id, data);
});

export function applyProjectColor(id, color, bg) {
  repaintProjectIdentity(id, { color, bg });
  colorChanges?.postMessage({ id, color, bg });
}
