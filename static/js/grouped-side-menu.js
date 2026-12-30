import { destinations } from './side-menu-destinations.js';
import { destinationIcon, destinationRow, openSideMenuDirectory } from './side-menu-directory.js';
import { backFromPhoneChild, closePhoneChild, openedPhoneChild, openOverPhoneCaller, phoneChildIsProject, popPhoneChild, pushPhoneProject } from './side-menu-phone-back.js';
import { activeSubmenu, detachSubmenuScreen, openSubmenu, openSubmenuItem, resetSubmenu, showTourSubmenu,
  submenuEscape, submenuScreenClosed, submenuTextSaved, updateSubmenuTab } from './side-menu-submenu.js';

const modeKey = 'mc_side_menu';
const collapseKey = 'mc_side_menu_collapsed';
const twoMenus = '[data-grouped-menu]';
const byId = new Map(destinations.map(entry => [entry.id, entry]));
const phone = () => window.innerWidth <= 960;

function enabled() {
  return document.body.classList.contains('grouped-side-menu');
}

function menuButton(entry, drawer) {
  const row = drawer ? 'mobile-drawer-item' : 'sidebar-item';
  const icon = drawer ? 'mdi-icon' : 'si-icon';
  const svg = drawer ? 'mdi-svg' : 'si-svg';
  const label = drawer ? 'mdi-label' : 'si-label';
  const badge = entry.id === 'inbox' ? '<span class="side-menu-unread" hidden></span>' : '';
  const tooltip = drawer ? '' : ` title="${esc(entry.label)}"`;
  const submenu = !drawer && entry.opener === 'openSideMenuDirectory' ? ' aria-expanded="false" aria-controls="side-menu-submenu"' : '';
  return `<button type="button" class="${row} side-menu-button" data-nav="${entry.id}"
    aria-label="${esc(entry.label)}"${tooltip}${submenu} onclick="GroupedSideMenu.open('${entry.id}', this)">
    <span class="${icon}">${destinationIcon(entry.icon, svg)}</span><span class="${label}">${esc(entry.label)}</span>${badge}</button>`;
}

function renderMenu(host, drawer) {
  const rows = section => destinations.filter(entry => entry.section === section && entry.parent === null)
    .map(entry => menuButton(entry, drawer)).join('');
  host.innerHTML = `<div class="side-menu-scroll">
    ${rows('main')}
    <div class="side-menu-heading">Workspace</div>
    ${rows('workspace')}
    <div class="side-menu-heading">Recent projects</div>
    <div class="side-menu-projects" data-side-menu-projects></div>
  </div><div class="side-menu-bottom">${rows('shortcut')}${rows('bottom')}</div>`;
}

function renderDashboardLinks() {
  const host = document.getElementById('grouped-dashboard-links');
  host.innerHTML = ['import', 'incognito', 'usage'].map(id => {
    const entry = byId.get(id);
    return `<button type="button" class="side-menu-text-link${entry.visibility === 'phone' ? ' side-menu-phone-only' : ''}"
      data-destination="${id}" onclick="GroupedSideMenu.open('${id}', this)">${destinationIcon(entry.icon)}${esc(entry.label)}</button>`;
  }).join('');
}

// How much of the viewport's left the sidebar covers for a floating window.
function pagesEdge() {
  return enabled() && !phone() && document.body.classList.contains('surface-pages')
    ? document.getElementById('sidebar').offsetWidth : 0;
}

