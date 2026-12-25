// The campaign route overlays Calendar Home. The shell still owns Back.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const workspace = () => window.DeskV1Store.state();
  const day = (value) => value ? String(value).slice(0, 10) : '';
  const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });
  function date(value) {
    const instant = new Date(day(value) + 'T12:00:00');
    return isNaN(instant) ? '' : dateFormat.format(instant);
  }
  const sections = {
    how: ['Brief', 'Edit'], goal: ['Goal', 'Edit'], where: ['Campaign accounts', 'Manage'],
    limits: ['Limits', 'Edit'], launch: ['Autopilot', 'Open'],
  };

  function counts(campaign) {
    let dated = 0, review = 0, undated = 0;
    for (const family of workspace().families) {
      if (family.campaignId !== campaign.id || family.suggestion || family.archivedAt || window.DeskV1PostActions.skipped(family)) continue;
      const versions = window.DeskV1ComposerChannels.versions(family);
      const hasDate = versions.length ? versions.map(window.DeskV1CalendarDates.versionWhen) : [family.plannedAt];
      if (hasDate.some(Boolean)) dated += 1;
      if (!hasDate.length || hasDate.some((value) => !value)) undated += 1;
      if (versions.some((version) => window.DeskV1AutopilotMarks.queued(version))) review += 1;
    }
    return `${dated} dated posts · ${review} to review · ${undated} with no date`;
  }

  function previews(drawer, campaign) {
    const { plan } = campaign;
    const goal = campaign.goal || {};
    const target = goal.target ?? plan.goal?.target;
    const entry = goal.source === 'manual' ? [...(goal.entries || [])].sort((a, b) => String(b.at).localeCompare(String(a.at)))[0] : null;
    const reading = entry?.value ?? (goal.current === 0 && !window.deskV1CampaignHasPublished(campaign.id) ? null : goal.current);
    const metric = goal.metric || plan.goal?.outcome;
    const goalText = [reading == null ? target : target == null ? reading : `${reading} / ${target}`,
      goal.unit, metric].filter((value) => value != null && value !== '').join(' ');
    const cad = plan.cadence || {};
    const budget = campaign.how?.budget;
    const names = window.DeskV1ComposerChannels.accounts(campaign).map((account) => account.label || account.identity);
    const summary = {
      how: plan.brief || 'No brief yet.', goal: goalText || 'No goal yet.',
      where: names.join(' · ') || 'No accounts selected.',
      limits: [cad.per_week == null ? '' : `${cad.per_week} posts a week`,
        cad.min_gap_h == null ? '' : `${cad.min_gap_h} hours apart`,
        plan.end?.post_cap == null ? '' : `${plan.end.post_cap} posts total`,
        budget?.source === 'own' ? `$${budget.amount || 0} budget` : 'No spend ceiling'].filter(Boolean).join(' · '),
      launch: window.DeskV1Autopilot.summary(campaign),
    };
    for (const [key, value] of Object.entries(summary)) drawer.querySelector(`[data-campaign-preview="${key}"]`).textContent = value;
    const advice = campaign.how?.suggested?.where?.label;
    if (advice) {
      const where = drawer.querySelector('[data-campaign-preview="where"]');
      where.append(` Suggested account: ${advice}.`);
      window.DeskV1AskSuggestions.connectLink(where);
    }
    const start = campaign.startedAt || campaign.term?.starts || plan.start?.date;
    const end = plan.end?.date || campaign.term?.ends;
    drawer.querySelector('[data-campaign-dates]').textContent = [date(start), date(end)].filter(Boolean).join(' → ') || 'No dates set';
    drawer.querySelector('[data-campaign-counts]').textContent = counts(campaign);
    drawer.querySelector('[data-campaign-name]').textContent = plan.title || 'New campaign';
    const log = drawer.querySelector('[data-launch-log]');
    log.innerHTML = (campaign.log || []).map((entry) => `<p>${esc(day(entry.at))} · ${esc(entry.text)}</p>`).join('') || '<p>No campaign activity yet.</p>';
  }

  function select(drawer, params, { scroll = true } = {}) {
    const campaign = workspace().campaigns.find((item) => item.id === params.campaignId);
    if (!campaign || !drawer) return;
    previews(drawer, campaign);
    const panel = params.panel;
    if (panel !== 'launch') window.DeskV1Autopilot.reset(campaign.id);
    const renderers = { how: window.deskV1RenderHow, goal: window.deskV1RenderResults,
      where: window.deskV1RenderWhere, limits: window.deskV1RenderHow, launch: window.DeskV1Autopilot.render };
    let target;
    for (const [key, renderer] of Object.entries(renderers)) {
      const host = drawer.querySelector(`[data-campaign-editor="${key}"]`);
      const btn = drawer.querySelector(`[data-stop="${key}"]`);
      const open = key === panel;
      btn.setAttribute('aria-expanded', String(open));
      btn.setAttribute('aria-label', open ? `Done with ${sections[key][0].toLowerCase()}`
        : `${sections[key][1]} ${sections[key][0].toLowerCase()}`);
      btn.textContent = open ? 'Done' : sections[key][1];
      host.hidden = !open;
      if (open) {
        host.dataset.panel = key;
        renderer(host, { ...params, panel: key, onChange: () => previews(drawer, campaign) });
        target = host.parentElement;
      } else host.replaceChildren();
    }
    window.DeskV1Kit.setAgentPickerHere(panel === 'how');
    if (target && scroll) target.scrollIntoView({ block: 'nearest' });
  }

  function render(el, params, home) {
    const campaign = workspace().campaigns.find((item) => item.id === params.campaignId);
    if (!campaign) { el.textContent = 'Campaign not found.'; return; }
    if (!params.panel && campaign.state === 'draft') params.panel = campaign.map?.stop || 'how';
    el.innerHTML = `<div class="dc-campaign-layout">
      <div class="dc-campaign-backdrop" inert aria-hidden="true"></div>
      <div class="dc-campaign-scrim"></div>
      <section class="dc-campaign-drawer" data-campaign-drawer="${esc(campaign.id)}" aria-labelledby="dc-campaign-title">
        <header class="dc-campaign-drawer-head">
          <span data-campaign-colour></span>
          <h2 id="dc-campaign-title" data-campaign-name></h2>
          <button type="button" data-campaign-close aria-label="Close campaign">×</button>
        </header>
        <div class="dc-campaign-scroll">
          <section class="dc-campaign-card" data-campaign-section="label">
            <div id="desk-v1-camp-summary"></div>
            <div class="dc-campaign-dates"><span>Dates</span> <span data-campaign-dates></span>
              <button type="button" data-campaign-edit-dates>Edit dates</button></div>
            <div class="dc-campaign-counts"><span data-campaign-counts></span>
              <button type="button" data-campaign-only>Show only this on the calendar</button></div>
          </section>
          <section class="dc-campaign-card" data-campaign-section="keep-ready"></section>
          ${Object.entries(sections).map(([key, [title, label]]) => `<section class="dc-campaign-card" data-campaign-section="${key}">
            <div class="dc-campaign-section-head"><h3>${title}</h3>
              <button type="button" data-stop="${key}" aria-label="${label} ${title.toLowerCase()}" aria-controls="dc-campaign-${key}">${label}</button></div>
            <p data-campaign-preview="${key}"></p>
            <div id="dc-campaign-${key}" data-campaign-editor="${key}" hidden></div>
          </section>`).join('')}
          <section class="dc-campaign-card" data-campaign-section="log"><h3>Log</h3><div data-launch-log></div></section>
          <section class="dc-campaign-card" data-campaign-section="archive"></section>
          ${window.DeskV1Store.live() ? '' : `<section class="dc-campaign-card" data-campaign-section="conversation">
            <details class="dc-campaign-conversation" open><summary>Campaign conversation</summary>
              <div id="desk-v1-camp-rightcol"></div></details>
          </section>`}
        </div>
      </section>
    </div>`;
    const drawer = el.querySelector('[data-campaign-drawer]');
    const paintCalendar = () => window.deskV1RenderCalendarHome(el.querySelector('.dc-campaign-backdrop'), home);
    paintCalendar();
    window.DeskV1CampaignPalette.mountSwatch(drawer.querySelector('[data-campaign-colour]'), campaign, paintCalendar);
    // Undo can come after the panel was closed: the calendar behind it draws then.
    const archiveChanged = () => {
      if (drawer.isConnected) render(el, params, home);
      else if (document.querySelector('#desk-v1-body > .desk-v1-calendar-home')) window.deskV1Render();
    };
    window.deskV1FillCampaignSummary(drawer.querySelector('#desk-v1-camp-summary'), { ...params, onArchived: archiveChanged });
    // What the campaign's agent reads before it answers (the line the old chat box carried).
    if (window.DeskV1Store.live()) {
      const project = window.DeskV1Store.state().projects.find((row) => row.id === campaign.projectId);
      if (project) {
        drawer.querySelector('[data-campaign-preview="how"]').insertAdjacentHTML('afterend',
          window.DeskV1ProductMaterials.readsHTML(project, window.DeskV1Kit.deskAgentRef({ project, campaign }), campaign.id));
      }
    }
    // Live, the one Desk conversation is the campaign's chat; only the sample board keeps its own box.
    const sample = drawer.querySelector('#desk-v1-camp-rightcol');
    if (sample) window.deskV1FillCampaignRightColumn(sample, params);
    window.DeskV1KeepReady.mount(drawer.querySelector('[data-campaign-section="keep-ready"]'), campaign.id);
    window.DeskV1CampaignArchive.mount(drawer.querySelector('[data-campaign-section="archive"]'), campaign, archiveChanged);
    drawer.querySelector('[data-campaign-close]').onclick = window.deskV1Back;
    el.querySelector('.dc-campaign-scrim').onclick = window.deskV1Back;
    drawer.querySelector('[data-campaign-edit-dates]').onclick = () => {
      window.deskV1GotoCampaignPanel('limits', { campaignId: campaign.id });
      drawer.querySelector('[data-how-limit="end_date"]')?.focus();
    };
    drawer.querySelector('[data-campaign-only]').onclick = () => {
      window.deskV1OnlyCampaignOnCalendar(home, campaign.id);
      window.deskV1JumpTo('home');
    };
    drawer.querySelectorAll('[data-stop]').forEach((button) => button.onclick = () => {
      const panel = button.getAttribute('aria-expanded') === 'true' ? null : button.dataset.stop;
      if (panel && campaign.state === 'draft') (campaign.map ??= { done: [] }).stop = panel;
      window.deskV1GotoCampaignPanel(panel, { campaignId: campaign.id });
    });
    select(drawer, params, { scroll: !!params.panel && campaign.state !== 'draft' });
    if (!params.panel) drawer.querySelector('[data-campaign-close]').focus({ preventScroll: true });
  }

  window.DeskV1CampaignDrawer = { render, select, previews };
})();
