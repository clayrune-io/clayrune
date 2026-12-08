// Pending proposals never use post controls, even when they have a date.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const dates = window.DeskV1CalendarDates;
  const store = () => window.DeskV1Store;

  function select(workspace, state) {
    const groups = new Map();
    const campaigns = new Map(workspace.campaigns.map((campaign) => [campaign.id, campaign]));
    for (const family of workspace.families) {
      const { suggestion, campaignId } = family;
      const campaign = campaigns.get(campaignId);
      if (!suggestion || !campaign || state.excludedCampaigns.has(campaignId)
        || state.excludedAccounts.has(suggestion.channelId)) continue;
      const when = suggestion.at ? new Date(suggestion.at) : null;
      const day = when && !isNaN(when) ? dates.dayKey(when) : '';
      if (!groups.has(day)) groups.set(day, []);
      groups.get(day).push({ family, suggestion, when: day ? when : null, campaign });
    }
    return groups;
  }

  function html({ family, when, campaign, suggestion }, colors) {
    return `<article class="dc-slot" data-home-suggestion="${esc(family.id)}" data-suggestion-campaign="${esc(campaign.id)}"
      style="--dc-campaign:${colors.get(campaign.id)}">
      <strong>Suggested</strong>${when ? `<span>${esc(dates.fmtTime(when))}</span>` : ''}
      <strong>${esc(family.title)}</strong><small>${esc(campaign.plan?.title || 'Untitled campaign')}</small>
      ${window.DeskV1Kit.becauseChipsHTML(suggestion.because, campaign.projectId)}
      <div class="dc-slot-actions"><button type="button" data-suggestion-accept>Accept</button><button type="button" data-suggestion-dismiss>Dismiss</button></div>
    </article>`;
  }

  async function accept(workspace, family) {
    if (!family?.suggestion) return;
    const at = family.suggestion.at;
    await window.DeskV1SuggestionPieces.ensure(family);
    if (!store().live()) {
      family.plannedAt = at;
      delete family.suggestion;
    }
    const duplicate = workspace.families.find((item) => item !== family && item.id === family.id);
    const index = workspace.families.indexOf(family);
    if (duplicate && index >= 0) workspace.families.splice(index, 1);
  }

  function bulk(root, workspace, repaint) {
    const button = root.querySelector('[data-suggestion-accept-all]');
    if (!button) return;
    button.onclick = async () => {
      const cards = [...root.querySelectorAll('[data-home-suggestion]')];
      root.querySelectorAll('[data-suggestion-accept], [data-suggestion-dismiss]').forEach((item) => { item.disabled = true; });
      button.disabled = true;
      try {
        for (const { dataset } of cards) {
          const family = workspace.families.find((item) => item.suggestion && item.id === dataset.homeSuggestion
            && item.campaignId === dataset.suggestionCampaign);
          if (family) await accept(workspace, family);
        }
      } catch (error) {
        window.DeskV1Kit.toast(error.message);
      } finally {
        const container = root.parentElement;
        repaint();
        container?.querySelector('[data-suggestion-accept-all], [data-home-filter="all"]')?.focus({ preventScroll: true });
      }
    };
  }

  function bind(root, workspace, repaint) {
    const container = root.parentElement;
    bulk(root, workspace, repaint);
    root.querySelectorAll('[data-home-suggestion]').forEach((card) => {
      const { homeSuggestion, suggestionCampaign } = card.dataset;
      const family = workspace.families.find((item) => item.id === homeSuggestion && item.campaignId === suggestionCampaign);
      const campaign = workspace.campaigns.find((item) => item.id === suggestionCampaign);
      const buttons = [...card.querySelectorAll('.dc-slot-actions button')];
      window.DeskV1Kit.bindBecauseChips(card, campaign.projectId);
      buttons.forEach((button) => button.onclick = async () => {
        buttons.forEach((item) => { item.disabled = true; });
        try {
          if (button.hasAttribute('data-suggestion-accept')) {
            await accept(workspace, family);
          } else {
            if (store().live()) await store().api('POST',
              `/api/desk/campaigns/${encodeURIComponent(campaign.id)}/suggestions/${encodeURIComponent(family.id)}/dismiss`, {});
            const index = workspace.families.indexOf(family);
            if (index >= 0) workspace.families.splice(index, 1);
          }
          repaint();
          const selector = `[data-home-post="${CSS.escape(family.id)}"] button, [data-home-tray-edit="${CSS.escape(family.id)}"]`;
          (container.querySelector(selector) || container.querySelector('[data-home-filter="all"]'))?.focus({ preventScroll: true });
        } catch (error) {
          window.DeskV1Kit.toast(error.message);
        } finally {
          buttons.forEach((item) => { item.disabled = false; });
        }
      });
    });
  }

  window.DeskV1CalendarSuggestions = { select, html, bind };
})();
