(function () {
  const sheet = window.DeskV1CalendarSheet;
  const selected = (project) => window.DeskV1Kit.deskAgentRef({ project });
  const name = (project) => window.DeskV1Kit.resolveDeskAgent(selected(project)).name;
  const types = { posts: 'Posts', times: 'Times', accounts: 'Accounts' };
  const esc = (value) => window.esc(String(value ?? ''));

  function label(workspace, state) {
    const campaign = sheet.selectedCampaign(workspace, state);
    const project = workspace.projects.find((item) => item.id === (campaign?.projectId || window.DeskV1AgentBar?.projectId()))
      || (workspace.projects.length === 1 ? workspace.projects[0] : null);
    return `Ask ${name(project) || 'the Desk agent'} for suggestions`;
  }

  function adopt(campaign, response) {
    if (!campaign || !response) return;
    campaign.how = { ...campaign.how, suggested: response.how?.suggested || {} };
    campaign.when = { ...campaign.when, slots: response.when?.slots || [] };
    campaign.suggestBlocker = response.suggestBlocker || null;
    if (response.suggestionCards) {
      const families = window.DeskV1Store.state().families;
      for (let i = families.length - 1; i >= 0; i--) {
        if (families[i].campaignId === campaign.id && families[i].suggestion) families.splice(i, 1);
      }
      families.push(...response.suggestionCards);
    }
  }

  function demo(campaign, kinds, workspace) {
    if (!campaign) return;
    const reply = workspace.suggestReply || {};
    if (kinds.includes('posts')) {
      const title = campaign.plan?.title || 'New campaign';
      const id = Date.now().toString(36);
      const cards = [1, 2, 3].map((n) => {
        const suggestion = { title: `${title} · post ${n}`, ...reply.what?.[n - 1] };
        return { id: `demo-suggest-${id}-${n}`, campaignId: campaign.id, title: suggestion.title,
          kind: 'post', suggestion, versions: [], assets: [] };
      });
      adopt(campaign, { how: campaign.how, when: campaign.when, suggestionCards: cards });
    }
    if (kinds.includes('times') && reply.when?.weekday != null) {
      const at = new Date();
      at.setDate(at.getDate() + 1 + ((reply.when.weekday - at.getDay() + 6) % 7));
      const dates = window.DeskV1CalendarDates;
      const stamp = dates.timeOn(dates.dayKey(at), reply.when.time || '09:00');
      const slots = window.DeskV1Slots.list(campaign).filter((slot) => !window.DeskV1Slots.proposed(slot));
      campaign.when = { slots: [...slots, { id: 'slot-agent-' + Date.now().toString(36),
        at: stamp.toISOString(), origin: 'agent', state: 'suggested', because: reply.when.because }] };
    }
    window.DeskV1Kit.toast('Suggestions are on the calendar and in Unscheduled.');
  }

  function open(trigger, workspace, state, repaint) {
    const initial = sheet.selectedCampaign(workspace, state);
    const dialog = sheet.open(trigger, 'ask-suggestions', 'Ask for suggestions', `<form data-suggestion-request>
      <label>Campaign <select name="campaign">${sheet.campaignOptions(workspace.campaigns, initial, 'No campaign')}</select></label>
      <label data-suggestion-project>Project <select name="project" required><option value="">Choose a project</option>
        ${workspace.projects.map((project) => `<option value="${esc(project.id)}">${esc(project.name)}</option>`).join('')}</select></label>
      <fieldset><legend>What to suggest</legend>${Object.entries(types).map(([key, word]) =>
        `<label><input type="checkbox" name="kind" value="${key}" checked> ${word}</label>`).join('')}</fieldset>
      <div data-suggestion-notes></div><p role="status"></p><button type="submit" class="btn-primary">Ask</button>
    </form>`);
    const form = dialog.querySelector('[data-suggestion-request]');
    const campaign = () => workspace.campaigns.find((item) => item.id === form.elements.campaign.value);
    const projectField = form.elements.project;
    const update = () => {
      const camp = campaign();
      projectField.disabled = !!camp;
      projectField.parentElement.hidden = !!camp;
      const notes = form.querySelector('[data-suggestion-notes]');
      notes.replaceChildren();
      if (camp?.state === 'proposed') window.deskV1FillProposedContent(notes, {}, camp);
      if (!camp) notes.textContent = 'Without a campaign, suggestions come back as advice in the chat.';
      const project = workspace.projects.find((item) => item.id === (camp?.projectId || projectField.value));
      form.querySelector('button[type="submit"]').textContent = name(project) ? `Ask ${name(project)}` : 'Ask';
    };
    projectField.value = window.DeskV1AgentBar?.projectId() || (workspace.projects.length === 1 ? workspace.projects[0].id : '');
    form.elements.campaign.onchange = projectField.onchange = update;
    update();
    form.onsubmit = async (event) => {
      event.preventDefault();
      const kinds = [...form.querySelectorAll('[name="kind"]:checked')].map((input) => input.value);
      const status = form.querySelector('[role="status"]');
      if (!kinds.length) { status.textContent = 'Choose at least one thing to suggest.'; return; }
      const camp = campaign();
      const projectId = camp?.projectId || projectField.value;
      if (window.DeskV1Store.demo()) {
        dialog.close();
        demo(camp, kinds, workspace);
        repaint();
        return;
      }
      const message = `Suggest ${kinds.join(', ')} for ${camp ? 'this campaign' : 'the Desk without a campaign'}.`
        + (camp && kinds.includes('posts') ? ' Save the post ideas as suggestions. Include a date on a post only if you recommend one.' : '')
        + (camp && kinds.includes('times') ? ' Save the proposed times as suggestions.' : '')
        + (kinds.includes('accounts') ? ' Recommend accounts in your reply and explain why.' : '');
      dialog.close();
      const place = { surface: 'calendar', campaign_id: camp?.id || null, piece_id: null };
      window.DeskV1AgentBar.request(trigger, { projectId, place }, message);
    };
  }

  function connectLink(container) {
    const link = document.createElement('button');
    link.type = 'button';
    link.dataset.suggestionConnect = '';
    link.textContent = 'Connect an account';
    link.onclick = () => {
      window.DeskV1AddService.reset();
      window.DeskV1ConnTiles.select('add');
      window.deskV1Nav('connections');
    };
    container.append(' ', link);
  }

  window.DeskV1AskSuggestions = { label, open, adopt, connectLink };
})();
