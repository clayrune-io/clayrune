import { destinationGroups, destinationRow } from './side-menu-directory.js';

const desktop = matchMedia('(min-width: 961px)');
let panel;
let trigger;
let attached;
let openedAtZ;

// Each edited field's text before the user changed it, by window. Editors load
// their text through `.value`, so defaultValue cannot tell what is unsaved.
const editedFields = new WeakMap();
const passing = 'select, [type=search], [type=checkbox], [type=radio], [type=range], [type=password], [data-mc-masked], [placeholder^="Search" i]';
const textOf = field => field.value ?? field.textContent;
function noteEdit(event) {
  const field = event.target;
  const win = field.closest?.('.modal-window');
  if (!win || field.matches(passing)) return;
  if (!editedFields.has(win)) editedFields.set(win, new Map());
  const fields = editedFields.get(win);
  // Date and time pickers change without a beforeinput event.
  if (!fields.has(field)) fields.set(field, event.type === 'beforeinput' ? textOf(field) : field.defaultValue);
}
document.addEventListener('beforeinput', noteEdit, true);
document.addEventListener('input', noteEdit, true);

const hasUnsavedText = win => [...editedFields.get(win) || []]
  .some(([field, before]) => win.contains(field) && textOf(field) !== before);

export function submenuTextSaved(field, saved) {
  editedFields.get(field.closest('.modal-window'))?.set(field, saved);
}

// Another item is taking this screen's place. Closing would destroy text the
// user has not saved, so that screen waits in the tray instead.
function releaseAttached() {
  const { id, win, row } = attached;
  if (!hasUnsavedText(win)) { closeModalById(id); return; }
  const label = row.querySelector('.settings-list-title').textContent;
  minimizeModal(id);
  showToast(`${label} is minimized with your unsaved text. Choose it again to continue.`);
}

export const activeSubmenu = () => trigger?.dataset.nav;

// Leaving for another part of the app removes the column, which would cover it.
// The screen stays open behind as an ordinary window, as in Classic.
export function resetSubmenu() {
  if (attached) detachSubmenuScreen(attached.id);
  closeSubmenu();
}

function closeSubmenu(returnFocus = false) {
  if (!panel) return;
  if (attached) {
    releaseAttached();
    if (attached) return;
  }
  panel.remove();
  panel = null;
  trigger.setAttribute('aria-expanded', 'false');
  if (returnFocus) trigger.focus({ preventScroll: true });
  trigger = null;
  window.GroupedSideMenu.syncActive();
}

export function openSubmenu(entry, source, focusRows = true) {
  if (!entry || !desktop.matches || !window.GroupedSideMenu.enabled()) return;
  if (activeSubmenu() === entry.id) {
    if (source === trigger) closeSubmenu(true);
    else if (focusRows) panel.querySelector('button').focus({ preventScroll: true });
    return;
  }
  closeSubmenu();
  if (panel) return; // The attached screen declined to close.

  trigger = document.querySelector(`#sidebar [data-grouped-menu] [data-nav="${entry.id}"]`);
  panel = document.createElement('nav');
  panel.id = 'side-menu-submenu';
  panel.className = 'side-menu-submenu';
  panel.setAttribute('aria-labelledby', 'side-menu-submenu-title');
  panel.innerHTML = `<h2 id="side-menu-submenu-title">${esc(entry.label)}</h2>${
    destinationGroups(entry.id, child => destinationRow(child, `GroupedSideMenu.open('${child.id}', this)`)).join('')
  }`;
  panel.addEventListener('keydown', moveFocus);
  document.body.append(panel);
  openedAtZ = nextModalZ;
  trigger.setAttribute('aria-expanded', 'true');
  window.GroupedSideMenu.syncActive();
  if (focusRows) panel.querySelector('button').focus({ preventScroll: true });
}

export function showTourSubmenu(entry) {
  const previous = panel;
  openSubmenu(entry, null, false);
  const tourPanel = panel;
  return () => {
    if (panel === tourPanel && panel !== previous && !attached) closeSubmenu();
  };
}

function moveFocus(event) {
  const rows = [...panel.querySelectorAll('button')];
  const index = rows.indexOf(event.target);
  const next = {
    ArrowDown: (index + 1) % rows.length,
    ArrowUp: (index - 1 + rows.length) % rows.length,
    Home: 0,
    End: rows.length - 1,
  }[event.key];
  if (index < 0 || next === undefined) return;
  event.preventDefault();
  rows[next].focus();
}

export function openSubmenuItem(entry, row, launch) {
  if (attached && attached.id !== entry.modal) {
    releaseAttached();
    if (attached) { attached.row.focus({ preventScroll: true }); return; }
  }

  const existing = openModals.get(entry.modal);
  let result;
  if (!existing) {
    // These openers mount synchronously. Their data loads continue in place.
    result = launch();
  } else {
    if (existing.snap) unSnap(entry.modal);
    if (entry.modal === '__extensions' && !existing.element.querySelector(`.ext-tab.active[data-tab="${entry.id}"]`)) {
      switchExtTab(entry.id);
    }
    if (existing.minimized) restoreModal(entry.modal);
    else focusModal(entry.modal);
  }
  const win = openModals.get(entry.modal)?.element;
  if (!win) return result;

  attached?.row.removeAttribute('aria-current');
  attached = { id: entry.modal, win, row };
  win.classList.add('side-menu-attached');
  row.setAttribute('aria-current', 'true');
  win.querySelector('.modal-close')?.focus({ preventScroll: true });
  return result;
}

export function updateSubmenuTab(tab) {
  if (attached?.id !== '__extensions') return;
  const row = panel.querySelector(`[data-destination="${tab}"]`);
  if (!row) return;
  attached.row.removeAttribute('aria-current');
  attached.row = row;
  row.setAttribute('aria-current', 'true');
}

export function submenuScreenClosed(id) {
  if (attached?.id !== id) return;
  const { row } = attached;
  attached = null;
  row.removeAttribute('aria-current');
  row.focus({ preventScroll: true });
}

// CSS positions the attachment without overwriting its ordinary geometry.
// A manual move or resize starts from the pixels the user is looking at.
export function detachSubmenuScreen(id, keepPosition = false) {
  if (!attached || attached.id !== id) return;
  const { win, row } = attached;
  const rect = keepPosition ? win.getBoundingClientRect() : null;
  win.classList.remove('side-menu-attached');
  if (rect) {
    win.style.left = `${rect.left}px`;
    win.style.top = `${rect.top}px`;
    const content = win.querySelector(':scope > .modal-content');
    content.style.width = `${rect.width}px`;
    content.style.height = `${rect.height}px`;
  }
  row.removeAttribute('aria-current');
  attached = null;
}

export function submenuEscape() {
  if (!panel) return false;
  // A dialog opened on top of the current item gets its normal Escape first.
  if (focusedModalId?.startsWith('__') && focusedModalId !== attached?.id
      && !panel.contains(document.activeElement)
      && openModals.get(focusedModalId)?.zIndex >= openedAtZ) return false;
  if (attached) closeModalById(attached.id);
  else closeSubmenu(true);
  return true;
}

// A drag that detaches an item can also produce a click on mouseup. Use the
// start of the interaction so that releasing a dragged screen keeps its menu.
document.addEventListener('pointerdown', event => {
  if (event.button !== 0 || !panel || attached || panel.contains(event.target) || event.target.closest(
    '#sidebar [aria-controls="side-menu-submenu"], #grouped-sidebar-toggle, #wt-overlay'
  )) return;
  closeSubmenu();
}, true);

desktop.addEventListener('change', () => {
  if (!desktop.matches) resetSubmenu();
});
