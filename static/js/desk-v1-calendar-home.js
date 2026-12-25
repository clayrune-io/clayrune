// Calendar-first Desk Home. When still owns the detail, reschedule, preview and review controls.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store.state();
  const dates = window.DeskV1CalendarDates;
  const { select, campaignColors, words } = window.DeskV1CalendarHomeData;
  const tray = window.DeskV1CalendarHomeTray;
  const firstRun = window.DeskV1CalendarFirstRun;
  const actions = window.DeskV1PostActions;
  const { html: postChip, bindChips } = window.DeskV1CalendarCard;
  const slotChips = window.DeskV1CalendarSlotChip;
  const suggestions = window.DeskV1CalendarSuggestions;
  const weekday = new Intl.DateTimeFormat(undefined, { weekday: 'short' });
  const fullDay = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
  const fullDate = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  const month = new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric' });
  const marks = { x: '𝕏', linkedin: 'in', blog: 'B', youtube: '▶', instagram: '◎' };
  const platform = { x: 'X', linkedin: 'LinkedIn', blog: 'Blog', youtube: 'YouTube', instagram: 'Instagram' };
  const title = (campaign) => campaign?.plan?.title || (campaign ? 'Untitled campaign' : 'No campaign');
  const civilDate = (key) => new Date(key + 'T12:00:00');
  const dayKey = (day) => [day.getFullYear(), String(day.getMonth() + 1).padStart(2, '0'), String(day.getDate()).padStart(2, '0')].join('-');
  const todayKey = () => dates.dayKey(new Date());
  const accountName = (channel) => channel.label || channel.identity || platform[channel.platform] || channel.platform || 'Account';
  const colorStyle = (campaign, colors) => 'style="--dc-campaign:' + colors.get(campaign?.id ?? null) + '"';

  function mark(account) {
    const label = accountName(account);
    return `<span class="dc-account-mark" title="${esc(label)}" aria-label="${esc(label)}">${esc(marks[account.platform] || label.slice(0, 1))}</span>`;
  }
  function statusPill(status, post = false) {
    return `<span class="dc-status" data-home-status="${status}" ${post && status === 'passed' ? 'data-cal-time-passed' : ''}>${words[status]}</span>`;
  }
  function card(item, colors) {
    const { campaign, family, accounts, status } = item;
    if (!item.version) return window.DeskV1CalendarPlannedDraft.html(item, colors);
    const names = accounts.map(accountName).join(', ');
    const extra = accounts.length > 2 ? `<span class="dc-account-overflow" aria-hidden="true">+${accounts.length - 1}</span>` : '';
    return postChip(item, item.channel, {
      state: status, statusHTML: statusPill(status, true),
      accountsHTML: `<span class="dc-account-marks" role="group" aria-label="${esc(names)}" title="${esc(names)}">${accounts.map(mark).join('')}${extra}</span>`,
      campaignHTML: `<span class="dc-card-campaign">${esc(title(campaign))}</span>`,
      markHTML: window.DeskV1AutopilotMarks.cardHTML((item.versions || [item]).map((row) => row.version), campaign),
      detail: `${family.title} · ${title(campaign)}`,
      attributes: ` ${colorStyle(campaign, colors)} data-home-post="${esc(family.id)}" data-entry-versions="${esc((item.versions || []).map((row) => row.version.id).join(' '))}"`,
      actionsHTML: actions.button(family),
    });
  }

  const archive = () => window.DeskV1CampaignArchive;
  function campaignChoice(campaign, excluded, colors) {
    const id = campaign?.id ?? '';
    const name = title(campaign);
    const paused = campaign?.state === 'paused';
    const start = new Date(campaign?.startedAt || '');
    const end = civilDate(campaign?.plan?.end?.date || '');
    const details = [name];
    if (paused) details.push('Paused');
    if (Number.isFinite(start.getTime())) details.push('Since ' + fullDate.format(civilDate(dates.dayKey(start))));
    if (Number.isFinite(end.getTime())) details.push('Ends ' + fullDate.format(end));
    const description = esc(details.join(' · '));
    return `<div class="dc-campaign-choice" ${colorStyle(campaign, colors)} role="group" title="${description}" aria-label="${description}">
      <label><input type="checkbox" data-home-campaign="${esc(id)}" ${excluded.has(id) ? '' : 'checked'}><span class="dc-campaign-name">${esc(name)}</span>
        ${paused ? '<span class="dc-campaign-paused" aria-hidden="true">Paused</span>' : ''}</label>
      ${window.DeskV1AutopilotMarks.railHTML(campaign)}
      ${campaign ? `<button type="button" data-home-open-campaign="${esc(id)}" aria-label="Open ${esc(name)}">›</button>` : ''}
    </div>`;
  }

  function navButton(filter, label, current, count) {
    return `<button type="button" data-home-filter="${filter}" aria-pressed="${current === filter}">
      ${window.DeskV1RailIcons.row(filter, label)}${count == null ? '' : ` <span class="dc-count">${count}</span>`}</button>`;
  }
  function rail(workspace, state, attentionPosts, colors, tasks) {
    return `<aside class="dc-rail" aria-label="Desk calendar filters">
      <nav class="dc-filter-nav" aria-label="Calendar views">
        ${navButton('all', 'Calendar', state.filter)}
        ${navButton('review', 'To review', state.filter, window.DeskV1ReviewQueue.items(workspace, state).length)}
        ${tasks.length || state.filter === 'tasks' ? navButton('tasks', 'Publishing tasks', state.filter, tasks.length) : ''}
        ${navButton('passed', 'Time passed', state.filter, attentionPosts.passed.length)}
        ${navButton('archived', 'Archived', state.filter, attentionPosts.archived.length)}
        <button type="button" class="dc-filters-toggle" data-home-filters aria-controls="dc-filter-options" aria-expanded="${state.filtersOpen}">Filters ▾</button>
      </nav>
      <div id="dc-filter-options" class="dc-filter-options" ${state.filtersOpen ? 'data-open' : ''}>
        <div class="dc-rail-heading"><strong>Campaigns</strong><button type="button" data-home-new-campaign>+ New campaign</button></div>
        ${state.previousCampaignTicks ? '<button type="button" data-home-restore-campaigns>Restore campaign filters</button>' : ''}
        ${workspace.campaigns.filter((campaign) => !archive().archived(campaign)).map((campaign) => campaignChoice(campaign, state.excludedCampaigns, colors)).join('')}
        ${campaignChoice(null, state.excludedCampaigns, colors)}
        ${archive().railHTML(workspace.campaigns, state.archivedCampaignsOpen, (campaign) => campaignChoice(campaign, state.excludedCampaigns, colors))}
        <div class="dc-rail-heading"><strong>Accounts</strong><button type="button" data-home-connect>+ Connect</button></div>
        ${workspace.channels.map((channel) => `<label class="dc-account-choice"><input type="checkbox" data-home-account="${esc(channel.id)}" ${state.excludedAccounts.has(channel.id) ? '' : 'checked'}>${mark(channel)}<span>${esc(accountName(channel))}</span></label>`).join('') || '<p class="dc-accounts-empty">No accounts connected yet.</p>'}
      </div>
      <nav class="dc-rail-links" aria-label="Desk">
        <button type="button" data-home-ask-suggestions data-suggestion-agent-project="${esc(window.DeskV1CalendarSheet.selectedCampaign(workspace, state)?.projectId)}">${window.DeskV1RailIcons.row('ask', window.DeskV1AskSuggestions.label(workspace, state))}</button>
        ${[['studio', 'Studio'], ['connections', 'Connections'], ['engagement', 'Engagement'], ['campaigns', 'Campaign table']].map(([route, label]) => `<button type="button" data-home-route="${route}">${window.DeskV1RailIcons.row(route, label)}</button>`).join('')}
      </nav>
    </aside>`;
  }

  function daySection(day, entries, today, colors) {
    const key = dayKey(day.date);
    const label = fullDay.format(day.date);
    return `<section class="dc-day" data-home-day="${key}" data-day-key="${key}" ${key === today ? 'data-today' : ''} aria-label="${esc(label)}">
      <strong class="dc-day-heading"><span class="dc-full-day">${esc(label)}</span><span class="dc-compact-day">${day.date.getDate()}</span>${key === today ? ' <span class="dc-today-word">· today</span>' : ''}</strong>
      <div class="dc-day-posts">${entries.map((entry) => entry.slot ? slotChips.html(entry, colors) : entry.suggestion ? suggestions.html(entry, colors) : card(entry, colors)).join('')}</div>
      <button type="button" data-home-new-post="${key}" aria-haspopup="dialog" aria-label="Add to ${esc(label)}">+<span> Add</span></button></section>`;
  }

  function grid(days, model, state, today, colors) {
    const cells = state.view === 'month' ? dates.monthCells(days, 0) : days;
    const monthHeader = state.view === 'month' ? `<div class="dc-month-weekdays">
      ${Array.from({ length: 7 }, (_, index) => weekday.format(new Date(2026, 0, 4 + index))).map((word) => `<span>${esc(word)}</span>`).join('')}
    </div>` : '';
    const strip = state.view === 'list' ? '' : `<div class="dc-weekdays" aria-label="Days">${cells.map((day) => {
      if (!day) return '<span></span>';
      const key = dayKey(day.date);
      return `<button type="button" data-home-day-pick="${key}" data-day-key="${key}" aria-label="${esc(fullDay.format(day.date))}" aria-pressed="${key === state.selectedDay}" ${key === today ? 'aria-current="date"' : ''}>
        <span>${esc(weekday.format(day.date))}</span><strong>${day.date.getDate()}</strong>${model.posts.has(key) || model.slots.has(key) || model.suggestions.has(key) ? '<i aria-hidden="true"></i>' : ''}
      </button>`;
    }).join('')}</div>`;
    return `${monthHeader}${strip}
      <div class="dc-days">${cells.map((day) => {
        if (!day) return '<div class="dc-empty-day"></div>';
        const key = dayKey(day.date);
        const entries = [...(model.posts.get(key) || []), ...(model.slots.get(key) || []), ...(model.suggestions.get(key) || [])];
        return daySection(day, entries.sort((a, b) => a.when - b.when), today, colors);
      }).join('')}</div>`;
  }

  function attentionList(entries, colors) {
    if (!entries.length) return '<p class="dc-attention-empty">No matching posts.</p>';
    const groups = new Map();
    for (const item of entries) {
      const day = item.when ? dates.dayKey(item.when) : '';
      if (!groups.has(day)) groups.set(day, []);
      groups.get(day).push(item);
    }
    return `<div class="dc-days">${[...groups].map(([day, items]) => `<section class="dc-day">
      <h3 class="dc-day-heading">${day ? esc(fullDate.format(civilDate(day))) : 'Unscheduled'}</h3>
      <div class="dc-day-posts">${items.map((item) => card(item, colors)).join('')}</div></section>`).join('')}</div>`;
  }

  function archivedList(entries, colors) {
    if (!entries.length) return '<p class="dc-attention-empty">No matching posts.</p>';
    return `<div class="dc-archived-posts">${entries.map(({ family, campaign }) => `
      <article class="dc-archived-post" data-home-archived-post="${esc(family.id)}" ${colorStyle(campaign, colors)}>
        <button type="button" data-home-open-piece="${esc(family.id)}">${esc(family.title)}</button>
        ${actions.button(family)}
        <span class="dc-card-campaign">${esc(title(campaign))} · ${family.archivedAt ? 'Archived' : 'Skipped'}</span>
      </article>`).join('')}</div>`;
  }

  function openCampaign(id) {
    const campaign = store().campaigns.find((item) => item.id === id);
    if (!campaign) return;
    window.deskV1Nav('campaign', { campaignId: campaign.id, projectId: campaign.projectId });
  }

  function bind(el, state, repaint) {
    const focusAfter = (selector) => { repaint(); el.querySelector(selector)?.focus({ preventScroll: true }); };
    el.querySelectorAll('[data-home-filter]').forEach((btn) => btn.onclick = () => {
      state.filter = btn.dataset.homeFilter;
      focusAfter(`[data-home-filter="${state.filter}"]`);
    });
    el.querySelector('[data-home-filters]').onclick = () => {
      state.filtersOpen = !state.filtersOpen;
      focusAfter('[data-home-filters]');
    };
    const restore = el.querySelector('[data-home-restore-campaigns]');
    if (restore) restore.onclick = () => {
      state.excludedCampaigns = state.previousCampaignTicks;
      delete state.previousCampaignTicks;
      focusAfter('[data-home-filter="all"]');
    };
    for (const [kind, excluded] of [['campaign', state.excludedCampaigns], ['account', state.excludedAccounts]]) {
      el.querySelectorAll(`[data-home-${kind}]`).forEach((input) => input.onchange = () => {
        const id = input.getAttribute(`data-home-${kind}`);
        if (input.checked) excluded.delete(id); else excluded.add(id);
        focusAfter(`[data-home-${kind}="${CSS.escape(id)}"]`);
      });
    }
    el.querySelectorAll('[data-home-route]').forEach((btn) => btn.onclick = () => window.deskV1Nav(btn.dataset.homeRoute));
    el.querySelector('[data-home-connect]').onclick = () => firstRun.openConnect(firstRun.step(store())?.action === 'connect');
    el.querySelectorAll('[data-home-open-campaign]').forEach((btn) => {
      btn.onclick = () => openCampaign(btn.dataset.homeOpenCampaign);
    });
    archive().bindRail(el, state, repaint);
    el.querySelector('[data-home-new-campaign]').onclick = () => window.DeskV1CampaignSheet.open({ host: el,
      created: (campaign) => focusAfter(`[data-home-campaign="${CSS.escape(campaign.id)}"]`) });
    el.querySelector('[data-home-ask-suggestions]').onclick = (event) => window.DeskV1AskSuggestions.open(event.currentTarget, store(), state, repaint);
    el.querySelectorAll('[data-home-shift]').forEach((btn) => btn.onclick = () => {
      const step = Number(btn.dataset.homeShift);
      if (!step) state.anchor = civilDate(todayKey());
      else if (state.view === 'month') state.anchor = new Date(state.anchor.getFullYear(), state.anchor.getMonth() + step, 1, 12);
      else state.anchor.setDate(state.anchor.getDate() + step * 7);
      state.selectedDay = dayKey(state.anchor);
      state.dayPicked = false;
      focusAfter(`[data-home-shift="${step}"]`);
    });
    el.querySelectorAll('[data-home-view]').forEach((btn) => btn.onclick = () => {
      state.view = btn.dataset.homeView;
      state.filter = 'all';
      focusAfter(`[data-home-view="${state.view}"]`);
    });
    el.querySelectorAll('[data-home-day-pick]').forEach((btn) => btn.onclick = () => {
      state.selectedDay = btn.dataset.homeDayPick;
      state.dayPicked = true;
      focusAfter(`[data-home-day-pick="${state.selectedDay}"]`);
      if (state.view === 'week') el.querySelector(`[data-home-day="${state.selectedDay}"]`)?.scrollIntoView({ block: 'nearest' });
    });
    const openPost = (family, day, versionId) => {
      const campaign = store().campaigns.find((item) => item.id === family?.campaignId);
      const options = { calendarHome: state, day, versionId };
      if (family) actions.openPiece(family, campaign, options);
      else window.DeskV1Composer.open(campaign, null, options);
    };
    el.querySelectorAll('[data-home-new-post]').forEach((btn) => {
      btn.onclick = () => window.DeskV1NewPostMenu.open(btn, store(), state, repaint);
    });
    el.querySelectorAll('[data-home-open-piece]').forEach((btn) => {
      btn.onclick = () => {
        const family = store().families.find((item) => item.id === btn.dataset.homeOpenPiece);
        if (family) openPost(family, undefined, btn.closest('[data-rq-card]')?.dataset.rqCard);
      };
    });
    bindChips(el, repaint, openPost);
    slotChips.bind(el, store(), state, repaint);
    const root = el.querySelector('.desk-v1-calendar-home');
    suggestions.bind(root, store(), repaint);
    window.DeskV1CalendarAttention.bind(root);
    window.DeskV1CalendarHomeDrag.bind(root, repaint);
    window.DeskV1CalendarPreview.bind(root);
    window.DeskV1CalendarChipActions.decorate(el, repaint);
    tray.bind(root, state, repaint, openPost);
    actions.bind(root, repaint);
    window.DeskV1PublishingTasks.bind(root);
    window.DeskV1ReviewQueue.bind(root, state, repaint);
  }

  function stateFor(params) {
    return params.calendarHome ??= {
      anchor: civilDate(todayKey()), selectedDay: todayKey(), view: 'week', filter: 'all',
      excludedAccounts: new Set(), excludedCampaigns: new Set(), filtersOpen: false,
      trayCollapsed: tray.collapsed(), traySheet: false,
    };
  }

  function onlyCampaign(params, campaignId, filter = 'all') {
    const state = stateFor(params);
    state.previousCampaignTicks ??= new Set(state.excludedCampaigns);
    state.excludedCampaigns = new Set(['', ...store().campaigns.map((item) => item.id)].filter((id) => id !== campaignId));
    state.filter = filter;
    state.filtersOpen = true;
  }

  function render(el, params) {
    const state = stateFor(params);
    function repaint() {
      if (!el.isConnected || (el.firstElementChild && !el.firstElementChild.matches('.desk-v1-calendar-home'))) return;
      window.DeskV1CalendarDetail.close();
      actions.close();
      const days = dates.rangeDays(state, 0);
      const first = days[0].date, last = days.at(-1).date;
      const range = state.view === 'month' ? month.format(first) : `${fullDate.formatRange(first, last)}`;
      const workspace = store();
      const colors = campaignColors(workspace.campaigns);
      const model = select(workspace, dayKey(first), dayKey(last), state);
      model.slots = slotChips.byDay(workspace, state);
      model.suggestions = suggestions.select(workspace, state);
      const attention = state.filter !== 'all';
      const next = el.id === 'desk-v1-body' && !attention ? firstRun.step(workspace) : null;
      const hasSuggestions = !attention && [...model.suggestions.keys()].some((day) => !day || day >= dayKey(first) && day <= dayKey(last));
      const view = attention ? 'list' : state.view;
      const tasks = window.DeskV1PublishingTasks.items(workspace, state);
      const board = state.filter === 'tasks' ? window.DeskV1PublishingTasks.list(tasks)
        : state.filter === 'archived' ? archivedList(model.attentionPosts.archived, colors)
        : state.filter === 'review' ? window.DeskV1ReviewQueue.html(workspace, state, colors)
        : attention ? attentionList(model.attentionPosts[state.filter], colors) : grid(days, model, state, todayKey(), colors);
      el.innerHTML = `<div class="desk-v1-calendar desk-v1-calendar-home" data-home-view-mode="${view}" data-home-selected="${state.selectedDay}" ${state.trayCollapsed ? 'data-tray-collapsed' : ''}>
        ${rail(workspace, state, model.attentionPosts, colors, tasks)}
        <main class="dc-calendar-main" aria-label="Post calendar">
          <header class="dc-calendar-tools">
            ${attention ? '' : '<div class="dc-date-nav"><button type="button" data-home-shift="-1" aria-label="Previous range">‹</button><button type="button" data-home-shift="0">Today</button><button type="button" data-home-shift="1" aria-label="Next range">›</button></div>'}
            <h2 data-home-range aria-live="polite">${esc(state.filter === 'archived' ? 'Archived' : state.filter === 'tasks' ? 'Publishing tasks' : attention ? words[state.filter] : range)}</h2>
            <div class="dc-views" aria-label="Calendar layout">${[['week', 'Week'], ['month', 'Month'], ['list', 'List']].map(([key, label]) =>
              `<button type="button" data-home-view="${key}" aria-pressed="${key === view}">${label}</button>`).join('')}</div>
            <button type="button" class="dc-new-post" data-home-new-post="" aria-haspopup="dialog">+ New post</button>
            ${hasSuggestions ? '<button type="button" data-suggestion-accept-all>Accept all suggestions</button>' : ''}
          </header>
          ${window.DeskV1AutopilotMarks.bannerHTML(workspace.campaigns)}
          ${firstRun.html(next)}
          ${state.filter === 'review' ? window.DeskV1CalendarAttention.html(model.reviewVersions, model.reviewVersions.length) : ''}
          <div class="dc-board">${board}</div>
          <footer class="dc-legend" aria-label="Post statuses">${Object.keys(words).map((status) => statusPill(status)).join('')}</footer>
        </main>
        ${tray.html(workspace, state, colors, attention ? [] : model.suggestions.get(''))}
      </div>`;
      const active = el.querySelector(`[data-home-day="${state.selectedDay}"]`);
      if (active && (state.view === 'month' || state.dayPicked)) active.dataset.selected = '';
      bind(el, state, repaint);
      firstRun.bind(el, next, state);
      window.DeskV1AutopilotMarks.bindBanner(el);
      window.DeskV1AutopilotMarks.load();
    }
    // Every answer to the Autopilot read, one asked before this calendar was drawn
    // included, repaints it once nothing of the person's is open (a repaint closes it).
    window.DeskV1CalendarSettle.follow(el, repaint);
    window.DeskV1CalendarSending.follow(el, repaint);
    repaint();
  }
  window.deskV1RenderCalendarHome = render;
  window.deskV1OnlyCampaignOnCalendar = onlyCampaign;
})();
