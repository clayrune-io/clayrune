// The campaign drawer's "Keep 7 days of posts ready" card (MC-1301 unit 4): the
// switch, the weekly limit on drafting runs, and the server's one line about them
// (mc/desk_keep_ready.py status). The page works nothing out itself. Turning it on
// or allowing more runs asks for the dashboard passcode; off or fewer does not.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store;
  const RUNS_MAX = 7;
  const POLL_MS = 15000;
  const url = (id) => `/api/desk/campaigns/${encodeURIComponent(id)}/keep-ready`;

  function mount(host, campaignId) {
    if (!host) return;
    // Demo data has no server to draft for it.
    if (!store().live()) { host.remove(); return; }
    let conf = null;
    let error = '';
    let busy = false;
    let timer = null;
    let seq = 0;

    function paint() {
      const off = busy || !conf ? 'disabled' : '';
      const runs = conf?.runs_per_week;
      host.innerHTML = `<h3>Posts ready</h3>
        <label class="dc-kr-switch"><input type="checkbox" data-kr-on ${conf?.enabled ? 'checked' : ''} ${off}>
          <span>Keep 7 days of posts ready</span></label>
        <label class="dc-kr-runs"><span>Drafting runs a week, at most</span>
          <select data-kr-runs ${off}>${Array.from({ length: RUNS_MAX }, (_, i) => i + 1)
    .map((n) => `<option value="${n}" ${n === runs ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
        <p data-kr-line role="status">${esc(conf ? conf.line : error ? '' : 'Reading…')}</p>
        ${error ? `<p class="dc-kr-error" data-kr-error role="alert">${esc(error)}
          <button type="button" class="btn-secondary" data-kr-retry>Retry</button></p>` : ''}
        <p class="dc-kr-note">Drafts land in To review. Nothing goes out unless you approve it, or Autopilot covers it.</p>`;
      const box = host.querySelector('[data-kr-on]');
      const pick = host.querySelector('[data-kr-runs]');
      box.onchange = () => save(box.checked, conf.runs_per_week);
      pick.onchange = () => save(conf.enabled, Number(pick.value));
      const retry = host.querySelector('[data-kr-retry]');
      if (retry) retry.onclick = () => { error = ''; read(); };
    }

    // While a run is due or going the line is about to change; read it again.
    function watch() {
      clearTimeout(timer);
      if (!conf?.enabled || (conf.code && conf.code !== 'drafting')) return;
      timer = setTimeout(() => { if (host.isConnected) read(); }, POLL_MS);
    }

    async function read() {
      const mine = ++seq;
      try {
        const got = await store().api('GET', url(campaignId));
        if (mine !== seq) return;
        conf = got;
      } catch (e) {
        if (mine !== seq) return;
        conf = null;
        error = `Could not read the drafting state: ${e.message || e}`;
      }
      paint();
      watch();
    }

    async function save(enabled, limit) {
      const raising = (enabled && !conf.enabled) || limit > conf.runs_per_week;
      const body = { enabled, runs_per_week: limit };
      let problem = '';
      seq += 1;
      busy = true;
      error = '';
      paint();
      try {
        if (raising) {
          const res = await window.humanProofFetch(url(campaignId), { method: 'POST', body: JSON.stringify(body) },
            { title: 'Draft posts ahead', description: 'Re-enter your dashboard passcode to let Clayrune draft posts for this campaign by itself.' });
          if (res && !res.ok) problem = res.body?.error || res.body?.message || `HTTP ${res.status}`;
        } else {
          await store().api('POST', url(campaignId), body);
        }
      } catch (e) {
        problem = e.message || String(e);
      }
      busy = false;
      // Always read back: a cancelled, refused or lost reply says nothing about what is saved.
      await read();
      if (problem && conf) { error = `Not saved: ${problem}`; paint(); }
    }

    paint();
    read();
  }

  window.DeskV1KeepReady = { mount };
})();
