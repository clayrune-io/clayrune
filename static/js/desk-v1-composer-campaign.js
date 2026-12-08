const esc = (value) => window.esc(String(value ?? ''));
const store = () => window.DeskV1Store;
export const releaseNote = 'Add a campaign before scheduling or publishing. You can save this post or submit it for review without one.';

export function mountCampaign(host, draft, change) {
  host.innerHTML = `<h2>4. Campaign <small>optional · a label</small></h2>
    <details class="desk-v1-composer-campaign-menu"><summary data-composer-campaign></summary><div data-composer-campaign-options></div></details>
    <p data-composer-campaign-note role="status"></p>`;
  const menu = host.querySelector('details');
  const summary = menu.querySelector('summary');
  const options = menu.querySelector('[data-composer-campaign-options]');
  const note = host.querySelector('[data-composer-campaign-note]');
  function close() { menu.open = false; }
  menu.onkeydown = (event) => {
    if (event.key === 'Escape' && menu.open) { event.stopPropagation(); close(); summary.focus(); }
  };
  options.onclick = (event) => {
    const button = event.target.closest('[data-composer-campaign-choice]');
    if (!button || button.disabled) return;
    close();
    change(button.dataset.composerCampaignChoice || null);
    summary.focus({ preventScroll: true });
  };
  menu.addEventListener('focusout', (event) => {
    if (!menu.contains(event.relatedTarget)) close();
  });
  return () => {
    const all = store().state().campaigns;
    const colors = window.DeskV1CalendarHomeData.campaignColors(all);
    const labels = all.filter((campaign) => campaign.id === draft.campaignId ||
      (campaign.state !== 'archived' && (!draft.fam || campaign.projectId === draft.projectId)));
    const choice = all.find((campaign) => campaign.id === draft.campaignId);
    const name = (campaign) => campaign?.plan?.title || (campaign ? 'Untitled campaign' : 'No campaign');
    const swatch = (campaign) => `<span class="desk-v1-composer-swatch" style="--campaign-color:${colors.get(campaign?.id ?? null)}" aria-hidden="true"></span>`;
    summary.innerHTML = swatch(choice) + esc(name(choice));
    const disabled = draft.busy || draft.mediaBusy || draft.fam?.archivedAt ||
      window.DeskV1ComposerChannels.versions(draft.fam).some(window.DeskV1ComposerChannels.sent);
    summary.setAttribute('aria-disabled', String(!!disabled));
    summary.onclick = (event) => { if (disabled) event.preventDefault(); };
    if (disabled) close();
    options.innerHTML = [null, ...labels].map((campaign) => `<button type="button" data-composer-campaign-choice="${esc(campaign?.id)}"
      aria-pressed="${(campaign?.id ?? null) === draft.campaignId}" ${disabled ? 'disabled' : ''}>${swatch(campaign)}${esc(name(campaign))}</button>`).join('');
    note.textContent = draft.campaignNotice || '';
  };
}

// A move can withdraw release and its slot, so it cannot recreate approval via Undo.
export async function persistCampaign(draft) {
  const fam = draft.fam;
  if ((fam.campaignId ?? null) === draft.campaignId) return;
  if (store().live()) {
    const updated = await store().api('PATCH', '/api/desk/pieces/' + encodeURIComponent(fam.id), { campaign_id: draft.campaignId });
    Object.assign(fam, updated);
  } else {
    fam.campaignId = draft.campaignId;
    for (const version of fam.versions) {
      if (['approved', 'scheduled'].includes(version.state)) version.state = 'needs_review';
      delete version.approved;
      delete version.manual;
      delete version.slotId;
    }
  }
}