function setMode(mode, refreshSettings = true) {
  const grouped = mode === 'grouped';
  if (!grouped) resetSubmenu();
  document.body.classList.toggle('grouped-side-menu', grouped);
  const sidebar = document.getElementById('sidebar');
  const recent = document.getElementById('sidebar-projects');
  const desktop = sidebar.querySelector(twoMenus);
  const drawer = document.querySelector(`#mobile-drawer ${twoMenus}`);
  for (const el of [desktop, drawer, document.getElementById('grouped-dashboard-links'),
    document.getElementById('grouped-sidebar-toggle')]) el.hidden = !grouped;
  if (grouped && !desktop.firstElementChild) {
    renderMenu(desktop, false);
    renderMenu(drawer, true);
    renderDashboardLinks();
    if (sidebar.querySelector('.sidebar-nav [data-nav="settings"]')?.classList.contains('has-update')) {
      desktop.querySelector('[data-nav="settings"]').classList.add('has-update');
    }
  }
  const recentHome = grouped ? desktop.querySelector('[data-side-menu-projects]') : sidebar.querySelector('.sidebar-nav');
  if (recent.parentElement !== recentHome) recentHome.append(recent);
  renderSidebarProjects();
  if (grouped) {
    const unread = document.getElementById('sidebar-inbox-badge');
    syncUnread(unread.hidden ? '' : unread.textContent);
    setCollapsed(localStorage.getItem(collapseKey) === '1');
    syncActive();
  } else document.body.classList.remove('side-menu-collapsed');
  if (refreshSettings) {
    localStorage.setItem(modeKey, grouped ? 'grouped' : 'classic');
    if (document.getElementById('settings-body')) window._renderSettings();
  }
}

function setCollapsed(collapsed) {
  document.body.classList.toggle('side-menu-collapsed', collapsed);
  const button = document.getElementById('grouped-sidebar-toggle');
  button.setAttribute('aria-expanded', String(!collapsed));
  button.setAttribute('aria-label', collapsed ? 'Expand side menu' : 'Collapse side menu');
  button.title = button.getAttribute('aria-label');
}

function toggleCollapsed() {
  const collapsed = !document.body.classList.contains('side-menu-collapsed');
  setCollapsed(collapsed);
  localStorage.setItem(collapseKey, collapsed ? '1' : '0');
}

function syncProjects(projects) {
  if (!enabled()) return;
  const host = document.querySelector('#mobile-drawer [data-side-menu-projects]');
  host.innerHTML = projects.map(({ id, name, color }) => `<button type="button" class="mobile-drawer-item side-menu-button"
    data-project="${esc(id)}" onclick="GroupedSideMenu.openProject(this.dataset.project)">
    <span class="sp-dot" style="background:${color}"></span><span class="mdi-label">${esc(name)}</span></button>`).join('');
}

function syncUnread(unread) {
  document.querySelectorAll('.side-menu-unread').forEach(badge => {
    badge.hidden = !unread;
    badge.textContent = unread;
    badge.closest('button').setAttribute('aria-label', unread ? `Inbox, ${unread} unread` : 'Inbox');
  });
}

