import { defaultProject } from './desk-v1-composer-project.js';

function open(kind, campaign, { day, projectId } = {}) {
  window.deskV1Nav('intake', { kind, day, campaignId: campaign?.id ?? null,
    projectId: defaultProject(campaign, null, projectId) });
}

function render(el, params) {
  const workspace = window.DeskV1Store.state();
  const { campaignId, projectId, day, familyId } = params;
  const campaign = workspace.campaigns.find((item) => item.id === campaignId);
  const scope = campaign || { id: null, projectId, plan: {} };
  const family = workspace.families.find((item) => item.id === familyId);
  const plannedAt = day ? window.DeskV1CalendarDates.noonOn(day).toISOString() : family?.plannedAt;
  if (!scope.projectId) {
    el.textContent = 'Choose a project to start this draft.';
    return;
  }
  window.DeskV1WhatIntake.mount(el, params, scope, plannedAt, family);
}

window.DeskV1CalendarIntake = { open, render };
