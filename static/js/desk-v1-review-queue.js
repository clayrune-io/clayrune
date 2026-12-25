// To review: one card for every version waiting on a person, across campaigns and
// posts with no campaign. Calendar Home calls items / html / bind; nothing here
// renders anywhere else.
//
// Approve on a card is the existing per-version approve route. Approve all sends
// the list the confirm sheet showed (desk-v1-review-confirm.js) to
// /api/desk/review/approve-all. Each names the digest that came with the data the
// card was painted from; nothing is read again between painting and sending, and
// the server stamps only what still matches. A card approves only while it shows
// its whole text and its attachments. Both go through the passcode sheet: this
// file never sees the passcode and decides nothing about who may approve.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store;
  const marks = () => window.DeskV1AutopilotMarks;
  const data = () => store().state();
  const kit = () => window.DeskV1Kit;
  const MAX = 50;
  const PENDING_CLAIM = ['removed', 'accepted', 'edited'];

  const accountName = (item) => item.channel?.label || item.channel?.identity || item.channel?.platform || 'Unknown account';
  const campaignName = (campaign) => campaign?.plan?.title || (campaign ? 'Untitled campaign' : 'No campaign');
  const textOf = (item) => item.version.body || item.family.body || '';
  const byHand = (channel) => ['manual', 'assisted'].includes(channel?.capability);
  // Live, the server refuses to approve or send a post with no text.
  const noText = (item) => store().live() && !textOf(item).trim();
  const firstLine = (item) => textOf(item).split('\n').map((line) => line.trim()).find(Boolean) || item.family.title;
  // The card's text is clamped. Unmeasurable counts as cut.
  const cut = (node) => !node || !node.clientHeight || node.scrollHeight > node.clientHeight + 1;
  const openKey = (item) => `${item.version.id}\n${textOf(item)}`;
  const CUT = 'Show the whole post to approve it.';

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
      if (family.archivedAt || window.DeskV1PostActions.skipped(family) || window.DeskV1CampaignArchive.archived(campaign)) continue;
      for (const version of window.DeskV1ComposerChannels.versions(family)) {
        if (!marks().queued(version) || excludedAccounts.has(version.channelId)) continue;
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
    const priced = listed.filter((post) => post.price);
    if (!priced.length) return '';
    const cents = Math.round(priced.reduce((sum, post) => sum + post.price, 0) * 100 + 1e-6);
    return `${priced.length} ${priced.length === 1 ? 'post' : 'posts'} on X, about $${(cents / 100).toFixed(2)}`;
  }

  // The reasons the review screen disables Approve for (desk-v1-review.js
  // _primaryInfo). The server refuses most of them too; the video one it does not.
  function blocker(item) {
    const { family, version, channel, when } = item;
    if (!channel) return 'The account this post is for is not in the workspace';
    const posted = window.DeskV1AlreadyPosted.blocker(family, version, channel);
    if (posted) return posted;
    if (noText(item)) return 'This post has no text yet. Open Review to write it.';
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

  // The post as its card is painted, copied so a later change to the data cannot
  // move what is sent.
  function painted(item) {
    const post = {
      item, pieceId: item.family.id, versionId: item.version.id, digest: item.version.approvalDigest || '',
      account: accountName(item), when: consequence(item), campaign: campaignName(item.campaign),
      title: firstLine(item), text: textOf(item) || item.family.title,
      assets: (item.family.assets || []).map(({ id, title, kind }) => ({ id, title, kind })),
      mediaHTML: window.DeskV1ApprovalMedia.html(item.family, item.version), price: price(item),
    };
    post.key = JSON.stringify([post.digest, post.account, post.when, post.campaign, post.text, post.mediaHTML]);
    return post;
  }

  function card(item, colors, open) {
    const { family, version, campaign } = item;
    // A queued row that is already approved or scheduled has no Approve (the route
    // refuses it): the server's reason says what holds it.
    const approvable = marks().approvable(version);
    const why = approvable ? blocker(item) : '';
    const held = marks().exception(version);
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
        <span class="dc-rq-text${open?.has(openKey(item)) ? ' is-open' : ''}" data-rq-text>${noText(item) ? '<em data-rq-notext>No text yet</em> · ' : ''}${esc(textOf(item) || family.title)}</span></button>
      <div class="dc-rq-cut" data-rq-cut hidden><span>${CUT}</span>
        <button type="button" class="btn-secondary" data-rq-expand>Show the whole post</button></div>
      ${window.DeskV1ApprovalMedia.html(family, version)}
      ${price(item) ? `<p class="dc-rq-note" data-rq-price>X charges about ${dollars(price(item))} to post this</p>` : ''}
      ${held ? `<p class="dc-rq-blocked" data-rq-held>${esc(held)}</p>` : ''}
      ${back ? `<p class="dc-rq-blocked" data-rq-back>${esc(back)}</p>` : ''}
      ${why ? `<p class="dc-rq-blocked" data-rq-blocked>${esc(why)}</p>` : ''}
      <div class="dc-rq-actions">
        ${marks().reviewable(version)
    ? `<button type="button" class="btn-secondary" data-rq-review="${esc(version.id)}">Review</button>`
    : `<button type="button" class="btn-secondary" data-home-open-piece="${esc(family.id)}">Open</button>`}
        ${approvable ? `<button type="button" class="btn-add" data-rq-approve="${esc(version.id)}" ${why ? 'disabled' : ''}>Approve</button>` : ''}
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

  // A queue that could not be read is not an empty one: without the server's rows a post
  // held by a budget or a sign-in does not show here at all.
  const unreadHTML = () => `<div class="dc-attention-empty" data-rq-unread role="status">
      <p>Could not load what is waiting for you, so this list may be missing posts.</p>
      <button type="button" class="btn-secondary" data-rq-retry>Retry</button></div>`;

  function html(workspace, state, colors) {
    const list = items(workspace, state);
    const ready = list.filter((item) => marks().approvable(item.version) && !blocker(item)).length;
    return `<div class="dc-rq" data-rq>
      ${resultsHTML(state.reviewResults)}
      ${list.length ? `<div class="dc-rq-bar">
        <button type="button" class="btn-add" data-rq-all ${ready && !state.reviewBusy ? '' : 'disabled'}>Approve all (${Math.min(ready, MAX)})</button>
      </div>` : ''}
      ${list.map((item) => card(item, colors, state.reviewOpen)).join('') || (marks().failed() ? unreadHTML() : '<p class="dc-attention-empty">Nothing to review.</p>')}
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
    if (window.DeskV1PublishingTasks.pending(version)) return { ...row, task: true, message: 'Approved. Your turn to post it.' };
    if (version.recovery) return { ...row, message: `Approved, not posted yet. ${version.recovery.line}` };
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

  async function approveOne(post, node, state, repaint) {
    const item = post.item;
    if (state.reviewBusy || blocker(item)) return;
    const versionId = post.versionId;
    if (!store().live()) {
      demoApprove(item);
      state.reviewResults = [outcome(item)];
      repaint();
      return;
    }
    const unseen = cut(node.querySelector('[data-rq-text]')) ? CUT : window.DeskV1ApprovalMedia.unseen(node, post.assets);
    if (unseen) { kit().toast(unseen); return; }
    const name = accountName(item);
    const description = byHand(item.channel)
      ? `Re-enter your dashboard passcode to approve this post for ${name}. Nothing is posted: you get the text to post yourself.`
      : item.when
        ? `Re-enter your dashboard passcode to approve this post for ${name} at ${whenText(item.when)}. It posts from the scheduler without asking again.`
        : `Re-enter your dashboard passcode to approve and post this to ${name} now. A post cannot be unsent from here.`;
    state.reviewBusy = true;
    try {
      const url = `/api/desk/pieces/${encodeURIComponent(item.family.id)}/versions/${encodeURIComponent(versionId)}/approve`;
      const body = JSON.stringify({ digest: post.digest });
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

  // `seen` is the confirm sheet's list; a post whose attachment never drew stays out.
  async function send(seen, state) {
    const listed = seen.filter((row) => !row.unseen).map((row) => row.post);
    const unseen = seen.filter((row) => row.unseen)
      .map((row) => outcome(row.post.item, { result: 'refused', message: `Not approved. ${row.unseen}` }));
    if (!listed.length) { state.reviewResults = unseen; return; }
    if (!store().live()) {
      listed.forEach((post) => demoApprove(post.item));
      state.reviewResults = listed.map((post) => outcome(post.item));
      return;
    }
    const count = listed.length === 1 ? 'this post' : `these ${listed.length} posts`;
    const payload = listed.map((post) => ({ piece_id: post.pieceId, version_id: post.versionId, digest: post.digest }));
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
    state.reviewResults = [...listed.map((post) => {
      const answer = answers.get(post.versionId);
      if (answer?.result === 'approved') return outcome(post.item);
      if (answer?.code === 'changed_since_shown') return outcome(post.item, { result: 'changed', message: 'Not approved. It changed since you looked.' });
      return outcome(post.item, { result: 'refused', message: `Not approved. ${answer?.reason || 'No answer for this post.'}` });
    }), ...unseen];
  }

  function approveAll(posts, state, repaint) {
    if (state.reviewBusy) return;
    const ready = posts.filter((post) => !blocker(post.item));
    const listed = ready.slice(0, MAX);
    if (!listed.length) { kit().toast('None of these can be approved yet. Each card says why.'); return; }
    const atOnce = listed.filter(({ item }) => !item.when && !byHand(item.channel)).length;
    window.DeskV1ReviewConfirm.open({
      posts: listed,
      left: posts.filter((post) => blocker(post.item)).map((post) => ({ post, why: blocker(post.item) })),
      warning: atOnce ? `${atOnce} ${atOnce === 1 ? 'has' : 'have'} no time and will post as soon as you approve.` : '',
      total: totalLine(listed),
      more: ready.length > MAX ? `${ready.length - MAX} more are not in this approval. At most ${MAX} at a time.` : '',
      onConfirm: async (seen) => {
        state.reviewBusy = true;
        try { await send(seen, state); }
        catch (e) { kit().toast(`The approval did not finish: ${e.message || e}. Check each post before approving again.`); }
        finally { state.reviewBusy = false; repaint(); }
      },
    });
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
    const retry = queue.querySelector('[data-rq-retry]');
    // The answer repaints every calendar that follows it (desk-v1-calendar-settle.js).
    if (retry) retry.onclick = () => { retry.disabled = true; marks().refresh(); };
    queue.querySelectorAll('[data-rq-review]').forEach((btn) => btn.onclick = () => openReview(btn.dataset.rqReview));
    queue.querySelectorAll('[data-rq-task]').forEach((btn) => btn.onclick = () => openReview(btn.dataset.rqTask, btn.dataset.rqTask));
    const posts = items(data(), state).map(painted);
    window.DeskV1ReviewConfirm.repainted(posts);
    posts.forEach((post) => {
      const node = queue.querySelector(`[data-rq-card="${CSS.escape(post.versionId)}"]`);
      if (!node) return;
      const text = node.querySelector('[data-rq-text]');
      const approve = node.querySelector('[data-rq-approve]');
      const note = node.querySelector('[data-rq-cut]');
      if (!approve) { note.hidden = true; return; }
      const measure = () => {
        note.hidden = !cut(text);
        approve.disabled = !!blocker(post.item) || !note.hidden;
      };
      node.querySelector('[data-rq-expand]').onclick = () => {
        (state.reviewOpen ||= new Set()).add(openKey(post.item));
        text.classList.add('is-open');
        measure();
      };
      approve.onclick = () => approveOne(post, node, state, repaint);
      measure();
    });
    const all = queue.querySelector('[data-rq-all]');
    if (all) all.onclick = () => approveAll(posts.filter((post) => marks().approvable(post.item.version)), state, repaint);
    const close = queue.querySelector('[data-rq-results-close]');
    if (close) close.onclick = () => { state.reviewResults = null; repaint(); };
  }

  window.DeskV1ReviewQueue = { items, html, bind, blocker };
})();
