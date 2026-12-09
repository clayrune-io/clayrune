// Desk v1 (MC-977) — campaign writes shared by the campaign surfaces: saving a
// new record, PATCHing and approving an existing one, and the Project select
// that Brief and Launch mount (R2-2g). A new campaign is made by the sheet in
// desk-v1-campaign-sheet.js. The filename stays so the registry and the
// `window.deskV1*` names the rest of the Desk calls don't move.
//
// R1-W S1: writes go through DeskV1Store.write, so live mode calls the server
// and rolls back on a refusal; demo mode, flag off, stays client-side.
(function () {
  function esc(s) { return window.esc ? window.esc(s) : String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
  function _fx() { return window.DeskV1Store.state(); }
  function _projects() { return _fx().projects || []; }
  function _project(id) { return _projects().find((p) => p.id === id); }
  function _campaigns() { return _fx().campaigns || []; }
  function _campaign(id) { return _campaigns().find((c) => c.id === id) || null; }
  function _channels() { return _fx().channels || []; }
  function _channel(id) { return _channels().find((c) => c.id === id); }

  // Campaign ids whose POST is still in flight. A PATCH or DELETE for the same
  // id must wait for it (`deskV1AfterCampaignSaved`), or the server would see
  // the edit before the campaign exists and the create after the discard.
  const _saving = new Map();
  function deskV1AfterCampaignSaved(id) { return _saving.get(id) || Promise.resolve(); }

  // R1-W S2: whole top-level keys of `camp` PATCHed to the server (it replaces each
  // key it is sent). `camp.how` and `camp.plan.how` are one object in the client
  // model (desk-v1-how.js) but two after a round trip, so they are re-joined and
  // go up together; the approval/term bookkeeping is never sent: Start / Approve /
  // Renew own it. Resolves the v1 campaign the server now holds.
  function deskV1PatchCampaign(camp, keys) {
    if (camp.how && camp.plan) camp.plan.how = camp.how;
    const body = {};
    (keys || []).forEach((k) => { if (camp[k] !== undefined) body[k] = camp[k]; });
    return deskV1AfterCampaignSaved(camp.id).then(() => window.DeskV1Store.api(
      'PATCH', '/api/desk/campaigns/' + encodeURIComponent(camp.id) + '?shape=v1', body)).then((server) => {
      // A save can switch Autopilot off (a raised limit), and a changed plan end
      // moves the running term: take the server's word on what it decided.
      if (server?.autopilot !== undefined) camp.autopilot = server.autopilot;
      ['approval', 'term', 'terms'].forEach((k) => { if (server?.[k]) camp[k] = server[k]; });
      return server;
    });
  }

  // The state the SERVER decides, copied onto the client's own campaign object
  // (which the surfaces hold by identity) after a Start / Approve / Renew.
  function deskV1AdoptServerCampaign(camp, server) {
    if (!server) return;
    ['state', 'term', 'terms', 'startedAt', 'approval', 'approvals', 'policyRecord'].forEach((k) => {
      if (server[k] === undefined || server[k] === null) delete camp[k]; else camp[k] = server[k];
    });
  }

  // The POST behind a human approval action (start / approve / renew). The
  // client's bounds are saved first so the server snapshots what the user was
  // looking at, then the action runs; the answer is adopted onto `camp`.
  //
  // MC-995: the POST goes through the shared passcode modal (human-proof-modal.js),
  // because the server refuses these three without the retyped dashboard
  // passcode. A wrong one re-prompts inside the modal with the server's error and
  // sends nothing else; Cancel (or any server refusal) throws, so the caller's
  // rollback + toast run exactly as for any other refused write.
  const _ACTION_PROOF = {
    start: { title: 'Start campaign', description: 'Re-enter your dashboard passcode to start this campaign and approve its bounds.' },
    approve: { title: 'Approve campaign bounds', description: 'Re-enter your dashboard passcode to approve the changed bounds of this campaign.' },
    renew: { title: 'Renew campaign', description: 'Re-enter your dashboard passcode to renew this campaign for another term.' },
  };

  async function deskV1CampaignAction(camp, action, saveKeys, body) {
    if (saveKeys && saveKeys.length) await deskV1PatchCampaign(camp, saveKeys);
    if (typeof window.humanProofFetch !== 'function') throw new Error('the passcode prompt is not available');
    const res = await window.humanProofFetch(
      '/api/desk/campaigns/' + encodeURIComponent(camp.id) + '/' + action,
      { method: 'POST', body: JSON.stringify(body || {}) },
      _ACTION_PROOF[action]);
    if (res === null) throw new Error('the dashboard passcode was not entered, so nothing was changed');
    if (!res.ok) throw new Error((res.body && (res.body.error || res.body.message)) || `HTTP ${res.status}`);
    deskV1AdoptServerCampaign(camp, res.body);
    return res.body;
  }

  // Pushes `camp` into the store and, live, creates it server-side. Resolves
  // like DeskV1Store.write. `repaint` runs after a rollback (a refusal or Undo).
  function deskV1SaveNewDraft(camp, opts) {
    opts = opts || {};
    const S = window.DeskV1Store;
    return S.write({
      label: opts.label || 'New campaign started',
      apply: () => { _fx().campaigns.push(camp); },
      unapply: () => { const arr = _fx().campaigns; const i = arr.findIndex((c) => c.id === camp.id); if (i >= 0) arr.splice(i, 1); },
      repaint: opts.repaint,
      request: () => {
        const p = S.api('POST', '/api/desk/campaigns?shape=v1', camp);
        const tracked = p.then(() => {}, () => {}).then(() => { if (_saving.get(camp.id) === tracked) _saving.delete(camp.id); });
        _saving.set(camp.id, tracked);
        return p;
      },
      // Deleting a campaign takes its posts with it, so Undo of "created" may
      // only remove one that still has none.
      undoRequest: () => (_fx().families || []).some((f) => f.campaignId === camp.id)
        ? Promise.reject(new Error('posts carry this label now'))
        : S.api('DELETE', '/api/desk/campaigns/' + encodeURIComponent(camp.id)),
    });
  }

  // ── Project field (R2-2f, Ron 2026-09-30: "the project picker on the left
  // and the new campaign on the right are doing almost the same thing") —
  // "＋ New campaign" no longer asks which project up front.
  // R2-2g (Ron 2026-09-30, "the pick a project enforcer should come only at
  // the end before the campaign is launched"): a project-less draft runs the
  // whole map without one; Start stays gated on it at ⑥ Launch.
  // R2-18 (Ron 2026-09-30, later): the select is ALSO the first thing on the
  // ① Brief stop (desk-v1-how.js), still optional there; both panels call
  // `deskV1MountProjectField`. Every change goes through the commandBus so
  // Undo reverts it; a project change also re-defaults the title/brief that
  // were auto-filled from the OLD project's name (only if the user hasn't
  // edited them).
  function _projectFieldHTML(camp) {
    const cur = camp.projectId || '';
    const opts = _projects().map((p) => `<option value="${esc(p.id)}" ${p.id === cur ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
    const picked = !!_project(cur);
    return `<div class="desk-v1-rules-group" data-setup-project-group>
        <div class="desk-v1-rules-group-title">Project</div>
        <select class="desk-v1-goal-select" data-setup-project aria-label="Project">
          ${picked ? '' : '<option value="" selected disabled>Pick a project</option>'}${opts}
        </select>
        ${picked ? '' : `<div class="desk-v1-rules-hint" data-setup-project-hint>${(camp.state === 'draft' || camp.state === 'proposed')
          ? 'Its accounts and limits come from the project, and its agents are the ones hired there. A campaign can’t launch without one.'
          : 'This campaign started without a project. Pick one for its accounts, limits and agents; once set, it stays.'}</div>`}
      </div>`;
  }

  function _defaultTitle(project) { return project ? `${project.name} campaign` : ''; }
  function _defaultBrief(project) { return project ? `Promote ${project.name}.` : ''; }

  function _bindProjectField(el, camp) {
    const sel = el.querySelector('[data-setup-project]');
    if (!sel) return;
    sel.onchange = () => {
      const nextId = sel.value || null;
      const prevId = camp.projectId || null;
      if (nextId === prevId) return;
      const prevProject = _project(prevId);
      const plan = camp.plan || {};
      const prevTitle = plan.title; const prevBrief = plan.brief;
      // R2-18: the campaign's agent is chosen from the project's hired agents,
      // so a different project drops it (back to that project's own default).
      const prevAgent = camp.how ? camp.how.agent : null;
      const nextProject = _project(nextId);
      const nextTitle = (!plan.title || (prevProject && plan.title === _defaultTitle(prevProject))) ? _defaultTitle(nextProject) : plan.title;
      const nextBrief = (!plan.brief || (prevProject && plan.brief === _defaultBrief(prevProject))) ? _defaultBrief(nextProject) : plan.brief;
      const rerender = () => { if (typeof window.deskV1Render === 'function') window.deskV1Render(); };
      window.DeskV1Store.write({
        label: `Set campaign project to ${nextProject ? nextProject.name : 'none'}`,
        apply: () => {
          camp.projectId = nextId;
          if (camp.how) camp.how.agent = null;
          plan.title = nextTitle; plan.brief = nextBrief;
          rerender();
        },
        unapply: () => {
          camp.projectId = prevId;
          if (camp.how) camp.how.agent = prevAgent;
          plan.title = prevTitle; plan.brief = prevBrief;
        },
        repaint: rerender,
        // PATCH replaces whole top-level keys, so `plan` and `how` go in full.
        request: async () => {
          await deskV1AfterCampaignSaved(camp.id);
          const body = { projectId: nextId, plan };
          if (camp.how) body.how = camp.how;
          return window.DeskV1Store.api('PATCH', '/api/desk/campaigns/' + encodeURIComponent(camp.id) + '?shape=v1', body);
        },
        undoRequest: () => {
          const body = { projectId: prevId, plan };
          if (camp.how) body.how = camp.how;
          return window.DeskV1Store.api('PATCH', '/api/desk/campaigns/' + encodeURIComponent(camp.id) + '?shape=v1', body);
        },
      });
    };
  }

  // Mounts the Project group at the top of `host` (the Launch panel) and binds it.
  function deskV1MountProjectField(host, camp) {
    if (!host) return;
    host.insertAdjacentHTML('afterbegin', _projectFieldHTML(camp));
    _bindProjectField(host, camp);
  }

  window.deskV1MountProjectField = deskV1MountProjectField;
  window.deskV1SaveNewDraft = deskV1SaveNewDraft;
  window.deskV1AfterCampaignSaved = deskV1AfterCampaignSaved;
  window.deskV1PatchCampaign = deskV1PatchCampaign;
  window.deskV1CampaignAction = deskV1CampaignAction;
})();
