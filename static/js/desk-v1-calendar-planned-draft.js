// A draft can have a calendar date before it has a destination version.
import { cardLine } from './desk-v1-post-missing-card.js';

(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const dates = window.DeskV1CalendarDates;

  function when(family) {
    const date = family.plannedAt && new Date(family.plannedAt);
    return date && !isNaN(date) ? date : null;
  }

  function html(item, colors) {
    const { campaign, family } = item;
    const id = esc(family.id);
    // With an account chosen, a planned day has no time yet: say so, show none.
    const channels = window.DeskV1Store.state().channels;
    const versions = window.DeskV1ComposerChannels.versions(family);
    const day = dates.dayKey(item.when);
    const entries = versions.map((version) => ({ version: { ...version, publishAt: day },
      account: channels.find((c) => c.id === version.channelId), when: item.when }));
    return `<div class="desk-v1-cal-entry" style="--dc-campaign:${colors.get(campaign?.id ?? null)}"
      data-home-post="${id}" data-cal-preview-family="${id}">
      <button type="button" class="desk-v1-cal-chip" data-home-open-piece="${id}">
        ${family.kind === 'post' && !entries.length ? `<span class="desk-v1-cal-chip-time">${esc(dates.fmtTime(item.when))}</span>` : ''}
        <span class="desk-v1-cal-chip-title">${esc(family.title)}</span>
        <span class="dc-card-campaign">${esc(campaign?.plan?.title || (campaign ? 'Untitled campaign' : 'No campaign'))}</span>
        <span class="dc-status" data-home-status="draft">Draft</span>
        ${cardLine(family, entries.length ? entries : [{ when: item.when }])}
      </button>
      ${window.DeskV1CalendarPreview.button(family.title)}
      ${window.DeskV1AgentButton.html({ surface: 'piece', campaignId: campaign?.id, pieceId: family.id,
        projectId: family.projectId || campaign?.projectId, title: family.title, compact: true })}
      ${window.DeskV1PostActions.button(family)}
    </div>`;
  }

  window.DeskV1CalendarPlannedDraft = { when, html };
})();
