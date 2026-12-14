// Repair one publishing attempt in the mounted post. A successful repair
// returns to the existing human-proof call. No credential or passcode is kept.
(function () {
  const esc = value => window.esc(String(value ?? ''));
  const labels = {
    vault_locked: 'Unlock vault', reconnect: 'Reconnect account', handoff: 'Publish this post by hand',
    change_account: 'Choose a publishing account', edit_media: 'Edit attachments', edit_post: 'Edit post', campaign_budget: 'Change campaign budget',
    campaign_held: 'Review campaign status', x_billing: 'Resolve X billing', retry: 'Continue publishing',
    changed_since_shown: 'Review the updated post',
  };
  function button(code, channel) {
    if (!code) return '';
    if (code === 'account_not_ready' || code === 'reconnect') {
      code = channel?.account_kind === 'own_website' ? 'retry' : channel?.platform === 'x' ? 'reconnect' : 'handoff';
    }
    if (code === 'media') code = 'edit_media';
    if (!Object.hasOwn(labels, code)) code = 'retry';
    return `<button type="button" class="desk-v1-conn-btn" data-publish-fix="${esc(code)}">${labels[code]}</button>`;
  }

  function reconnectRelease(family, version, channel) {
    if (channel?.platform === 'x' && version.state === 'failed' && version.failure?.code === 'reconnect' && version.approved?.publish_now
        && version.approved.digest === version.approvalDigest) {
      return { piece_id: family.id, version_id: version.id, digest: version.approvalDigest, failed_at: version.failure.at };
    }
    return null;
  }

  function open(el, trigger, family, version, { retry, refresh }) {
    const host = el.querySelector('[data-publish-step]');
    if (!host) return;
    const code = trigger.dataset.publishFix;
    const state = window.DeskV1Store.state();
    const channel = state.channels.find(c => c.id === version.channelId);
    const camp = state.campaigns.find(c => c.id === family.campaignId);
    // A late response cannot reopen a post the person left or retry twice.
    const step = document.createElement('section');
    host.replaceChildren(step);
    let finished = false;
    const resume = (byHand = false) => {
      if (!step.isConnected || finished) return;
      finished = true;
      retry(byHand);
    };
    const fail = e => { if (step.isConnected) step.textContent = e.message || String(e); };
    function after(event, matches) {
      const controller = new AbortController();
      const observer = new MutationObserver(() => { if (!step.isConnected) clean(); });
      function clean() { observer.disconnect(); controller.abort(); }
      observer.observe(document.body, { childList: true, subtree: true });
      window.addEventListener(event, e => {
        if (!matches || matches(e)) { clean(); resume(); }
      }, { signal: controller.signal });
    }
    if (code === 'handoff') { resume(true); return; }
    if (code === 'retry') { resume(); return; }
    if (code === 'vault_locked') {
      after('vault-unlocked');
      window.openVaultUnlock();
      return;
    }
    if (code === 'reconnect') {
      const release = reconnectRelease(family, version, channel);
      const signin = window.DeskV1AccountSignin;
      const facet = { id: 'api', key: 'reauth', release };
      const paint = () => {
        if (!step.isConnected) return;
        step.innerHTML = signin.html(channel, facet) + signin.html(channel, facet, true);
        signin.bind(step, channel, paint, release);
      };
      // A bound reconnect resumes on the server. The result panel observes its receipt.
      if (!release) after('desk-account-signed-in', event => event.detail === channel.id);
      paint();
      if (signin.canStart(channel, facet)) signin.start(channel, 'api', null, step, paint, release);
      return;
    }
    if (code === 'campaign_budget' && camp) {
      const initial = Number(camp.how?.budget?.amount || 0);
      step.innerHTML = `<label>New campaign budget ($) <input type="number" step="0.01" min="0" value="${esc(initial)}"></label>
        <button type="button">Save budget and continue</button><span role="status"></span>`;
      step.querySelector('button').onclick = () => {
        const amount = step.querySelector('input').valueAsNumber;
        if (!(Number.isFinite(amount) && amount > initial)) { step.querySelector('[role=status]').textContent = 'Enter a higher campaign budget.'; return; }
        window.DeskV1LimitEdits.limit(camp, { label: 'Budget', apply: c => {
          c.how = { ...c.how, budget: { source: 'own', amount } };
        }, repaint: () => { if (camp.how?.budget?.amount === amount) resume(); } }).catch(fail);
      };
      return;
    }
    if (code === 'campaign_held' && camp) {
      const paused = camp.state === 'paused';
      const label = paused ? 'Resume campaign' : 'Reopen campaign as draft';
      window.DeskV1Kit.openConfirmSheet({
        title: label + '?', body: 'This can also restart other eligible campaign work.',
        confirmLabel: label, cancelLabel: 'Cancel', onConfirm: async () => {
          try {
            await window.deskV1AfterCampaignSaved(camp.id);
            const saved = await window.DeskV1Store.api('PATCH', '/api/desk/campaigns/' + encodeURIComponent(camp.id) + '?shape=v1',
              { state: paused ? 'active' : 'draft' });
            Object.assign(camp, saved);
            resume();
          } catch (e) { fail(e); }
        },
      });
      return;
    }
    if (code === 'change_account') {
      const choices = state.channels.filter(c => !c.preview && c.id !== version.channelId
        && !family.versions.some(v => v.channelId === c.id && !v.deleted));
      step.innerHTML = choices.length
        ? `<label>Publish this version to <select>${choices.map(c => `<option value="${esc(c.id)}">${esc(c.label || c.identity)}</option>`).join('')}</select></label>
           <button type="button">Review this destination</button>`
        : 'Connect a publishing account in Desk Connections to continue.';
      const pick = step.querySelector('button');
      if (pick) pick.onclick = async () => {
        try {
          await window.DeskV1Store.api('PATCH', `/api/desk/pieces/${encodeURIComponent(family.id)}/versions/${encodeURIComponent(version.id)}`,
            { account_id: step.querySelector('select').value });
          if (step.isConnected) await refresh(false);
        } catch (e) { fail(e); }
      };
      return;
    }
    if (code === 'edit_media' || code === 'edit_post') {
      const media = window.DeskV1PieceMedia;
      const paint = () => {
        step.innerHTML = `<label>Post text<textarea rows="5">${esc(version.body || family.body || '')}</textarea></label>
          <div data-files>${media.thumbsHTML(family)}</div>
          <button type="button" data-add>Add attachment</button> <button type="button" data-save>Review changes and continue</button>`;
        const files = step.querySelector('[data-files]');
        const drawFiles = () => { files.innerHTML = media.thumbsHTML(family); media.wire(files, family, drawFiles); };
        drawFiles();
        step.querySelector('[data-add]').onclick = event => window.deskV1WhatAddMedia(event.currentTarget, family, drawFiles);
        step.querySelector('[data-save]').onclick = async () => {
          try {
            const text = step.querySelector('textarea').value;
            await window.deskV1QueuePiece(family.id, async () => {
              if (text !== (version.body || family.body || '')) await window.DeskV1Store.api('PATCH',
                `/api/desk/pieces/${encodeURIComponent(family.id)}/versions/${encodeURIComponent(version.id)}`, { body: text });
            });
            if (step.isConnected) await refresh({ text, mediaIds: (family.assets || []).map(a => a.id), signInKey: version.signInKey, mediaKey: version.mediaKey });
          } catch (e) { fail(e); }
        };
      };
      paint();
      return;
    }
    if (code === 'x_billing') {
      step.innerHTML = '<a href="https://console.x.com/" target="_blank" rel="noopener noreferrer">Open X billing</a> <button type="button">Billing updated, continue</button>';
      step.querySelector('button').onclick = () => resume();
      return;
    }
    refresh(false).catch(fail);
  }
  window.DeskV1PublishRepair = { button, open, reconnectRelease };
})();
