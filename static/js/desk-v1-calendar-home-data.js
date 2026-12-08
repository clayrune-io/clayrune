/* The Desk workspace already includes every campaign, account and dated version. */
(function () {
  const dates = window.DeskV1CalendarDates;
  const attention = window.DeskV1CalendarAttention;
  const card = window.DeskV1CalendarCard;
  const words = {
    draft: 'Draft', review: 'To review', approved: 'Approved', scheduled: 'Scheduled',
    published: 'Published', failed: 'Failed', passed: 'Time passed', held: 'Held',
  };
  const priority = ['passed', 'held', 'failed', 'review', 'draft', 'approved', 'scheduled', 'published'];
  const states = {
    needs_review: 'review', approved: 'approved', scheduled: 'scheduled',
    sending: 'scheduled', submitted: 'scheduled', failed: 'failed', unknown_outcome: 'failed',
    verified_published: 'published', you_reported: 'published', published: 'published', blocked: 'held',
  };
  const palette = ['#aa5618', '#236f94', '#7753a3', '#28775f', '#a44e69', '#586f28'];

  function color(id) {
    let hash = 0;
    for (const letter of id) hash = (Math.imul(hash, 31) + letter.codePointAt(0)) >>> 0;
    return palette[hash % palette.length];
  }

  function status(item, campaign, channel) {
    const state = item.version.state;
    const known = Object.hasOwn(states, state) ? states[state] : 'draft';
    if (['published', 'failed'].includes(known) || ['sending', 'submitted'].includes(state)) return known;
    if (attention.passed(item.version, item.when)) return 'passed';
    if (card.effectiveState(item, channel) === 'held' || window.DeskV1Reapproval.awaiting(campaign)) return 'held';
    return known;
  }

  function liveBanners(campaigns, first, last) {
    return campaigns.flatMap((campaign) => {
      if (!['active', 'paused'].includes(campaign.state)) return [];
      const startInstant = campaign.startedAt ? new Date(campaign.startedAt) : null;
      const start = startInstant && !isNaN(startInstant) ? dates.dayKey(startInstant) : '';
      const end = campaign.plan?.end?.date || '';
      if ((start && start > last) || (end && end < first)) return [];
      return [{ campaign, start, end }];
    });
  }

  function select(workspace, first, last, { excludedCampaigns, excludedAccounts, filter }) {
    const campaigns = new Map(workspace.campaigns.map((campaign) => [campaign.id, campaign]));
    const channels = new Map(workspace.channels.map((channel) => [channel.id, channel]));
    const posts = new Map();
    const counts = { review: 0, passed: 0 };

    for (const family of workspace.families) {
      const campaign = campaigns.get(family.campaignId);
      if (family.archivedAt || !campaign || excludedCampaigns.has(campaign.id)) continue;
      const byDay = new Map();
      for (const version of family.versions || []) {
        if (['archived', 'skipped'].includes(version.state) || excludedAccounts.has(version.channelId)) continue;
        const when = dates.versionWhen(version);
        if (!when) continue;
        const day = dates.dayKey(when);
        if (day < first || day > last) continue;
        const channel = channels.get(version.channelId);
        const item = { family, version, when, channel };
        item.status = status(item, campaign, channel);
        if (!byDay.has(day)) byDay.set(day, []);
        byDay.get(day).push(item);
      }
      for (const [day, versions] of byDay) {
        const review = versions.filter((item) => item.version.state === 'needs_review');
        const passed = versions.filter((item) => item.status === 'passed');
        counts.review += Number(review.length > 0);
        counts.passed += Number(passed.length > 0);
        const candidates = filter === 'review' ? review : filter === 'passed' ? passed : versions;
        const item = candidates.slice().sort((a, b) => priority.indexOf(a.status) - priority.indexOf(b.status) || a.when - b.when)[0];
        if (!item) continue;
        const accounts = [...new Set(versions.map((v) => v.channel).filter(Boolean))];
        if (!posts.has(day)) posts.set(day, []);
        posts.get(day).push({ ...item, campaign, accounts });
      }
    }
    for (const entries of posts.values()) entries.sort((a, b) => a.when - b.when);
    const banners = liveBanners(workspace.campaigns.filter((campaign) => !excludedCampaigns.has(campaign.id)), first, last);
    return { posts, counts, banners };
  }

  window.DeskV1CalendarHomeData = { select, color, words };
})();
