// To review: one card for every version waiting on a person, across campaigns and
// posts with no campaign. Calendar Home calls items / html / bind; nothing here
// renders anywhere else.
//
// Approve on a card is the existing per-version approve route. Approve all sends
// the list the confirm sheet showed to /api/desk/review/approve-all. Each names
// the digest of what was on screen (desk-v1-approval.js), and the server stamps
// only what still matches it. Both go through the passcode sheet: this file never
// sees the passcode and decides nothing about who may approve.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store;
  const data = () => store().state();
  const kit = () => window.DeskV1Kit;
  const MAX = 50;
  const PENDING_CLAIM = ['removed', 'accepted', 'edited'];

  const accountName = (item) => item.channel?.label || item.channel?.identity || item.channel?.platform || 'Unknown account';
  const campaignName = (campaign) => campaign?.plan?.title || (campaign ? 'Untitled campaign' : 'No campaign');
  const textOf = (item) => item.version.body || item.family.body || '';
  const byHand = (channel) => ['manual', 'assisted'].includes(channel?.capability);
  const firstLine = (item) => textOf(item).split('\n').map((line) => line.trim()).find(Boolean) || item.family.title;

  function whenText(date) {
    const cfg = (typeof _globalConfig !== 'undefined' && _globalConfig) || {};
    return new Intl.DateTimeFormat(undefined, {
      timeZone: cfg.user_timezone || undefined,
      weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    }).format(date);
  }

  function items(workspace, { excludedCampaigns, excludedAccounts }) {
    const campaigns = new Map(workspace.campaigns.map((campaign) => [campaign.id, campaign]));
    const channels = new Map(workspace.channels.map((channel) => [channel.id, channel]));
    const out = [];
    for (const family of workspace.families) {
      const campaign = campaigns.get(family.campaignId);
      if ((family.campaignId && !campaign) || excludedCampaigns.has(campaign?.id ?? '')) continue;
      if (family.archivedAt || window.DeskV1PostActions.skipped(family)) continue;
      for (const version of window.DeskV1ComposerChannels.versions(family)) {
        if (version.state !== 'needs_review' || excludedAccounts.has(version.channelId)) continue;
        out.push({ family, version, campaign, channel: channels.get(version.channelId),
          when: window.DeskV1CalendarDates.versionWhen(version) });
      }
    }
    return out.sort((a, b) => (a.when?.getTime() ?? Infinity) - (b.when?.getTime() ?? Infinity)
      || String(a.family.createdAt || '').localeCompare(String(b.family.createdAt || ''))
      || a.family.id.localeCompare(b.family.id));
  }

  // What X charges to send this one through its API. Nothing for any other account.
  const price = (item) => (item.channel?.platform === 'x' && !byHand(item.channel) ? item.version.xPostPrice || 0 : 0);
  const dollars = (amount) => `$${amount.toFixed(3).replace(/0$/, '')}`;
  function totalLine(listed) {
    const priced = listed.filter((item) => price(item));
    if (!priced.length) return '';
    const cents = Math.round(priced.reduce((sum, item) => sum + price(item), 0) * 100 + 1e-6);
    return `${priced.length} ${priced.length === 1 ? 'post' : 'posts'} on X, about $${(cents / 100).toFixed(2)}`;
  }
  const attached = (family) => (family.assets || []).map((asset) => asset.title || asset.kind).join(', ');

  // The reasons the review screen disables Approve for (desk-v1-review.js
  // _primaryInfo). The server refuses most of them too; the video one it does not.
  function blocker(item) {
    const { family, version, channel, when } = item;
    if (!channel) return 'The account this post is for is not in the workspace';
    if (store().live() && channel.publish && !channel.publish.ready) {
      return `${accountName(item)} cannot publish: ${channel.publish.reason || 'not connected'}`;
    }
    if (channel.health === 'held') return `Reconnect ${accountName(item)} first`;
    if (family.kind === 'video' && !window.DeskV1ReviewVideo.ready(family, version)) return 'Render this video before it can be approved';
    if (window.DeskV1CalendarAttention.passed(version, when)) return 'The time has passed: pick a new time first';
    const state = version.claimsState || {};
    if ((version.claims || []).some((claim) => !claim.source && !PENDING_CLAIM.includes(state[claim.id]?.status))) {
      return 'A claim still needs a source: open Review';
    }
    return '';
  }

  // What approving does to this one, said before the person approves it.
  function consequence(item) {
    if (byHand(item.channel)) return item.when ? `${whenText(item.when)} · you post it` : 'No time set · you post it';
    return item.when ? whenText(item.when) : 'No time set · posts as soon as you approve';
  }

  function card(item, colors) {
    const { family, version, campaign } = item;
    const why = blocker(item);
    const back = window.DeskV1Approval.backInReview(version);
    return `<article class="dc-rq-card" data-home-post="${esc(family.id)}" data-rq-card="${esc(version.id)}"
        style="--dc-campaign:${colors.get(campaign?.id ?? null)}">
      <header>
        <strong data-rq-account>${esc(accountName(item))}</strong>
        <span data-rq-when>${esc(consequence(item))}</span>
        <span class="dc-card-campaign" data-rq-campaign>${esc(campaignName(campaign))}</span>
        ${window.DeskV1PostActions.button(family)}
      </header>
      <button type="button" class="dc-rq-open" data-home-open-piece="${esc(family.id)}" title="Open this post">
        <span class="dc-rq-text" data-rq-text>${esc(textOf(item) || family.title)}</span></button>
      ${attached(family) ? `<p class="dc-rq-note" data-rq-media>With: ${esc(attached(family))}</p>` : ''}
      ${price(item) ? `<p class="dc-rq-note" data-rq-price>X charges about ${dollars(price(item))} to post this</p>` : ''}
      ${back ? `<p class="dc-rq-blocked" data-rq-back>${esc(back)}</p>` : ''}
      ${why ? `<p class="dc-rq-blocked" data-rq-blocked>${esc(why)}</p>` : ''}
      <div class="dc-rq-actions">
        <button type="button" class="btn-secondary" data-rq-review="${esc(version.id)}">Review</button>
        <button type="button" class="btn-add" data-rq-approve="${esc(version.id)}" ${why ? 'disabled' : ''}>Approve</button>
      </div>
    </article>`;
  }

  function resultsHTML(results) {
    if (!results?.length) return '';
    return `<section class="dc-rq-results" data-rq-results role="status">
      <ul>${results.map((row) => `<li data-rq-result="${esc(row.versionId)}" data-result="${esc(row.result)}">
        <strong>${esc(row.who)}</strong> <span>${esc(row.line)}</span><span class="dc-rq-outcome">${esc(row.message)}</span>
        ${row.task ? `<button type="button" class="btn-secondary" data-rq-task="${esc(row.versionId)}">Open the text to post</button>` : ''}
      </li>`).join('')}</ul>
      <button type="button" class="btn-secondary" data-rq-results-close>Dismiss</button>
    </section>`;
  }

  function html(workspace, state, colors) {
    const list = items(workspace, state);
    const ready = list.filter((item) => !blocker(item)).length;
    return `<div class="dc-rq" data-rq>
      ${resultsHTML(state.reviewResults)}
      ${list.length ? `<div class="dc-rq-bar">
        <button type="button" class="btn-add" data-rq-all ${ready && !state.reviewBusy ? '' : 'disabled'}>Approve all (${Math.min(ready, MAX)})</button>
      </div>` : ''}
      ${list.map((item) => card(item, colors)).join('') || '<p class="dc-attention-empty">Nothing to review.</p>'}
    </div>`;
  }

  function adopt(pieces) {
    const families = data().families;
    for (const piece of pieces) {
      const i = families.findIndex((family) => family.id === piece.id);
      if (i >= 0) families[i] = piece; else families.push(piece);
    }
  }
  const refresh = async () => adopt(await store().api('GET', '/api/desk/pieces'));

  function find(versionId) {
    for (const family of data().families) {
      const version = (family.versions || []).find((row) => row.id === versionId);
      if (version) {
        return { family, version, campaign: data().campaigns.find((c) => c.id === family.campaignId),
          channel: data().channels.find((c) => c.id === version.channelId),
          when: window.DeskV1CalendarDates.versionWhen(version) };
      }
    }
    return null;
  }

  // Built from the version as stored after the call, never from what was expected.
  function outcome(item, extra) {
    const now = find(item.version.id) || item;
    const { version, channel, when } = now;
    const row = { versionId: version.id, who: accountName(now), line: firstLine(now), result: 'approved', task: false };
    if (extra) return { ...row, ...extra };
    const reason = version.failure?.reason || '';
    if (['held', 'failed', 'unknown_outcome'].includes(version.state)) {
      return { ...row, result: 'refused', message: `Not posted. ${reason || 'Open the post to see why.'}` };
    }
    if (version.state === 'approved' && version.manual) return { ...row, task: true, message: 'Approved. Your turn to post it.' };
    if (version.state === 'scheduled') {
      const held = channel?.publish?.unattended_ok === false
        ? ' Its vault entry does not allow unattended use, so it will be held at that time.' : '';
      return { ...row, message: `Approved. It goes out ${when ? whenText(when) : 'at the time you set'}.${held}` };
    }
    if (version.state === 'verified_published') return { ...row, message: 'Published.' };
    if (version.state === 'submitted') return { ...row, message: 'Sent. Clayrune confirms it is live within a few minutes.' };
    return { ...row, message: 'Approved.' };
  }

  // Demo mode has no server: the state changes on screen only.
  function demoApprove(item) {
    item.version.state = item.when ? 'scheduled' : 'approved';
  }

  // `item` is the card as it was painted, so its digest is what the person saw.
  async function approveOne(item, state, repaint) {
    if (!item || state.reviewBusy || blocker(item)) return;
    const versionId = item.version.id;
    if (!store().live()) {
      demoApprove(item);
      state.reviewResults = [outcome(item)];
      repaint();
      return;
    }
    const name = accountName(item);
    const description = byHand(item.channel)
      ? `Re-enter your dashboard passcode to approve this post for ${name}. Nothing is posted: you get the text to post yourself.`
      : item.when
        ? `Re-enter your dashboard passcode to approve this post for ${name} at ${whenText(item.when)}. It posts from the scheduler without asking again.`
        : `Re-enter your dashboard passcode to approve and post this to ${name} now. A post cannot be unsent from here.`;
    state.reviewBusy = true;
    try {
      const url = `/api/desk/pieces/${encodeURIComponent(item.family.id)}/versions/${encodeURIComponent(versionId)}/approve`;
      const body = JSON.stringify({ digest: item.version.approvalDigest || '' });
      const res = await window.humanProofFetch(url, { method: 'POST', body }, { title: 'Approve post', description });
      if (res === null) return;
      if (!res.ok) {
        state.reviewResults = [outcome(item, { result: 'refused', message: `Not approved. ${res.body?.error || res.body?.message || 'HTTP ' + res.status}` })];
        await refresh();
      } else {
        adopt([res.body]);
        state.reviewResults = [outcome(item)];
      }
    } catch (e) {
      kit().toast(`Not approved: ${e.message || e}`);
    } finally {
      state.reviewBusy = false;
      repaint();
    }
  }

  async function send(listed, payload, state) {
    if (!store().live()) {
      listed.forEach(demoApprove);
      state.reviewResults = listed.map((item) => outcome(item));
      return;
    }
    const count = listed.length === 1 ? 'this post' : `these ${listed.length} posts`;
    const res = await window.humanProofFetch('/api/desk/review/approve-all',
      { method: 'POST', body: JSON.stringify({ items: payload }) },
      { title: 'Approve all', description: `Re-enter your dashboard passcode to approve ${count}.` });
    if (res === null) return;
    if (!res.ok) {
      kit().toast(`Nothing was approved: ${res.body?.error || res.body?.message || 'HTTP ' + res.status}`);
      return;
    }
    await refresh();
    const answers = new Map(res.body.results.map((row) => [row.version_id, row]));
    state.reviewResults = listed.map((item) => {
      const answer = answers.get(item.version.id);
      if (answer?.result === 'approved') return outcome(item);
      if (answer?.code === 'changed_since_shown') return outcome(item, { result: 'changed', message: 'Not approved. It changed since you looked.' });
      return outcome(item, { result: 'refused', message: `Not approved. ${answer?.reason || 'No answer for this post.'}` });
    });
  }

  function confirmList(all, state, repaint) {
    const ready = all.filter((item) => !blocker(item));
    const left = all.filter((item) => blocker(item));
    const listed = ready.slice(0, MAX);
    if (!listed.length) { kit().toast('None of these can be approved yet. Each card says why.'); return; }
    const atOnce = listed.filter((item) => !item.when && !byHand(item.channel)).length;
    // What the sheet shows, captured before anything can change underneath it.
    const payload = listed.map((item) => ({
      piece_id: item.family.id, version_id: item.version.id, digest: item.version.approvalDigest || '',
    }));
    const total = totalLine(listed);
    const row = (item, detail) => `<li data-rq-confirm="${esc(item.version.id)}">
      <strong>${esc(accountName(item))}</strong> <span>${esc(detail)}</span><span class="dc-rq-line">${esc(firstLine(item))}</span>
      ${attached(item.family) ? `<span class="dc-rq-note">With: ${esc(attached(item.family))}</span>` : ''}</li>`;
    kit().openConfirmSheet({
      title: `Approve ${listed.length} ${listed.length === 1 ? 'post' : 'posts'}`,
      bodyHTML: `
        ${atOnce ? `<p class="dc-rq-warn" data-rq-now>${atOnce} ${atOnce === 1 ? 'has' : 'have'} no time and will post as soon as you approve.</p>` : ''}
        <ul class="dc-rq-list">${listed.map((item) => row(item, consequence(item))).join('')}</ul>
        ${total ? `<p data-rq-total>${esc(total)}</p>` : ''}
        ${ready.length > MAX ? `<p data-rq-more>${ready.length - MAX} more are not in this approval. At most ${MAX} at a time.</p>` : ''}
        ${left.length ? `<p data-rq-left>Not included:</p><ul class="dc-rq-list">${left.map((item) => row(item, blocker(item))).join('')}</ul>` : ''}`,
      confirmLabel: `Approve ${listed.length}`,
      onConfirm: async () => {
        state.reviewBusy = true;
        try { await send(listed, payload, state); }
        catch (e) { kit().toast(`The approval did not finish: ${e.message || e}. Check each post before approving again.`); }
        finally { state.reviewBusy = false; repaint(); }
      },
    });
  }

  async function approveAll(state, repaint) {
    if (state.reviewBusy) return;
    state.reviewBusy = true;
    try {
      if (store().live()) await refresh();      // the sheet lists what the server holds now
    } catch (e) {
      kit().toast(`Could not read the posts: ${e.message || e}. Nothing was approved.`);
      return;
    } finally {
      state.reviewBusy = false;
    }
    repaint();
    confirmList(items(data(), state), state, repaint);
  }

  function openReview(versionId, resultVersionId) {
    const item = find(versionId);
    if (!item) return;
    window.DeskV1CalendarPreview?.hide();
    window.deskV1Nav('review', { campaignId: item.family.campaignId, versionId, resultVersionId });
  }

  function bind(root, state, repaint) {
    const queue = root.querySelector('[data-rq]');
    if (!queue) return;
    queue.querySelectorAll('[data-rq-review]').forEach((btn) => btn.onclick = () => openReview(btn.dataset.rqReview));
    queue.querySelectorAll('[data-rq-task]').forEach((btn) => btn.onclick = () => openReview(btn.dataset.rqTask, btn.dataset.rqTask));
    queue.querySelectorAll('[data-rq-approve]').forEach((btn) => {
      const painted = find(btn.dataset.rqApprove);
      btn.onclick = () => approveOne(painted, state, repaint);
    });
    const all = queue.querySelector('[data-rq-all]');
    if (all) all.onclick = () => approveAll(state, repaint);
    const close = queue.querySelector('[data-rq-results-close]');
    if (close) close.onclick = () => { state.reviewResults = null; repaint(); };
  }

  window.DeskV1ReviewQueue = { items, html, bind, blocker };
})();