function syncActive() {
  if (!enabled()) return;
  const byModal = id => destinations.find(item => item.modal === id);
  const focused = openModals.get(focusedModalId);
  let entry = byModal(focusedModalId);
  if (!entry && focused && !focused.projectId) {
    const ordered = [...openModals].sort(([, a], [, b]) => b.zIndex - a.zIndex);
    const parent = ordered.find(([id, item]) => !item.minimized && byModal(id));
    if (parent) entry = byModal(parent[0]);
  }
  const id = _mcInboxOpen ? 'inbox' : activeSubmenu() || entry?.parent || entry?.id || 'dashboard';
  document.querySelectorAll(`${twoMenus} [data-nav]`).forEach(button => {
    const active = button.dataset.nav === id;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
}

function drawerOpened() {
  syncActive();
  document.querySelector(`#mobile-drawer ${twoMenus}`).inert = false;
  document.querySelector(`#mobile-drawer ${twoMenus} [aria-current="page"]`)?.focus({ preventScroll: true });
}

function drawerClosed() {
  const menu = document.querySelector(`#mobile-drawer ${twoMenus}`);
  if (menu) menu.inert = true;
}

// A drawer selection uses the drawer's history entry for the surface it opens.
// Swapping the sentinel avoids an asynchronous history.go followed by pushState.
function takeDrawer(target) {
  _closeMobileDrawerUI();
  if (!_mcDrawerHistoryActive) return;
  _mcDrawerHistoryActive = false;
  history.replaceState({ mc: target }, '');
  if (target === 'settings') _mcSettingsHistoryActive = true;
  else if (target === 'inbox') _mcInboxOpen = true;
  else if (target === 'modal') _mcModalHistoryActive = true;
  else _mcSurfaceOpen = true;
}

function openProject(id) {
  takeDrawer('modal');
  openProjectModal(id);
}

function open(id, source) {
  const entry = byId.get(id);
  if (!entry) return;
  if (source?.closest('#mobile-drawer')) {
    if (id === 'dashboard') closeMobileDrawer();
    else takeDrawer(id === 'settings' || id === 'inbox' ? id : 'surface');
  }
  const opener = phone() && entry.phoneOpener ? entry.phoneOpener : entry.opener;
  const launch = () => window[opener](...(entry.args || []));
  if (!phone() && source?.closest('#side-menu-submenu')) return openSubmenuItem(entry, source, launch);
  if (!phone() && opener === 'openSideMenuDirectory') return openSubmenu(entry, source);
  resetSubmenu();
  return openOverPhoneCaller(entry.modal, source, launch);
}

function actionButton(id) {
  const entry = byId.get(id);
  return `<button type="button" class="btn-header-action" data-destination="${id}"
    onclick="GroupedSideMenu.open('${id}', this)">${esc(entry.label)}</button>`;
}

function actionRow(id, hint, buttonLabel = byId.get(id).label) {
  const entry = byId.get(id);
  return `<div class="settings-row"><div><div class="settings-label">${esc(entry.label)}</div>
    <div class="settings-hint">${esc(hint)}</div></div>
    <button type="button" class="btn-dispatch" data-destination="${id}"
      onclick="GroupedSideMenu.open('${id}', this)">${esc(buttonLabel)}</button></div>`;
}

function backupRow() {
  return destinationRow(byId.get('backup'), "GroupedSideMenu.open('backup', this)");
}

function appearanceRow() {
  return `<div class="settings-row"><div><div class="settings-label" id="side-menu-label">Side menu</div>
    <div class="settings-hint">Organize the sidebar and phone menu on this device.</div></div>
    <div class="mc-seg" role="group" aria-labelledby="side-menu-label">
      <button type="button" class="${enabled() ? '' : 'active'}" aria-pressed="${!enabled()}" onclick="GroupedSideMenu.setMode('classic')">Classic</button>
      <button type="button" class="${enabled() ? 'active' : ''}" aria-pressed="${enabled()}" onclick="GroupedSideMenu.setMode('grouped')">Grouped</button>
    </div></div>`;
}

function paletteActions(close) {
  return destinations.map(entry => ({
    text: entry.label, terms: entry.aliases,
    icon: destinationIcon(entry.icon, 'menu-svg'),
    action: () => { close(); open(entry.id); },
  }));
}

// Shared by the tour and Learn. A child is a real rendered row. Before its
// parent is open, the next target is the parent or the phone menu button.
function target(id) {
  const entry = byId.get(id);
  const child = [...document.querySelectorAll(`[data-destination="${id}"]`)]
    .find(el => el.getClientRects().length && (!el.closest('.modal-window') || el.closest('.modal-window').classList.contains('focused')));
  if (child) return child;
  const root = entry.parent || id;
  if (phone() && !document.querySelector('#mobile-drawer.open')) return document.getElementById('mc-hamburger-btn');
  return document.querySelector(`${phone() ? '#mobile-drawer' : '#sidebar'} ${twoMenus} [data-nav="${root}"]`);
}

window.openSideMenuDirectory = id => phone() ? openSideMenuDirectory(id) : openSubmenu(byId.get(id));
window.GroupedSideMenu = {
  enabled, pagesEdge, setMode, toggleCollapsed, open, openProject, syncProjects, syncUnread, syncActive,
  actionButton, actionRow, backupRow, appearanceRow, paletteActions, target, drawerOpened, drawerClosed,
  openedPhoneChild, closePhoneChild, popPhoneChild, backFromPhoneChild, phoneChildIsProject, pushPhoneProject,
  detachSubmenuScreen, leaveSubmenu: resetSubmenu, submenuEscape, submenuScreenClosed, submenuTextSaved, updateSubmenuTab,
  showTourWork: () => showTourSubmenu(byId.get('work')),
};
if (localStorage.getItem(modeKey) === 'grouped') setMode('grouped', false);
