import { connected } from './desk-v1-composer-accounts.js';

const steps = {
  connect: { action: 'connect', label: '+ Connect', line: 'Connect an account to write your first post.',
    guidance: 'Connect an account and you can write your first post here.' },
  post: { action: 'post', label: '+ New post', line: 'Write your first post.',
    guidance: 'Your account is connected. Choose New post to write your first post.' },
};

function hasAccount(workspace) {
  return workspace.channels.some(connected);
}

function step(workspace) {
  if (workspace.families.some((family) => !family.suggestion) ||
      workspace.campaigns.some((campaign) => window.DeskV1Slots.list(campaign).length)) return null;
  return hasAccount(workspace) ? steps.post : steps.connect;
}

function openConnect(returnToCalendar) {
  window.DeskV1AddService.reset();
  window.DeskV1ConnTiles.select('add');
  window.deskV1Nav('connections', { returnToCalendar });
  document.querySelector('#desk-v1-body [data-conn-detail="add"]')?.scrollIntoView({ block: 'nearest' });
}

function html(next) {
  return next ? `<div class="dc-first-run" data-home-first-run="${next.action}">
    <p id="dc-first-run-line">${next.line}</p>
    <button type="button" data-home-first-action aria-describedby="dc-first-run-line">${next.label}</button>
  </div>` : '';
}

function bind(root, next, calendarHome) {
  if (root.id === 'desk-v1-body') window.DeskV1AgentBar.firstRun(next?.guidance);
  const button = root.querySelector('[data-home-first-action]');
  if (!button) return;
  button.onclick = next === steps.connect ? () => openConnect(true) : () => {
    const day = window.DeskV1CalendarDates.dayKey(new Date());
    window.DeskV1Composer.open(null, null, { calendarHome, day });
  };
}

function accountsUpdated(body) {
  // Back can leave Connections while its account read is still in flight.
  if (body.querySelector('[data-home-first-run="connect"]') && hasAccount(window.DeskV1Store.state())) {
    window.deskV1Render();
  }
}

window.DeskV1CalendarFirstRun = { step, hasAccount, openConnect, html, bind, accountsUpdated };
