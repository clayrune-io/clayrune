/* The Desk workspace already includes every campaign, account and dated version. */
(function () {
  const dates = window.DeskV1CalendarDates;
  const attention = window.DeskV1CalendarAttention;
  const card = window.DeskV1CalendarCard;
  const words = {
    draft: 'Draft', review: 'To review', approved: 'Approved', scheduled: 'Scheduled',
    published: 'Published', failed: 'Failed', not_posted: 'Did not post', passed: 'Time passed', held: 'Held',
  };
  const priority = ['passed', 'held', 'failed', 'review', 'draft', 'approved', 'scheduled', 'published', 'not_posted'];
  const states = {
    needs_review: 'review', approved: 'approved', scheduled: 'scheduled',
    sending: 'scheduled', submitted: 'scheduled', failed: 'failed', unknown_outcome: 'failed', not_posted: 'not_posted',
    verified_published: 'published', you_reported: 'published', published: 'published', blocked: 'held',
  };
  const palette = ['#aa5618', '#236f94', '#7753a3', '#28775f', '#a44e69', '#586f28'];

  function campaignColors(campaigns) {
    const colors = new Map([[null, '#80796d']]);
    const used = new Set();
    let extra = 0;
    // Assign across the whole workspace so changing filters or views keeps the colours.
    // Labels made by the New campaign sheet (they carry their own colour) go
    // last, so adding one never shifts the derived colour of an older campaign.
    const rank = (id) => Number(id.startsWith('camp-label-'));
    for (const id of campaigns.map((campaign) => campaign.id).sort().sort((a, b) => rank(a) - rank(b))) {
      let hash = 0;
      for (const letter of id) hash = (Math.imul(hash, 31) + letter.codePointAt(0)) >>> 0;
      const preferred = hash % palette.length;
      let color;
      if (used.size < palette.length) {
        let slot = preferred;
        while (used.has(palette[slot])) slot = (slot + 1) % palette.length;
        color = palette[slot];
        used.add(color);
      } else {
        color = `hsl(${extra * 137.507764 % 360} 56% 34%)`;
        extra += 1;
      }
      colors.set(id, color);
    }
    // A picked colour wins. Its derived one stays reserved above, so picking
    // for one campaign does not repaint another.
    for (const campaign of campaigns) {
      const picked = window.DeskV1CampaignPalette.hex(campaign.color);
      if (picked) colors.set(campaign.id, picked);
    }
    return colors;
  }

  function status(item, campaign, channel) {
    const state = item.version.state;
    const known = Object.hasOwn(states, state) ? states[state] : 'draft';
    if (['published', 'failed', 'not_posted'].includes(known) || ['sending', 'submitted'].includes(state)) return known;
    if (attention.passed(item.version, item.when)) return 'passed';
    if (card.effectiveState(item, channel) === 'held') return 'held';
    if (window.DeskV1AutopilotMarks.covered(item.version)) return 'scheduled';
    return known;
  }

  function oldestFirst(a, b) {
    return (a.when?.getTime() ?? Infinity) - (b.when?.getTime() ?? Infinity)
      || String(a.family.createdAt || '').localeCompare(String(b.family.createdAt || ''))
      || a.family.id.localeCompare(b.family.id);
  }

  function select(workspace, first, last, { excludedCampaigns, excludedAccounts }) {
    const campaigns = new Map(workspace.campaigns.map((campaign) => [campaign.id, campaign]));
    const channels = new Map(workspace.channels.map((channel) => [channel.id, channel]));
    const reservations = new Map(workspace.campaigns.flatMap((campaign) => window.DeskV1Slots.list(campaign)
      // The retired planner could fill a slot without writing a date to the version.
      .filter((slot) => !slot.channelId && slot.filled?.versionId)
      .map((slot) => [slot.filled.versionId, window.DeskV1Slots.date(slot)])));
    const posts = new Map();
    const attentionPosts = { review: [], passed: [], archived: [] };
    const reviewVersions = [];

    for (const family of workspace.families) {
      if (family.suggestion) continue;
      const campaign = campaigns.get(family.campaignId);
      if ((family.campaignId && !campaign) || excludedCampaigns.has(campaign?.id ?? '')) continue;
      const shelf = window.DeskV1CampaignArchive;
      const versions = shelf.posts(campaign, family.versions || []);
      if (family.archivedAt || window.DeskV1PostActions.skipped(family) || (shelf.archived(campaign) && !versions.length)) {
        if (!versions.length || versions.some((version) => !excludedAccounts.has(version.channelId))) {
          attentionPosts.archived.push({ family, campaign });
        }
        continue;
      }
      const byDay = new Map();
      const matches = { review: [], passed: [] };
      for (const version of shelf.posts(campaign, window.DeskV1ComposerChannels.versions(family))) {
        if (excludedAccounts.has(version.channelId)) continue;
        const reserved = reservations.get(version.id);
        const when = dates.versionWhen(version) || (reserved && !isNaN(reserved) ? reserved : null);
        const channel = channels.get(version.channelId);
        const item = { family, version, when, channel, campaign };
        item.status = status(item, campaign, channel);
        if (window.DeskV1AutopilotMarks.queued(version)) {
          matches.review.push(item);
          reviewVersions.push(item);
        }
        if (item.status === 'passed') matches.passed.push(item);
        if (!when) continue;
        const day = dates.dayKey(when);
        if (day < first || day > last) continue;
        if (!byDay.has(day)) byDay.set(day, []);
        byDay.get(day).push(item);
      }
      for (const [filter, entries] of Object.entries(matches)) {
        if (!entries.length) continue;
        entries.sort(oldestFirst);
        const accounts = [...new Set(entries.map((item) => item.channel).filter(Boolean))];
        attentionPosts[filter].push({ ...entries[0], accounts });
      }
      const planned = window.DeskV1CalendarPlannedDraft.when(family);
      if (planned && !versions.some(dates.versionWhen)) {
        const day = dates.dayKey(planned);
        if (day >= first && day <= last) {
          if (!posts.has(day)) posts.set(day, []);
          posts.get(day).push({ family, campaign, when: planned, status: 'draft', accounts: [] });
        }
      }
      for (const [day, versions] of byDay) {
        const item = versions.sort((a, b) => priority.indexOf(a.status) - priority.indexOf(b.status) || a.when - b.when)[0];
        const accounts = [...new Set(versions.map((v) => v.channel).filter(Boolean))];
        if (!posts.has(day)) posts.set(day, []);
        posts.get(day).push({ ...item, accounts, versions });
      }
    }
    for (const entries of posts.values()) entries.sort((a, b) => a.when - b.when);
    for (const entries of Object.values(attentionPosts)) entries.sort(oldestFirst);
    return { posts, attentionPosts, reviewVersions: reviewVersions.sort(oldestFirst) };
  }

  window.DeskV1CalendarHomeData = { select, campaignColors, status, priority, words };
})();
