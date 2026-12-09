// What the server says will happen to each version (GET /api/desk/review,
// docs/DESK_AUTOPILOT_CONTRACT.md), and the marks the calendar, the rail and To
// review draw from it. This file decides nothing: a version with no current row
// is drawn as it was before Autopilot existed.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store;
  const TTL = 60000;
  const APPROVABLE = ['needs_review', 'held', 'failed'];
  // What the review screen lists. Any other queued state opens in the composer.
  const REVIEWABLE = [...APPROVABLE, 'unknown_outcome'];

  let rows = new Map();
  let campaigns = {};
  let raw = '';
  let stamp = '';
  let at = 0;
  let pending = null;
  // The read that is out now, and what the page looked like when it was asked.
  let flying = null;
  // Why the newest read failed, '' when it was answered.
  let failure = '';
  let seq = 0;
  // A campaign's last local write, in the same count as the reads: a read asked
  // before a write says nothing about what that write did.
  const written = new Map();
  // Campaigns whose on/off is unknown: a write's reply was lost and the read that
  // should settle it failed too. A reloaded campaign is a new object, so it clears.
  const doubted = new WeakSet();
  const watchers = new Set();

  const find = (id) => store().state().campaigns.find((campaign) => campaign.id === id) || null;
  const on = (campaign) => !!campaign?.autopilot?.enabled;
  // On now, or switched off after being on: its posts carry reasons.
  const granted = (campaign) => on(campaign) || !!campaign?.autopilot?.off;

  function whenText(value) {
    const cfg = (typeof _globalConfig !== 'undefined' && _globalConfig) || {};
    return new Intl.DateTimeFormat(undefined, {
      timeZone: cfg.user_timezone || undefined,
      weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    }).format(new Date(value));
  }

  // Anything that can change what the server would answer: the grant and its
  // limits, each version's time, text, files and account, and each sign-in.
  function signature() {
    const { campaigns: list, families, channels } = store().state();
    return JSON.stringify([
      list.map((c) => [c.id, c.state, c.autopilot, c.plan?.accounts, c.plan?.cadence, c.plan?.end, c.how?.budget, c.term]),
      families.map((f) => [f.id, f.campaignId, f.archivedAt, f.body, (f.assets || []).map((a) => a.id),
        (f.versions || []).map((v) => [v.id, v.state, v.publishAt, v.body, v.channelId, !!v.approved,
          v.signInKey, v.mediaKey, v.approvalDigest])]),
      (channels || []).map((c) => [c.id, c.connected, c.capability, c.identity, c.publish, c.post_permission]),
    ]);
  }

  // The grant as the workspace serializes it: the review's weekly counts are not
  // part of it.
  const grantOf = (view) => {
    const { weekly_count: _count, per_week: _per, ...rest } = view || {};
    return rest;
  };

  // The read is newer than anything this page did to the campaign, so its word on
  // on/off is the freshest there is. Returns true when it moved a campaign.
  function adoptGrants(views, ask, asked) {
    let moved = false;
    for (const [id, view] of Object.entries(views || {})) {
      const camp = find(id);
      if (!camp || camp !== asked.get(id) || (written.get(id) || 0) >= ask || doubted.has(camp)) continue;
      const next = grantOf(view);
      if (JSON.stringify(camp.autopilot ?? null) !== JSON.stringify(next)) { camp.autopilot = next; moved = true; }
    }
    return moved;
  }

  // Sending one draft to review holds the post's other unapproved drafts on the
  // server; this page may still show them as drafts. A read nothing local has
  // outrun is newer than the page, so its word on those versions is taken.
  function adoptHolds() {
    let moved = false;
    for (const family of store().state().families) {
      for (const version of family.versions || []) {
        const server = rows.get(version.id);
        if (server && server.state === 'needs_review' && ['drafting', 'planned'].includes(version.state)) {
          version.state = 'needs_review';
          version.approved = null;
          moved = true;
        }
      }
    }
    return moved;
  }

  function tell(changed) {
    if (changed) [...watchers].forEach((watcher) => watcher());
  }

  // Resolves true when the answer, or whether there is one, differs from last time.
  function refresh() {
    if (!store().live()) return Promise.resolve(false);
    const sig = signature();
    const ask = ++seq;
    const asked = new Map(store().state().campaigns.map((c) => [c.id, c]));
    stamp = sig;
    at = Date.now();
    const answer = store().api('GET', '/api/desk/review').then((body) => {
      // A newer read is out: a caller waiting on this one gets that answer.
      if (pending !== answer) return pending;
      flying = null;
      const was = failure;
      failure = '';
      const next = JSON.stringify([body.campaigns, body.versions]);
      const differs = next !== raw;
      raw = next;
      campaigns = body.campaigns || {};
      rows = new Map((body.versions || []).map((row) => [row.version_id, row]));
      const before = signature();
      const held = before === sig && adoptHolds();
      const moved = adoptGrants(campaigns, ask, asked) || held;
      // Moving a grant changes the signature this read was asked under; it is not
      // a reason to ask again.
      if (before === sig) stamp = signature();
      const changed = differs || moved || !!was;
      tell(changed);
      return changed;
    }).catch((e) => {
      if (pending !== answer) return pending;
      flying = null;
      // Rows from before are not the server's word now: draw nothing from them.
      failure = e.message || String(e) || 'unreadable';
      raw = '';
      campaigns = {};
      rows = new Map();
      console.warn('[desk] Autopilot status could not be read:', failure);
      tell(true);
      return true;
    });
    pending = answer;
    flying = { sig, answer };
    return answer;
  }

  // The read for something that just opened: the one already out for this page, or
  // a new one.
  function open() {
    return flying && flying.sig === signature() ? flying.answer : refresh();
  }

  // Called from a paint; reads only when the page changed or the answer is old.
  // The answer, when it differs, reaches every screen that is watching (a calendar
  // follows it through desk-v1-calendar-settle.js), including one painted while the
  // read was already out.
  function load() {
    if (!store().live()) return;
    if (signature() === stamp && (flying || Date.now() - at < TTL)) return;
    refresh();
  }

  // A screen that wants to know whenever an answer arrives. Returns its stop.
  function watch(fn) {
    watchers.add(fn);
    return () => watchers.delete(fn);
  }

  // The campaign was written or read from the server just now: no earlier read
  // says anything about it, and what was in doubt is settled.
  function wrote(id) {
    written.set(id, ++seq);
    const camp = find(id);
    if (camp) doubted.delete(camp);
    flying = null;
  }
  function doubt(id) {
    const camp = find(id);
    if (camp) doubted.add(camp);
  }
  const unconfirmed = (id) => doubted.has(find(id));

  const sameInstant = (a, b) => (a || null) === (b || null) || (!!a && !!b && new Date(a).getTime() === new Date(b).getTime());

  // A row read before the version moved on says nothing about it now.
  function current(version) {
    const row = version && rows.get(version.id);
    return row && row.state === version.state && sameInstant(row.scheduled_at, version.publishAt) ? row : null;
  }

  const covered = (version) => {
    const row = current(version);
    return !!row && row.status === 'will_send' && row.via === 'autopilot';
  };
  const queued = (version) => !covered(version) && (!!current(version)?.in_queue || version.state === 'needs_review');
  const approvable = (version) => APPROVABLE.includes(version.state);
  const reviewable = (version) => REVIEWABLE.includes(version.state);

  // The server's reason a version waits, when it is more than "approve me". A
  // campaign that never had Autopilot says nothing for plain "needs approval", but
  // still says why a post it was told to send is held (a budget, an ended term).
  function exception(version) {
    const row = current(version);
    if (!row || row.status !== 'waiting_for_you' || !row.reason) return '';
    const plain = row.code === 'waiting_for_approval' && (approvable(version) || !granted(find(row.campaign_id)));
    return plain ? '' : row.reason;
  }

  const accountOf = (version) => {
    const channel = (store().state().channels || []).find((c) => c.id === version.channelId);
    return channel ? channel.label || channel.identity || channel.platform : version.channelId;
  };

  // What the server says about one version, as a calendar chip would say it.
  function markFor(version) {
    const held = exception(version);
    if (held) return { kind: 'waits', text: held };
    return covered(version) ? { kind: 'sends', text: `Autopilot sends this ${whenText(current(version).send_at)}` } : null;
  }

  // The lines for a calendar chip, which may stand for several accounts: each
  // account says its own outcome. A post held by a budget says so whether or not
  // the campaign ever had Autopilot; the "sends" line needs a row that says so.
  function cardHTML(versions) {
    const entries = versions.map((version) => ({ version, mark: markFor(version) }));
    // Beside a mark, an account the person approved by hand says that it sends, and when.
    const mixed = versions.length > 1 && entries.some((entry) => entry.mark);
    const marked = entries.map((entry) => {
      const row = mixed && !entry.mark ? current(entry.version) : null;
      return row && row.status === 'will_send' && row.via !== 'autopilot'
        ? { version: entry.version, mark: { kind: 'approved', text: `Approved by you, sends ${whenText(row.send_at)}` } } : entry;
    }).filter((entry) => entry.mark);
    return marked.map(({ version, mark }) => {
      const text = versions.length > 1 ? `${accountOf(version)}: ${mark.text}` : mark.text;
      return `<span class="dc-ap-mark" data-ap-mark="${mark.kind}" title="${esc(text)}">${esc(text)}</span>`;
    }).join('');
  }

  // Said for a campaign that has Autopilot on: ended and paused both win over it.
  function railHTML(campaign) {
    if (!on(campaign)) return '';
    const ended = ['completed', 'archived'].includes(campaign.state);
    const paused = campaign.state === 'paused';
    const words = ended ? 'Ended. Autopilot sends nothing.'
      : paused ? 'Paused. Autopilot sends nothing until you resume.'
        : 'Autopilot is on. Posts inside its limits go out without asking.';
    return `<span class="dc-ap-rail" data-ap-rail title="${esc(words)}" aria-label="${esc(words)}" role="img">${ended ? '■' : paused ? '⏸' : '⟳'}</span>`;
  }

  // A raised limit switched Autopilot off: say so above the calendar.
  function bannerHTML(list) {
    // What Autopilot would send is not known while the read is failing: say so
    // above the calendar and the queue, where its marks would have been.
    const unread = failure && list.length ? `
      <div class="dc-ap-banner" data-ap-read-failed role="status">
        <span><strong>Could not load what Autopilot will send.</strong> Posts below are shown without its marks.</span>
        <button type="button" class="btn-secondary" data-ap-retry>Retry</button>
      </div>` : '';
    return unread + list.filter((c) => c.autopilot?.off?.code === 'limits_changed' && c.state !== 'archived').map((c) => `
      <div class="dc-ap-banner" data-ap-banner="${esc(c.id)}" role="status">
        <span><strong>Autopilot is off for ${esc(c.plan?.title || 'this campaign')}.</strong> ${esc(c.autopilot.off.reason)}</span>
        <button type="button" class="btn-secondary" data-ap-open="${esc(c.id)}">Open Autopilot</button>
      </div>`).join('');
  }

  function bindBanner(root) {
    root.querySelectorAll('[data-ap-open]').forEach((button) => {
      button.onclick = () => window.deskV1Nav('campaign', { campaignId: button.dataset.apOpen, panel: 'launch' });
    });
    root.querySelectorAll('[data-ap-retry]').forEach((button) => {
      // The answer repaints every calendar that follows it (desk-v1-calendar-settle.js).
      button.onclick = () => { refresh(); };
    });
  }

  const forCampaign = (id) => [...rows.values()].filter((row) => row.campaign_id === id);
  const view = (id) => campaigns[id] || null;
  const coveredIds = (id) => forCampaign(id).filter((r) => r.status === 'will_send' && r.via === 'autopilot').map((r) => r.version_id);
  const row = (versionId) => rows.get(versionId) || null;

  const failed = () => failure;
  const loaded = () => raw !== '';

  window.DeskV1AutopilotMarks = {
    load, refresh, open, watch, wrote, doubt, unconfirmed, failed, loaded, covered, queued, approvable,
    reviewable, exception, current, cardHTML, railHTML, bannerHTML, bindBanner, forCampaign, view, row,
    coveredIds, whenText, on, granted, find,
  };
})();
