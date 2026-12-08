// Calendar-first Desk Home. When still owns the detail, reschedule, preview and review controls.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store.state();
  const dates = window.DeskV1CalendarDates;
  const { select, campaignColors, words } = window.DeskV1CalendarHomeData;
  const tray = window.DeskV1CalendarHomeTray;
  const { html: postChip, bindChips } = window.DeskV1CalendarCard;
  const weekday = new Intl.DateTimeFormat(undefined, { weekday: 'short' });
  const fullDay = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
  const fullDate = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  const month = new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric' });
  const marks = { x: '𝕏', linkedin: 'in', blog: 'B', youtube: '▶', instagram: '◎' };
  const platform = { x: 'X', linkedin: 'LinkedIn', blog: 'Blog', youtube: 'YouTube', instagram: 'Instagram' };
  const title = (campaign) => campaign.plan?.title || 'Untitled campaign';
  const civilDate = (key) => new Date(key + 'T12:00:00');
  const dayKey = (day) => [day.getFullYear(), String(day.getMonth() + 1).padStart(2, '0'), String(day.getDate()).padStart(2, '0')].join('-');
  const todayKey = () => dates.dayKey(new Date());
  const accountName = (channel) => channel.label || channel.identity || platform[channel.platform] || channel.platform || 'Account';
  const colorStyle = (campaign, colors) => 'style="--dc-campaign:' + colors.get(campaign.id) + '"';

  function mark(account) {
    const label = accountName(account);
    return `<span class="dc-account-mark" title="${esc(label)}" aria-label="${esc(label)}">${esc(marks[account.platform] || label.slice(0, 1))}</span>`;
  }
  function statusPill(status, post = false) {
    return `<span class="dc-status" data-home-status="${status}" ${post && status === 'passed' ? 'data-cal-time-passed' : ''}>${words[status]}</span>`;
  }
  function card(item, colors) {
    const { campaign, family, accounts, status } = item;
    const names = accounts.map(accountName).join(', ');
    const extra = accounts.length > 2 ? `<span class="dc-account-overflow" aria-hidden="true">+${accounts.length - 1}</span>` : '';
    return postChip(item, item.channel, {
      state: status, statusHTML: statusPill(status, true),
      accountsHTML: `<span class="dc-account-marks" role="group" aria-label="${esc(names)}" title="${esc(names)}">${accounts.map(mark).join('')}${extra}</span>`,
      campaignHTML: `<span class="dc-card-campaign">${esc(title(campaign))}</span>`,
      detail: `${family.title} · ${title(campaign)}`,
      attributes: ` ${colorStyle(campaign, colors)} data-home-post="${esc(family.id)}"`,
    });
  }

  function banner({ campaign, start, end }, colors) {
    const bounds = [start && 'Since ' + fullDate.format(civilDate(start)), end && 'Ends ' + fullDate.format(civilDate(end))].filter(Boolean);
    if (campaign.state === 'paused') bounds.push('Paused');
    return `<button type="button" class="dc-banner" ${colorStyle(campaign, colors)} data-home-banner="${esc(campaign.id)}">
      <strong>${esc(title(campaign))}</strong><span>${esc(bounds.join(' · '))} ›</span></button>`;
  }

  function navButton(filter, label, current, count) {
    return `<button type="button" data-home-filter="${filter}" aria-pressed="${current === filter}">
      ${label}${count == null ? '' : ` <span class="dc-count">${count}</span>`}</button>`;
  }
  function rail(workspace, state, attentionPosts, colors) {
    return `<aside class="dc-rail" aria-label="Desk calendar filters">
      <nav class="dc-filter-nav" aria-label="Calendar views">
        ${navButton('all', 'Calendar', state.filter)}
        ${navButton('review', 'To review', state.filter, attentionPosts.review.length)}
        ${navButton('passed', 'Time passed', state.filter, attentionPosts.passed.length)}
        <button type="button" class="dc-filters-toggle" data-home-filters aria-controls="dc-filter-options" aria-expanded="${state.filtersOpen}">Filters ▾</button>
      </nav>
      <div id="dc-filter-options" class="dc-filter-options" ${state.filtersOpen ? 'data-open' : ''}>
        <div class="dc-rail-heading"><strong>Campaigns</strong><button type="button" data-home-new-campaign>+ New campaign</button></div>
        ${workspace.campaigns.map((campaign) => `<div class="dc-campaign-choice" ${colorStyle(campaign, colors)}>
          <label><input type="checkbox" data-home-campaign="${esc(campaign.id)}" ${state.excludedCampaigns.has(campaign.id) ? '' : 'checked'}><span>${esc(title(campaign))}</span></label>
          <button type="button" data-home-open-campaign="${esc(campaign.id)}" aria-label="Open ${esc(title(campaign))}">›</button>
        </div>`).join('')}
        <div class="dc-rail-heading"><strong>Accounts</strong></div>
        ${workspace.channels.map((channel) => `<label class="dc-account-choice"><input type="checkbox" data-home-account="${esc(channel.id)}" ${state.excludedAccounts.has(channel.id) ? '' : 'checked'}>${mark(channel)}<span>${esc(accountName(channel))}</span></label>`).join('')}
        <nav class="dc-rail-links" aria-label="Desk">
          ${[['studio', 'Studio'], ['connections', 'Connections'], ['engagement', 'Engagement'], ['campaigns', 'Campaign table']].map(([route, label]) => `<button type="button" data-home-route="${route}">${label}</button>`).join('')}
        </nav>
      </div>
    </aside>`;
  }

  function daySection(day, entries, today, colors) {
    const key = dayKey(day.date);
    const label = fullDay.format(day.date);
    return `<section class="dc-day" data-home-day="${key}" data-day-key="${key}" ${key === today ? 'data-today' : ''} aria-label="${esc(label)}">
      <strong class="dc-day-heading"><span class="dc-full-day">${esc(label)}</span><span class="dc-compact-day">${day.date.getDate()}</span>${key === today ? ' <span class="dc-today-word">· today</span>' : ''}</strong>
      <div class="dc-day-posts">${entries.map((entry) => card(entry, colors)).join('')}</div>
      <button type="button" data-home-new-post="${key}" aria-label="New post for ${esc(label)}">+ New post</button></section>`;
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
        <span>${esc(weekday.format(day.date))}</span><strong>${day.date.getDate()}</strong>${model.posts.has(key) ? '<i aria-hidden="true"></i>' : ''}
      </button>`;
    }).join('')}</div>`;
    return `${monthHeader}${strip}<div class="dc-banners">${model.banners.map((item) => banner(item, colors)).join('')}</div>
      <div class="dc-days">${cells.map((day) => day ? daySection(day, model.posts.get(dayKey(day.date)) || [], today, colors) : '<div class="dc-empty-day"></div>').join('')}</div>`;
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
    for (const [kind, excluded] of [['campaign', state.excludedCampaigns], ['account', state.excludedAccounts]]) {
      el.querySelectorAll(`[data-home-${kind}]`).forEach((input) => input.onchange = () => {
        const id = input.getAttribute(`data-home-${kind}`);
        if (input.checked) excluded.delete(id); else excluded.add(id);
        focusAfter(`[data-home-${kind}="${CSS.escape(id)}"]`);
      });
    }
    el.querySelectorAll('[data-home-route]').forEach((btn) => btn.onclick = () => window.deskV1Nav(btn.dataset.homeRoute));
    el.querySelectorAll('[data-home-banner], [data-home-open-campaign]').forEach((btn) => {
      btn.onclick = () => openCampaign(btn.dataset.homeBanner || btn.dataset.homeOpenCampaign);
    });
    el.querySelector('[data-home-new-campaign]').onclick = () => window.deskV1NewCampaignInProject(null);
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
    el.querySelectorAll('[data-home-new-post]').forEach((btn) => {
      window.DeskV1Kit.bindAddToTrigger(btn, () => {
        const workspace = store();
        return workspace.campaigns.filter((campaign) => !['archived', 'completed'].includes(campaign.state)).map((campaign) => {
          const project = workspace.projects.find((item) => item.id === campaign.projectId);
          return { id: campaign.id, label: project ? `${title(campaign)} · ${project.name}` : title(campaign) };
        });
      }, (id) => {
        if (id === '__new__') window.deskV1NewCampaignInProject(null);
        else {
          const campaign = store().campaigns.find((item) => item.id === id);
          if (campaign) window.DeskV1Composer.open(campaign);
        }
      });
    });
    bindChips(el, repaint);
    const root = el.querySelector('.desk-v1-calendar-home');
    window.DeskV1CalendarPreview.bind(root);
    window.DeskV1CalendarChipActions.decorate(el, repaint);
    tray.bind(root, state, repaint);
  }

  function render(el, params) {
    const state = params.calendarHome ??= {
      anchor: civilDate(todayKey()), selectedDay: todayKey(), view: 'week', filter: 'all',
      excludedAccounts: new Set(), excludedCampaigns: new Set(), filtersOpen: false,
      trayCollapsed: tray.collapsed(), traySheet: false,
    };
    function repaint() {
      if (!el.isConnected || (el.firstElementChild && !el.firstElementChild.matches('.desk-v1-calendar-home'))) return;
      window.DeskV1CalendarDetail.close();
      const days = dates.rangeDays(state, 0);
      const first = days[0].date, last = days.at(-1).date;
      const range = state.view === 'month' ? month.format(first) : `${fullDate.formatRange(first, last)}`;
      const workspace = store();
      const colors = campaignColors(workspace.campaigns);
      const model = select(workspace, dayKey(first), dayKey(last), state);
      const attention = state.filter !== 'all';
      const view = attention ? 'list' : state.view;
      el.innerHTML = `<div class="desk-v1-calendar desk-v1-calendar-home" data-home-view-mode="${view}" data-home-selected="${state.selectedDay}" ${state.trayCollapsed ? 'data-tray-collapsed' : ''}>
        ${rail(workspace, state, model.attentionPosts, colors)}
        <main class="dc-calendar-main" aria-label="Post calendar">
          <header class="dc-calendar-tools">
            ${attention ? '' : '<div class="dc-date-nav"><button type="button" data-home-shift="-1" aria-label="Previous range">‹</button><button type="button" data-home-shift="0">Today</button><button type="button" data-home-shift="1" aria-label="Next range">›</button></div>'}
            <h2 data-home-range aria-live="polite">${esc(attention ? words[state.filter] : range)}</h2>
            <div class="dc-views" aria-label="Calendar layout">${[['week', 'Week'], ['month', 'Month'], ['list', 'List']].map(([key, label]) =>
              `<button type="button" data-home-view="${key}" aria-pressed="${key === view}">${label}</button>`).join('')}</div>
            <button type="button" class="dc-new-post" data-home-new-post="">+ New post</button>
          </header>
          <div class="dc-board">${attention ? attentionList(model.attentionPosts[state.filter], colors) : grid(days, model, state, todayKey(), colors)}</div>
          <footer class="dc-legend" aria-label="Post statuses">${Object.keys(words).map((status) => statusPill(status)).join('')}</footer>
        </main>
        ${tray.html(workspace, state, colors)}
      </div>`;
      const active = el.querySelector(`[data-home-day="${state.selectedDay}"]`);
      if (active && (state.view === 'month' || state.dayPicked)) active.dataset.selected = '';
      bind(el, state, repaint);
    }
    repaint();
  }
  window.deskV1RenderCalendarHome = render;
})();
