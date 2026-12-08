// Calendar Home lists undated posts across the campaigns selected in its rail.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const when = window.DeskV1CalendarDates.versionWhen;
  const { status, priority, words } = window.DeskV1CalendarHomeData;
  const preference = 'desk-v1-calendar-tray-collapsed';
  const kinds = { post: 'Post', article: 'Article', image: 'Image', video: 'Video' };

  function hasText(body) {
    if (!body?.trim()) return false;
    const template = document.createElement('template');
    template.innerHTML = body;
    return !!template.content.textContent.trim();
  }

  function card(family, campaign, versions, channels) {
    const attached = versions.filter((version) => channels.has(version.channelId));
    const assets = family.assets || [];
    const image = assets.find((asset) => asset.kind === 'image' && asset.src);
    const kind = kinds[family.kind] || 'Post';
    const missing = ['date'];
    if (!attached.length) missing.push('account');
    if (![family.body, ...versions.map((version) => version.body)].some(hasText)) missing.push('text');
    if (!assets.length) missing.push('media');
    const states = versions.map((version) => status({ version, when: null }, campaign, channels.get(version.channelId)));
    const state = priority.find((key) => states.includes(key)) || (family.draft?.status === 'in_review' ? 'review' : 'draft');
    const rendering = family.render?.status === 'rendering';
    const progress = Math.max(0, Math.min(100, Number(family.render?.progress) || 0));
    return `<article class="dc-tray-card" data-home-tray-post="${esc(family.id)}" data-cal-preview-family="${esc(family.id)}">
      ${image ? `<img class="dc-tray-thumb" src="${esc(image.src)}" alt="" draggable="false" loading="lazy">`
        : `<span class="dc-tray-thumb" aria-hidden="true">${kind}</span>`}
      <div class="dc-tray-copy">
        <button type="button" class="dc-tray-edit" data-home-tray-edit="${esc(family.id)}">${esc(family.title)}</button>
        <span class="dc-tray-meta">${kind} · ${rendering ? `Rendering ${progress}%` : words[state]}</span>
        ${rendering ? `<progress value="${progress}" max="100" aria-label="Rendering ${esc(family.title)}"></progress>` : ''}
        <span class="dc-tray-missing">Missing: ${missing.join(', ')}</span>
        ${versions.length ? `<span class="dc-tray-meta">Undated accounts: ${esc([...new Set(versions.map((version) => {
          const account = channels.get(version.channelId);
          return account?.label || account?.identity || account?.platform || version.channelId || 'No account';
        }))].join(', '))}</span>` : ''}
      </div>
      <div class="dc-tray-actions">
        ${window.DeskV1CalendarPreview.button(family.title)}
        ${campaign ? `<button type="button" data-unsched-family="${esc(family.id)}" aria-label="Place ${esc(family.title)}" aria-haspopup="dialog">Place…</button>` : ''}
        ${window.DeskV1AgentButton.html({ surface: 'piece', campaignId: campaign?.id, pieceId: family.id,
          projectId: family.projectId || campaign?.projectId, title: family.title, compact: true })}
        ${window.DeskV1PostActions.button(family)}
      </div>
    </article>`;
  }

  function html(workspace, state, colors, suggested) {
    const { versions } = window.DeskV1ComposerChannels;
    const groups = new Map(workspace.campaigns
      .filter((campaign) => !state.excludedCampaigns.has(campaign.id))
      .map((campaign) => [campaign.id, { campaign, cards: [], suggestions: [] }]));
    if (!state.excludedCampaigns.has('')) groups.set(null, { campaign: null, cards: [], suggestions: [] });
    const channels = new Map(workspace.channels.map((channel) => [channel.id, channel]));
    let count = 0;
    for (const family of workspace.families) {
      const group = groups.get(family.campaignId ?? null);
      if (!group || family.suggestion || family.archivedAt || window.DeskV1PostActions.skipped(family)) continue;
      const active = versions(family);
      if (window.DeskV1CalendarPlannedDraft.when(family) && !active.some(when)) continue;
      const undated = active.filter((version) => !when(version));
      if (active.length && !undated.length) continue;
      group.cards.push(card(family, group.campaign, undated, channels));
      count += 1;
    }
    for (const entry of suggested || []) {
      groups.get(entry.campaign.id)?.suggestions.push(window.DeskV1CalendarSuggestions.html(entry, colors));
    }
    const badge = `<span class="dc-count" data-home-tray-count>${count}</span>`;
    return `<aside class="dc-tray" aria-label="Unscheduled posts" ${state.traySheet ? 'data-sheet' : ''}>
      <button class="dc-tray-chip" type="button" data-home-tray-sheet aria-expanded="${state.traySheet}" aria-controls="dc-tray-panel">Unscheduled ${badge}<span aria-hidden="true">${state.traySheet ? 'Close ×' : 'Open ›'}</span></button>
      <section class="dc-tray-panel" id="dc-tray-panel" aria-labelledby="dc-tray-title">
        <header class="dc-tray-heading">
          <button class="dc-tray-toggle" type="button" data-home-tray-collapse aria-expanded="${!state.trayCollapsed}" aria-controls="dc-tray-groups">
            <strong id="dc-tray-title">Unscheduled</strong>${badge}<span class="dc-tray-chevron" aria-hidden="true">${state.trayCollapsed ? '‹' : '›'}</span>
          </button>
          ${window.DeskV1AgentButton.html()}
          <div class="dc-tray-mobile-title"><strong>Unscheduled</strong><button type="button" data-home-tray-close aria-label="Close Unscheduled">×</button></div>
        </header>
        <div class="dc-tray-groups" id="dc-tray-groups">
          ${[...groups.values()].filter((group) => group.cards.length || group.suggestions.length).map(({ campaign, cards, suggestions }) => `<section
              class="dc-tray-group" data-home-tray-campaign="${esc(campaign?.id)}" style="--dc-campaign:${colors.get(campaign?.id ?? null)}">
            <h3>${esc(campaign?.plan?.title || (campaign ? 'Untitled campaign' : 'No campaign'))}<span>${cards.length}</span></h3>${cards.join('')}${suggestions.join('')}</section>`).join('')
            || '<p class="dc-tray-empty">No unscheduled posts.</p>'}
        </div>
      </section>
    </aside>`;
  }

  function collapsed() {
    try { return localStorage.getItem(preference) === 'true'; } catch { return false; }
  }

  function bind(root, state, repaint, openPost) {
    root.querySelectorAll('[data-home-tray-edit]').forEach((button) => button.onclick = () => {
      if (button.closest('.dc-tray-card').querySelector('[data-dragged="true"]')) return;
      const family = window.DeskV1Store.state().families.find((item) => item.id === button.dataset.homeTrayEdit);
      if (family) openPost(family);
    });
    const placement = window.DeskV1CalendarPlacement;
    const toggle = '[data-home-tray-collapse]';
    const chip = '[data-home-tray-sheet]';
    const body = root.parentElement;
    const repaintFocus = (selector) => {
      repaint();
      body.querySelector(selector)?.focus({ preventScroll: true });
    };
    root.querySelector(toggle).onclick = () => {
      state.trayCollapsed = !state.trayCollapsed;
      try { localStorage.setItem(preference, String(state.trayCollapsed)); } catch { /* storage can be disabled */ }
      repaintFocus(toggle);
    };
    const flipSheet = () => {
      state.traySheet = !state.traySheet;
      repaintFocus(state.traySheet ? '[data-home-tray-close]' : chip);
    };
    root.querySelector(chip).onclick = flipSheet;
    root.querySelector('[data-home-tray-close]').onclick = flipSheet;
    root.querySelector('.dc-tray').onkeydown = (event) => {
      if (event.key !== 'Escape' || !state.traySheet) return;
      event.preventDefault();
      event.stopPropagation();
      flipSheet();
    };
    placement.bind(root, repaint, {
      dragSourceSelector: '.dc-tray-card',
      targetSelector: '[data-home-day], [data-home-day-pick]',
      timeForDay: window.DeskV1CalendarDates.noonOn,
      channelFor: (family) => {
        const composer = window.DeskV1ComposerChannels;
        const campaign = window.DeskV1Store.state().campaigns.find((item) => item.id === family.campaignId);
        const existing = composer.versions(family).map((version) => version.channelId);
        const available = composer.accounts(campaign).map((channel) => channel.id);
        return [...existing, ...available].find((id) => !state.excludedAccounts.has(id) && !placement.reason(family, id));
      },
      focusAfterPlace: () => body.querySelector(state.traySheet ? '[data-home-tray-close]' : toggle)?.focus({ preventScroll: true }),
    });
  }

  window.DeskV1CalendarHomeTray = { html, bind, collapsed };
})();
