// Archiving a campaign where a person looks for it, and where it goes afterwards:
//   mount()     the last card of the campaign panel: Archive, or Restore
//   railHTML()  the archived campaigns, folded under the calendar's campaign list
//   posts()     an archived campaign's posts on the calendar: what was sent stays,
//               the rest moves to Archived with it
// The write, its confirm sheet and its Undo are desk-v1-campaign.js.
// Window-bridged module, no `import` (ground rule 1).
(function () {
  const archived = (campaign) => campaign?.state === 'archived';

  // A campaign nobody has used yet is deleted, not archived: the panel's top has that.
  function mount(host, campaign, changed) {
    if (!archived(campaign) && !window.deskV1CampaignInUse(campaign)) { host.hidden = true; return; }
    host.hidden = false;
    const off = archived(campaign);
    host.innerHTML = `<div class="dc-campaign-section-head"><h3>${off ? 'Archived' : 'Archive'}</h3>
        <button type="button" data-stop-campaign>${off ? 'Restore campaign' : 'Archive campaign'}</button></div>
      <p>${off ? 'Nothing goes out from this campaign. Its results are kept.'
        : 'For a campaign you are done with. It leaves your campaign list, nothing more goes out, and its results are kept.'}</p>`;
    host.querySelector('[data-stop-campaign]').onclick = () => (off ? window.deskV1RestoreCampaign : window.deskV1ConfirmArchiveCampaign)(campaign, changed);
  }

  function railHTML(campaigns, open, choice) {
    const list = campaigns.filter(archived);
    if (!list.length) return '';
    return `<button type="button" class="dc-archived-campaigns" data-home-archived-campaigns aria-expanded="${!!open}">Archived campaigns (${list.length}) ${open ? '▴' : '▾'}</button>
      ${open ? list.map(choice).join('') : ''}`;
  }
  function bindRail(root, state, repaint) {
    const button = root.querySelector('[data-home-archived-campaigns]');
    if (button) button.onclick = () => { state.archivedCampaignsOpen = !state.archivedCampaignsOpen; repaint(); };
  }

  const posts = (campaign, versions) => (archived(campaign) ? versions.filter(window.DeskV1ComposerChannels.sent) : versions);

  window.DeskV1CampaignArchive = { archived, mount, railHTML, bindRail, posts };
})();
