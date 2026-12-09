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

  // Anything that can change what the server would answer.
  function signature() {
    const { campaigns: list, families } = store().state();
    return JSON.stringify([
      list.map((c) => [c.id, c.state, c.autopilot, c.plan?.accounts, c.plan?.cadence, c.plan?.end, c.how?.budget]),
      families.map((f) => [f.id, f.campaignId, f.archivedAt, (f.versions || []).map((v) => [v.id, v.state, v.scheduledAt, v.body])]),
    ]);
  }

  // Resolves true when the answer differs from the last one.
  function refresh() {
    if (!store().live()) return Promise.resolve(false);
    stamp = signature();
    at = Date.now();
    const asked = store().api('GET', '/api/desk/review').then((body) => {
      // A newer read is out: a caller waiting on this one gets that answer.
      if (pending !== asked) return pending;
      const next = JSON.stringify([body.campaigns, body.versions]);
      if (next === raw) return false;
      raw = next;
      campaigns = body.campaigns || {};
      rows = new Map((body.versions || []).map((row) => [row.version_id, row]));
      return true;
    }).catch((e) => {
      console.warn('[desk] Autopilot status could not be read:', e.message || e);
      return false;
    });
    pending = asked;
    return asked;
  }

  // Called from a paint; repaints only if the answer changed.
  function load(repaint) {
    if (!store().live()) return;
    if (signature() === stamp && Date.now() - at < TTL) return;
    refresh().then((changed) => { if (changed) repaint(); });
  }

  // A row read before the version moved on says nothing about it now.
  function current(version) {
    const row = version && rows.get(version.id);
    return row && row.state === version.state ? row : null;
  }

  const covered = (version) => {
    const row = current(version);
    return !!row && row.status === 'will_send' && row.via === 'autopilot';
  };
  const queued = (version) => !covered(version) && (!!current(version)?.in_queue || version.state === 'needs_review');
  const approvable = (version) => APPROVABLE.includes(version.state);
  const reviewable = (version) => REVIEWABLE.includes(version.state);

  // The server's reason a version waits, when it is more than "approve me".
  function exception(version) {
    const row = current(version);
    if (!row || row.status !== 'waiting_for_you' || !row.reason) return '';
    return row.code === 'waiting_for_approval' && approvable(version) ? '' : row.reason;
  }

  // One line for a calendar chip, which may stand for several accounts.
  function cardHTML(versions, campaign) {
    if (!granted(campaign)) return '';
    const held = versions.map(exception).find(Boolean);
    if (held) return `<span class="dc-ap-mark" data-ap-mark="waits" title="${esc(held)}">${esc(held)}</span>`;
    const sends = versions.filter(covered).map((v) => current(v).send_at).sort()[0];
    return sends ? `<span class="dc-ap-mark" data-ap-mark="sends">Autopilot sends this ${esc(whenText(sends))}</span>` : '';
  }

  function railHTML(campaign) {
    if (!on(campaign)) return '';
    const words = campaign.state === 'paused'
      ? 'Paused. Autopilot sends nothing until you resume.'
      : 'Autopilot is on. Posts inside its limits go out without asking.';
    return `<span class="dc-ap-rail" data-ap-rail title="${esc(words)}" aria-label="${esc(words)}" role="img">${campaign.state === 'paused' ? '⏸' : '⟳'}</span>`;
  }

  // A raised limit switched Autopilot off: say so above the calendar.
  function bannerHTML(list) {
    return list.filter((c) => c.autopilot?.off?.code === 'limits_changed' && c.state !== 'archived').map((c) => `
      <div class="dc-ap-banner" data-ap-banner="${esc(c.id)}" role="status">
        <span><strong>Autopilot is off for ${esc(c.plan?.title || 'this campaign')}.</strong> ${esc(c.autopilot.off.reason)}</span>
        <button type="button" class="btn-secondary" data-ap-open="${esc(c.id)}">Open Autopilot</button>
      </div>`).join('');
  }

  function bindBanner(root) {
    root.querySelectorAll('[data-ap-open]').forEach((button) => {
      button.onclick = () => window.deskV1Nav('campaign', { campaignId: button.dataset.apOpen, panel: 'launch' });
    });
  }

  const forCampaign = (id) => [...rows.values()].filter((row) => row.campaign_id === id);
  const view = (id) => campaigns[id] || null;
  const coveredIds = (id) => forCampaign(id).filter((r) => r.status === 'will_send' && r.via === 'autopilot').map((r) => r.version_id);
  const row = (versionId) => rows.get(versionId) || null;

  window.DeskV1AutopilotMarks = {
    load, refresh, covered, queued, approvable, reviewable, exception, current, cardHTML, railHTML,
    bannerHTML, bindBanner, forCampaign, view, row, coveredIds, whenText, on, granted, find,
  };
})();
