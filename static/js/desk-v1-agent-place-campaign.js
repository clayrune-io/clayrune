// The campaign drawer as a place of the one Desk conversation (server side:
// mc/desk_agent_place_campaign.py). It only says the message was typed over the
// drawer, which is where an account recommendation may be saved. Window-bridged,
// no `import`.
(function () {
  function screen(stack) {
    const { route, params } = stack.at(-1);
    // `when`/`calendar` panels are Calendar's place, not the drawer's.
    if (route !== 'campaign' || ['when', 'calendar'].includes(params.panel) || !window.DeskV1Store.live()) return null;
    const campaign = window.DeskV1Store.state().campaigns.find((row) => row.id === params.campaignId);
    if (!campaign) return null;
    return {
      key: `drawer:${campaign.id}`,
      place: { drawer: true },
      begin: () => () => {},
      // The answer's suggestions are already on the store's campaign; show them here too.
      receive: () => {
        const drawer = document.querySelector(`[data-campaign-drawer="${campaign.id}"]`);
        if (drawer) window.DeskV1CampaignDrawer.previews(drawer, campaign);
        return null;
      },
    };
  }

  window.DeskV1AgentPlaces.register(screen);
})();
