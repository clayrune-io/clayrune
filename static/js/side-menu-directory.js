import { destinations } from './side-menu-destinations.js';

export const destinationIcon = (name, css = '') =>
  `<svg class="${css}" aria-hidden="true"><use href="#ic-${name}"/></svg>`;

export function destinationRow(entry, action) {
  return `<button type="button" class="settings-list-row" data-destination="${entry.id}" onclick="${action}">
    <span class="settings-list-ico">${destinationIcon(entry.icon, 'side-menu-glyph')}</span>
    <span class="settings-list-txt"><span class="settings-list-title">${esc(entry.label)}</span>
      <span class="settings-list-sub">${esc(entry.hint)}</span></span>
    <span class="settings-list-chev" aria-hidden="true">›</span>
  </button>`;
}

export function destinationGroups(id, renderRow) {
  const sections = new Map();
  for (const child of destinations.filter(item => item.parent === id)) {
    if (!sections.has(child.section)) sections.set(child.section, []);
    sections.get(child.section).push(child);
  }
  return [...sections].map(([label, children]) => `<section class="side-directory-section">
    <h3>${esc(label)}</h3><div class="settings-group">${children.map(renderRow).join('')}</div></section>`);
}

export function openSideMenuDirectory(id) {
  const entry = destinations.find(item => item.id === id && item.opener === 'openSideMenuDirectory');
  if (!entry) return;
  const modalId = entry.modal;
  const existing = openModals.get(modalId);
  if (existing) {
    if (existing.minimized) restoreModal(modalId);
    focusModal(modalId);
    return;
  }

  const groups = destinationGroups(id, child => destinationRow(child, `GroupedSideMenu.open('${child.id}', this)`));
  const middle = Math.ceil(groups.length / 2);

  const win = document.createElement('div');
  win.className = 'modal-window side-directory';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  _clampModalSize(content, 800);
  content.innerHTML = `<div class="modal-header side-directory-header">
    <span class="side-directory-title">${esc(entry.label)}</span>
    <div class="modal-window-controls">
      <button class="modal-minimize" onclick="minimizeModal('${modalId}')" title="Minimize">&#x2015;</button>
      <button class="modal-close" onclick="closeModalById('${modalId}')" title="Close" aria-label="Close">&#10005;</button>
    </div>
  </div>
  <div class="side-directory-body">
    <button type="button" class="side-directory-home" onclick="mcModalHeaderBack('${modalId}')">‹ Home</button>
    <div class="side-directory-groups"><div>${groups.slice(0, middle).join('')}</div><div>${groups.slice(middle).join('')}</div></div>
  </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: nextModalZ, title: entry.label });
  centerModalElement(win);
  focusModal(modalId);
  content.querySelector('.settings-list-row')?.focus({ preventScroll: true });
}
