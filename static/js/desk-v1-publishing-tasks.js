// Open a by-hand publishing task from Review or the Desk calendar.
(function () {
  const esc = value => window.esc(String(value ?? ''));
  const pending = version => !!version.manual && !version.deleted && ['approved', 'scheduled'].includes(version.state);
  const failedRelease = version => version.state === 'failed' && version.approved?.publish_now;
  const waiting = version => pending(version) || (!version.deleted && (failedRelease(version) || ['submitted', 'unknown_outcome'].includes(version.state)));

  function items(workspace, filters) {
    return workspace.families.filter(family => !family.archivedAt && !filters.excludedCampaigns.has(family.campaignId || ''))
      .flatMap(family => (family.versions || []).filter(version => waiting(version) && !filters.excludedAccounts.has(version.channelId))
        .map(version => ({ family, version })));
  }

  function list(rows) {
    if (!rows.length) return '<p class="dc-attention-empty">No pending publishing tasks.</p>';
    return `<div class="dc-archived-posts">${rows.map(({ family, version }) =>
      `<article class="dc-archived-post"><button type="button" data-open-publishing-task="${esc(version.id)}"
         data-campaign="${esc(family.campaignId)}">${esc(version.manual?.title || (failedRelease(version) ? 'Publish failed: ' : 'Confirm publication: ') + family.title)}</button></article>`).join('')}</div>`;
  }

  function bind(root) {
    for (const b of root.querySelectorAll('[data-open-publishing-task]')) {
      b.onclick = () => window.deskV1Nav('review', { campaignId: b.dataset.campaign || null,
        versionId: b.dataset.openPublishingTask, resultVersionId: b.dataset.openPublishingTask });
    }
  }

  function destination(task, channel) {
    if (task.platform === 'x') {
      return [task.share_url?.startsWith('https://x.com/intent/post?') ? task.share_url : 'https://x.com/', task.share_url ? 'Open X with the text ready' : 'Open X'];
    }
    if (task.platform === 'linkedin') {
      const org = channel?.organization_id;
      return [/^\d+$/.test(org) ? `https://www.linkedin.com/company/${org}/admin/` : 'https://www.linkedin.com/feed/', 'Open LinkedIn'];
    }
    if (task.platform === 'blog') {
      const id = channel?.identity?.trim() || '';
      const address = /^https?:\/\//i.test(id) ? id : /^[\w.-]+\.[\w-]+(?:\/|$)/.test(id) ? 'https://' + id : '';
      try {
        const url = new URL(address);
        if (url.hostname && !url.username && !url.password) return [url.href, 'Open blog'];
      } catch { /* A blog can be configured with a name alone. */ }
    }
    const site = { youtube: ['https://studio.youtube.com/', 'Open YouTube Studio'],
      instagram: ['https://www.instagram.com/', 'Open Instagram'], tiktok: ['https://www.tiktok.com/upload', 'Open TikTok'] };
    if (site[task.platform]) return site[task.platform];
    return null;
  }

  function checkAccount(channel) {
    if (!channel) return '';
    const handle = (channel.identity || '').replace(/^@/, '');
    const url = channel.platform === 'x' && /^[A-Za-z0-9_]{1,15}$/.test(handle)
      ? 'https://x.com/' + handle : destination({ platform: channel.platform }, channel)?.[0];
    return url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Check the account</a>` : '';
  }

  function html(version, channel, family) {
    const task = version.manual;
    const dest = destination(task, channel);
    const link = dest ? `<a href="${esc(dest[0])}" target="_blank" rel="noopener noreferrer" data-task-share>${esc(dest[1])} ›</a>` : '';
    const attachments = (family.assets || []).map(asset => {
      const url = asset.play || asset.src || '';
      return /^\/api\/serve-(?:file|image)\?/.test(url)
        ? `<div data-task-file><a href="${esc(url)}" download>Download ${esc(asset.title || asset.kind || 'attachment')}</a></div>` : '';
    }).join('');
    return `<div data-review-task>
      <div data-task-title><strong>${esc(task.title || 'Publishing task')}</strong></div>
      <textarea readonly aria-label="Text to post" rows="5" data-task-text>${esc(task.copy_text)}</textarea>
      <div><button type="button" data-task-copy>Copy text</button> ${link}</div>${attachments}
      <div data-task-confirm>When it is up: <input type="text" data-task-url placeholder="its link (optional)" />
        <button type="button" data-task-posted>I posted it</button></div></div>`;
  }

  window.DeskV1PublishingTasks = { pending, items, list, bind, html, checkAccount, destination };
})();
