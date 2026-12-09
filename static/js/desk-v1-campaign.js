// Desk campaign lifecycle, launch bounds and campaign conversation.
(function () {
  function esc(s) { return window.esc ? window.esc(s) : String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

  // R2-6: the literal request text desk-v1-how.js's Suggest button sends
  // through the rightcol Posy box — the `onSend` handler below (in
  // `deskV1FillCampaignRightColumn`) matches on this exact string to run
  // `_runSuggestTask` instead of the generic instruction handler.

  // ── data resolution (same _fx() convention as desk-v1-review.js/-home.js) ─
  function _fx() { return window.DeskV1Store.state(); }
  function _campaigns() { return _fx().campaigns || []; }
  function _channels() { return _fx().channels || []; }
  function _channel(id) { return _channels().find((c) => c.id === id); }
  function _campaign(id) { return _campaigns().find((c) => c.id === id) || null; }
  function _project(id) { return (_fx().projects || []).find((p) => p.id === id) || null; }
  function _families() { return _fx().families || []; }
  function _familiesFor(campaignId) { return _families().filter((f) => f.campaignId === campaignId); }
  function _conversations() { return _fx().conversations || []; }

  const _SCHEDULED_STATES = new Set(['scheduled', 'approved', 'sending', 'submitted']);
  const _PUBLISHED_STATES = new Set(['verified_published', 'you_reported']);

  // §6.1's "before the first publish" empty state, shared by the goal bar,
  // Results and Conversations panels: true once any version of any family in
  // this campaign has actually gone out.
  function _hasPublished(campaignId) {
    return _familiesFor(campaignId).some((f) => _familyHasState(f, _PUBLISHED_STATES));
  }
  window.deskV1CampaignHasPublished = _hasPublished;

  // Earliest still-scheduled version's slot, campaign-scoped (§6.1 "Next:
  // Tue 09:00 on 𝕏 · @ron."). Shared with the Results empty state and the
  // project page's "next post across campaigns" (IA6).
  function _nextScheduledVersion(campaignId) {
    const versions = [];
    _familiesFor(campaignId).forEach((f) => (f.versions || []).forEach((v) => {
      if (_SCHEDULED_STATES.has(v.state) && v.publishAt) versions.push(v);
    }));
    versions.sort((a, b) => (a.publishAt < b.publishAt ? -1 : 1));
    return versions[0] || null;
  }
  window.deskV1CampaignNextScheduled = _nextScheduledVersion;

  function _familyHasState(fam, states) { return (fam.versions || []).some((v) => states.has ? states.has(v.state) : v.state === states); }

  // ── module state — one campaign-page mount at a time (same single-slot
  // precedent as desk-v1-review.js's `_st`). Rebuilt fresh whenever the
  // campaignId changes (a different campaign, or first mount); preserved
  // across a tab-body-only re-render (filter/view toggles) so the user's
  // List/Calendar choice and filters survive their own interactions. ────────
  let _st = null;
  function _ensureState(campaignId) {
    if (_st && _st.campaignId === campaignId) return _st;
    _st = {
      campaignId,
      selection: { scope: 'campaign', id: null, label: null },
    };
    return _st;
  }

  // ────────────────────────────────────────────────────────────────────────
  // Summary bar (§3.1). The shell's own crumb already renders "‹ <parent> ·
  // <campaign name>" (desk-v1-shell.js _renderCrumb/_campaignLabel) — this
  // slot renders the rest of the bar the frame draws beside/below that: the
  // state pill + Pause, then the Goal / Channels groups. Not
  // duplicating the name avoids two "Windows beta testers" on screen.
  // ────────────────────────────────────────────────────────────────────────
  function deskV1FillCampaignSummary(el, params) {
    const camp = _campaign(params.campaignId);
    if (!camp) { el.innerHTML = '<div class="desk-v1-stub-inline">Campaign not found.</div>'; return; }
    // Start is gone: a draft that posts is an active campaign to the person.
    const inUse = _inUse(camp);
    const prePost = _isPrePublish(camp);
    const stateHTML = DeskV1Kit.stateLabelHTML(prePost && inUse ? 'active' : camp.state, { className: 'desk-v1-camp-state-pill' });
    el.innerHTML = `
      <div class="desk-v1-camp-summary-top">
        <div class="desk-v1-camp-statuscontrol" data-status-control data-state="${esc(camp.state)}">
          ${stateHTML}
          ${camp.state === 'paused'
            ? `<button type="button" class="desk-v1-camp-pause-btn desk-v1-camp-status-action" data-resume-btn>▶ Resume</button>`
            : camp.state === 'active' || (prePost && inUse)
              ? `<button type="button" class="desk-v1-camp-pause-btn desk-v1-camp-status-action" data-pause-btn>⏸ Pause</button>`
              : ''}
        </div>
        <div class="desk-v1-camp-summary-top-actions">
          ${camp.state !== 'archived' ? `<div class="desk-v1-camp-card-more">
            <button type="button" class="desk-v1-camp-card-morebtn" data-camp-more-btn aria-haspopup="menu" aria-label="More actions">⋯</button>
          </div>` : ''}
        </div>
        ${camp.state === 'draft' && !inUse ? '<button type="button" class="desk-v1-map-discard" data-discard-draft>Discard draft</button>' : ''}
        ${camp.state === 'archived' ? '<button type="button" class="desk-v1-camp-status-action" data-camp-restore>Restore campaign</button>' : ''}
      </div>`;

    const discard = el.querySelector('[data-discard-draft]');
    if (discard) discard.onclick = () => deskV1DeleteDraftCampaign(camp.id, (result) => {
      if (result === 'deleted' && el.isConnected) window.deskV1Back();
    });
    const restore = el.querySelector('[data-camp-restore]');
    if (restore) restore.onclick = () => _restoreCampaign(camp, () => deskV1FillCampaignSummary(el, params));
    const moreBtn = el.querySelector('[data-camp-more-btn]');
    if (moreBtn) moreBtn.onclick = (e) => {
      e.stopPropagation();
      deskV1OpenCampaignMoreMenu(moreBtn, camp.id, {
        onDone: (result) => {
          if (result === 'deleted' && el.isConnected) window.deskV1Back();
          else deskV1FillCampaignSummary(el, params);
        },
      });
    };
    const pauseBtn = el.querySelector('[data-pause-btn]');
    if (pauseBtn) pauseBtn.onclick = () => {
      _writeState(camp, `Paused “${camp.plan.title}”`, 'paused', camp.state,
        { repaint: () => deskV1FillCampaignSummary(el, params) });
    };
    const resumeBtn = el.querySelector('[data-resume-btn]');
    if (resumeBtn) resumeBtn.onclick = () => _openResumeSheet(camp, el, params);
  }

  // R1-W S2: a plain state change (pause / resume / archive / restore) as one
  // DeskV1Store.write — optimistic, the PATCH, a rollback + the server's own
  // reason on a refusal — and undone by PATCHing the previous state back. Resume
  // is refused server-side for a campaign with no human approval on file.
  function _writeState(camp, label, nextState, prevState, extra) {
    extra = extra || {};
    const patch = (state) => () => {
      if (!DeskV1Store.live()) return Promise.resolve(null);
      return window.deskV1AfterCampaignSaved(camp.id).then(() => DeskV1Store.api(
        'PATCH', '/api/desk/campaigns/' + encodeURIComponent(camp.id) + '?shape=v1', { state }));
    };
    // extra.repaint(applied): applied is true once the change is in, false after
    // an Undo or a refusal put the previous state back.
    const repaint = () => { if (extra.repaint) extra.repaint(camp.state === nextState); };
    DeskV1Store.write({
      label,
      apply: () => { camp.state = nextState; if (extra.apply) extra.apply(); repaint(); },
      unapply: () => { camp.state = prevState; if (extra.unapply) extra.unapply(); },
      repaint,
      request: patch(nextState),
      undoRequest: patch(prevState),
      destructive: !!extra.destructive,
    });
  }

  // ── Pause / Resume (§6.2) ──────────────────────────────────────────────
  // Resuming isn't a silent restart: it shows the upcoming work affected,
  // then re-validates the plan (§4's shared `validatePlan` gate) plus an
  // expiry check the bound table itself doesn't cover (an end date that has
  // since passed, a post cap already reached, or a destination that went
  // held while paused). `_isoToday()` mirrors desk-v1-rules.js's own
  // `_isPastLocal` local-date convention rather than importing it (no
  // cross-module import in static/js).
  function _isoToday() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }
  function _planExpiryReason(plan) {
    if (!plan) return null;
    if (plan.end && plan.end.date && plan.end.date < _isoToday()) return 'its end date has passed';
    if (plan.end && plan.end.post_cap != null && plan.end.post_cap <= 0) return 'its post cap is reached';
    const held = (plan.destinations || []).find((d) => { const ch = _channel(d.account); return ch && ch.health === 'held'; });
    if (held) return `${(_channel(held.account) || {}).label || held.account} is held`;
    return null;
  }

  // "3 posts resume: Tue 09:00 …" (§6.2) — the earliest still-scheduled
  // version's own slot, same `_fmtWhenShort` weekday/time formatting the
  // content cards already use for a scheduled version's detail line.
  function _upcomingResumeText(camp) {
    const versions = [];
    _familiesFor(camp.id).forEach((f) => (f.versions || []).forEach((v) => {
      if (_SCHEDULED_STATES.has(v.state) && v.publishAt) versions.push(v);
    }));
    versions.sort((a, b) => (a.publishAt < b.publishAt ? -1 : 1));
    if (!versions.length) return 'Resuming restarts this campaign’s cadence. Missed slots are skipped, never posted late.';
    const at = new Date(versions[0].publishAt);
    const first = isNaN(at) ? versions[0].publishAt : new Intl.DateTimeFormat(undefined, {
      timeZone: window.DeskV1CalendarDates.userTz(), weekday: 'short', hour: 'numeric', minute: '2-digit',
    }).format(at);
    const ch = _channel(versions[0].channelId);
    const plural = versions.length === 1 ? 'post resumes' : 'posts resume';
    return `${versions.length} ${plural}: ${first}${ch ? ` on ${ch.label}` : ''}. Missed slots are skipped, never posted late.`;
  }

  // `after` (R2-11): the Launch page's own Resume also has to repaint the
  // panel it sits on, not just the summary bar.
  function _openResumeSheet(camp, summaryEl, params) {
    const repaint = () => { if (summaryEl) deskV1FillCampaignSummary(summaryEl, params); params.onChange?.(); };
    DeskV1Kit.openConfirmSheet({
      title: `Resume “${camp.plan.title}”?`,
      body: _upcomingResumeText(camp),
      confirmLabel: 'Resume', cancelLabel: 'Cancel',
      onConfirm: () => {
        // A campaign that was never started has no required limits to re-check.
        const validity = camp.startedAt ? DeskV1Kit.validatePlan(camp.plan) : { ok: true };
        const expiryReason = _planExpiryReason(camp.plan);
        if (!validity.ok || expiryReason) {
          const reason = expiryReason || `it's missing ${validity.missing.map((m) => m.label).join(', ')}`;
          // Resume doesn't restart silently: open Limits and say why.
          window.deskV1GotoCampaignPanel('limits', { campaignId: camp.id });
          DeskV1Kit.toast(`Can’t resume “${camp.plan.title}” — ${reason}. Fix it, then resume.`);
          return;
        }
        _writeState(camp, `Resumed “${camp.plan.title}”`, _resumeState(camp), camp.state, { repaint });
      },
    });
  }

  // ── Delete / Archive (item 3, MC-977 R0 UX pass; scope note from Dave/
  // Kestrel's review, 2026-09-28): a campaign that has never published
  // (draft/proposed) is fully removable — nothing exists anywhere else to
  // protect. One that has ever gone active/paused/completed carries
  // publication history and receipts, so the destructive action becomes
  // Archive (stops future work, keeps results) instead of outright Delete.
  // Both routes through the SAME in-page confirm sheet (d146df0's rule —
  // never window.confirm) and the SAME commandBus Undo. Shared here (not
  // duplicated in desk-v1-home.js) so Home's card menu and the campaign
  // page's header menu can never drift on the draft/published boundary.
  function _isPrePublish(camp) { return camp.state === 'proposed' || camp.state === 'draft'; }
  // A draft posts what a person approves, and on Autopilot posts by itself.
  function _inUse(camp) { return !_isPrePublish(camp) || !!camp.autopilot?.enabled || !!camp.autopilot?.off || _hasPublished(camp.id); }
  function _resumeState(camp) { return camp.startedAt ? 'active' : 'draft'; }
  window.deskV1CampaignInUse = _inUse;

  // Cascades to the campaign's own families/versions and conversations —
  // Home's _needsYouItems() iterates ALL families/conversations with no
  // existence check on their campaignId, so leaving them behind would
  // deep-link Home's Needs You rail into a campaign that no longer exists.
  // Undo restores every removed item at its ORIGINAL array index (captured
  // before removal), not just appended at the end, so array order — and any
  // other code that assumes it — survives an undo unchanged.
  //
  // Live (Ron 2026-10-30, 'FL3 V2'): this used to splice the local arrays
  // only, through the bare commandBus, and never called the server, so the
  // next workspace load put the "deleted" draft back. It is now one
  // DeskV1Store.write: DELETE after any create still in flight, a refusal
  // rolls the campaign back with the server's reason, and Undo POSTs
  // .../restore, which puts back the campaign AND its pieces exactly as the
  // server trashed them (mc/desk_campaign_trash.py). A 404 is not a refusal:
  // the server holds no such campaign, so the local row was already a ghost.
  function _deleteCampaignCascade(camp, onDone) {
    const campaigns = _campaigns();
    const families = _families();
    const conversations = _conversations();
    const S = window.DeskV1Store;
    const id = encodeURIComponent(camp.id);
    let campIdx, famRemoved, convRemoved;
    return S.write({
      label: `Deleted “${camp.plan.title || 'Untitled draft'}”`,
      destructive: true,
      request: () => window.deskV1AfterCampaignSaved(camp.id)
        .then(() => S.api('DELETE', '/api/desk/campaigns/' + id))
        .catch((e) => { if (e && e.status === 404) return { ok: true, missing: true }; throw e; }),
      undoRequest: () => S.api('POST', '/api/desk/campaigns/' + id + '/restore?shape=v1'),
      apply: () => {
        campIdx = campaigns.indexOf(camp);
        famRemoved = [];
        for (let i = families.length - 1; i >= 0; i--) {
          if (families[i].campaignId === camp.id) { famRemoved.unshift({ item: families[i], idx: i }); families.splice(i, 1); }
        }
        convRemoved = [];
        for (let i = conversations.length - 1; i >= 0; i--) {
          if (conversations[i].campaignId === camp.id) { convRemoved.unshift({ item: conversations[i], idx: i }); conversations.splice(i, 1); }
        }
        if (campIdx >= 0) campaigns.splice(campIdx, 1);
        if (onDone) onDone('deleted');
      },
      unapply: () => {
        if (campaigns.includes(camp)) return;
        campaigns.splice(Math.min(campIdx, campaigns.length), 0, camp);
        famRemoved.forEach(({ item, idx }) => families.splice(idx, 0, item));
        convRemoved.forEach(({ item, idx }) => conversations.splice(idx, 0, item));
        if (onDone) onDone('restored');
      },
    });
  }

  // R2-3b (Ron 2026-09-30, "an option to delete a drafted campaign, at least
  // from the main Desk page"): a Draft has nothing to protect and is cheap to
  // remake, so deleting one asks no confirmation — the Undo toast
  // (`_deleteCampaignCascade`'s commandBus entry) is the safety. Shared by
  // Home's per-row trash and the campaign page's ⋯ › Delete draft. Refuses any
  // other state: proposed/active/... keep the confirm-sheet/Archive paths.
  function deskV1DeleteDraftCampaign(campaignId, onDone) {
    const camp = _campaign(campaignId);
    if (!camp || camp.state !== 'draft' || _inUse(camp)) return false;
    _deleteCampaignCascade(camp, onDone);
    return true;
  }
  window.deskV1DeleteDraftCampaign = deskV1DeleteDraftCampaign;

  // Archive never touches families/conversations/results — §"keeps results
  // and receipts" means literally nothing else in fixture data moves; only
  // camp.state changes, same one-field mutation Pause already makes.
  // `_preArchiveState` mirrors project.js's `_prePauseState` convention: the
  // commandBus Undo toast (below) restores it immediately, but a project
  // page's `More › Restore` (IA6, §5 row IA6) may act long after that toast
  // has expired, so the field has to outlive it.
  function _archiveCampaign(camp, onDone) {
    const prevState = camp.state;
    _writeState(camp, `Archived “${camp.plan.title}”`, 'archived', prevState, {
      apply: () => { camp._preArchiveState = prevState; },
      unapply: () => { delete camp._preArchiveState; },
      repaint: (applied) => { if (onDone) onDone(applied ? 'archived' : 'restored'); },
      destructive: true,
    });
  }

  // Restore (IA6, §5 row IA6): the project page's "More › Restore" on an
  // archived campaign's card (desk-v1-project.js). Puts the campaign back to
  // whatever state Archive found it in (`_preArchiveState` above) rather than
  // assuming "active" — an archived Paused campaign restores to Paused.
  function _restoreCampaign(camp, onDone) {
    const restoredState = camp._preArchiveState || _resumeState(camp);
    _writeState(camp, `Restored “${camp.plan.title}”`, restoredState, 'archived', {
      apply: () => { delete camp._preArchiveState; },
      unapply: () => { camp._preArchiveState = restoredState; },
      repaint: (applied) => { if (onDone) onDone(applied ? 'restored' : 'archived'); },
    });
  }
  window.deskV1RestoreCampaign = _restoreCampaign;

  // triggerEl's own parent becomes the positioned host (same convention as
  // _openCardMenu below) — works whether triggerEl sits in the campaign
  // header's own wrapper or a Home card's, so one function serves both.
  // opts.onDone(result) — 'deleted' | 'archived' | 'restored' — lets each
  // caller decide what a completed action means for ITS page (the campaign
  // page navigates Home away from a just-deleted campaign; Home just
  // re-renders its own grid either way).
  function deskV1OpenCampaignMoreMenu(triggerEl, campaignId, opts) {
    opts = opts || {};
    const camp = _campaign(campaignId);
    if (!camp) return;
    const host = triggerEl.parentElement;
    const existing = host.querySelector(':scope > .desk-v1-camp-cardmenu');
    if (existing) { existing.remove(); return; }
    // Only anchor a static host: a host the caller already positioned (Home's
    // absolute ⋯ wrapper) must stay where it is or the button jumps.
    if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    const prePublish = !_inUse(camp);
    const menu = document.createElement('div');
    menu.className = 'desk-v1-camp-cardmenu';
    menu.setAttribute('role', 'menu');
    menu.innerHTML = camp.state === 'draft' && prePublish
      ? `<button type="button" data-menu-delete-draft>Delete draft</button>`
      : prePublish
        ? `<button type="button" data-menu-delete>Delete campaign</button>`
        : `<button type="button" data-menu-archive>Archive campaign</button>`;
    host.appendChild(menu);
    DeskV1Kit.placePopover(menu, triggerEl);
    const close = () => { menu.remove(); document.removeEventListener('click', closer); };
    const closer = (e) => { if (!menu.contains(e.target) && e.target !== triggerEl) close(); };
    setTimeout(() => document.addEventListener('click', closer), 0);

    // e.stopPropagation() here (not just on the trigger) matters when this
    // menu mounts inside a clickable card (Home): close() detaches `menu`
    // from `host` synchronously, so by the time this click would otherwise
    // bubble to the card's own listener, e.target's ancestor chain no
    // longer reaches .desk-v1-camp-card-more — closest() can't find it, and
    // the click fell through to the card's navigate handler. Stopping
    // propagation at the source doesn't depend on DOM structure surviving
    // the handler that runs first.
    const delDraftBtn = menu.querySelector('[data-menu-delete-draft]');
    if (delDraftBtn) delDraftBtn.onclick = (e) => {
      e.stopPropagation();
      close();
      deskV1DeleteDraftCampaign(camp.id, opts.onDone);
    };
    const delBtn = menu.querySelector('[data-menu-delete]');
    if (delBtn) delBtn.onclick = (e) => {
      e.stopPropagation();
      close();
      DeskV1Kit.openConfirmSheet({
        title: `Delete “${camp.plan.title}”?`,
        body: 'This removes the campaign and its draft content. Nothing here has published yet, so there is nothing on any platform to clean up. You can undo right after.',
        confirmLabel: 'Delete', cancelLabel: 'Cancel',
        onConfirm: () => _deleteCampaignCascade(camp, opts.onDone),
      });
    };
    const archBtn = menu.querySelector('[data-menu-archive]');
    if (archBtn) archBtn.onclick = (e) => {
      e.stopPropagation();
      close();
      DeskV1Kit.openConfirmSheet({
        title: `Archive “${camp.plan.title}”?`,
        body: 'Archiving stops future activity on this campaign and keeps its results and receipts. It does not remove any posts already on a platform. You can undo right after.',
        confirmLabel: 'Archive', cancelLabel: 'Cancel',
        onConfirm: () => _archiveCampaign(camp, opts.onDone),
      });
    };
  }
  window.deskV1OpenCampaignMoreMenu = deskV1OpenCampaignMoreMenu;

  // R2-6: the bounds shape `DeskV1Kit.boundsWiden`/`nextBoundsHash` compare —
  // pulled from wherever each dimension actually lives on a campaign today
  // (`plan.accounts`/`plan.cadence`/`plan.end`, the top-level `term`, and
  // the shared `how.budget` object). Kept local to this file rather than
  // exported from kit.js: kit's own comment on `boundsWiden` says it takes
  // "the canonical bounds object" as a given, never how to build one from a
  // campaign — that assembly is a caller concern, and this is its only
  // caller so far.
  function _currentBounds(camp) {
    const plan = camp.plan || {};
    return {
      accounts: plan.accounts || [],
      cadence: plan.cadence || {},
      end: plan.end || {},
      term: { ends: camp.term && camp.term.ends },
      // The campaign's own budget is the top-level one; plan.how is a copy that a reload may not carry.
      budget: (camp.how && camp.how.budget) || (plan.how && plan.how.budget) || { source: 'none' },
    };
  }

  // The agent's one waiting question (fixtures: `proposedExtras[camp].blocker`).
  // "Answered" is a record on the campaign (`camp.answers`), not DOM state, so
  // it survives a repaint and the What stop's own blocker card reads it too.
  function _pendingQuestion(camp) {
    const blocker = ((_fx().proposedExtras || {})[camp.id] || {}).blocker;
    if (!blocker) return null;
    return (camp.answers || []).some((a) => a.id === blocker.id) ? null : blocker;
  }
  function _answerQuestion(camp, blocker, answer, repaint) {
    DeskV1Kit.commandBus.run({
      label: `Answered ${DeskV1Kit.deskAgentName({ project: _project(camp.projectId), campaign: camp })}’s question: “${answer.label}”`,
      do: () => { (camp.answers = camp.answers || []).push({ id: blocker.id, question: blocker.question, answer_id: answer.id, answer: answer.label, at: new Date().toISOString() }); repaint(); },
      undo: () => { camp.answers = (camp.answers || []).filter((a) => a.id !== blocker.id); repaint(); },
    });
  }
  window.deskV1CampaignPendingQuestion = _pendingQuestion;
  window.deskV1CampaignAnswerQuestion = _answerQuestion;

  // ────────────────────────────────────────────────────────────────────────
  // Posy box (§3.4, right column). Scope label follows `_st.selection`,
  // updated by `_setSelection()` below whenever the campaign/a card is
  // selected. Suggestion + chips come from CAMPAIGN_SUGGESTIONS (T2a's own
  // fixture section) keyed by campaignId.
  // ────────────────────────────────────────────────────────────────────────
  function _setSelection(scope, id, label) {
    if (!_st) return;
    _st.selection = { scope, id, label };
    const host = document.getElementById('desk-v1-camp-rightcol');
    if (host) deskV1FillCampaignRightColumn(host, { campaignId: _st.campaignId });
  }

  function deskV1FillCampaignRightColumn(el, params) {
    const camp = _campaign(params.campaignId);
    if (!camp) { el.innerHTML = ''; return; }
    const st = _ensureState(camp.id);
    const sugg = (_fx().campaignSuggestions || {})[camp.id] || {};
    const scopeLabel = st.selection.scope === 'card' ? st.selection.label : camp.plan.title;
    const project = _project(camp.projectId);
    const agentRef = DeskV1Kit.deskAgentRef({ project, campaign: camp });
    // The Brief picker needs a project before it can offer the project's Floor roster.
    if (!project) {
      el.innerHTML = `<div class="desk-v1-camp-posy desk-v1-camp-noagent" data-no-agent>
        <div class="desk-thread-head"><span class="desk-thread-name">No agent yet</span></div>
        <div class="desk-v1-rules-hint">Pick a project on Brief, then choose its Desk agent. You can fill in the stops by hand in the meantime.</div>
      </div>`;
      return;
    }
    el.innerHTML = `<div class="desk-v1-camp-posy">${DeskV1Kit.posyBoxHTML({
      inputId: 'desk-v1-camp-posy-input', scopeLabel, suggestion: sugg.suggestion, chips: sugg.chips, agentRef, pickAgent: true, pickerHere: params.panel === 'how',
    })}</div>`;
    if (window.DeskV1HowModel) window.DeskV1HowModel.paintBox(el, camp);
    // The box only SHOWS the agent. With none chosen its name is a link to the
    // Campaign card on Brief (the one picker): open Brief if another stop is up,
    // scroll the card into view and put focus on the picker.
    const gotoAgentBtn = el.querySelector('[data-goto-campaign-agent]');
    if (gotoAgentBtn) gotoAgentBtn.onclick = () => {
      const focusCard = () => {
        const card = document.querySelector('[data-how-frame]');
        if (!card) return;
        card.scrollIntoView({ block: 'center', behavior: 'smooth' });
        const pick = card.querySelector('[data-how-agent]');
        if (pick && !pick.disabled) pick.focus({ preventScroll: true });
        else { const proj = card.querySelector('[data-setup-project]'); if (proj) proj.focus({ preventScroll: true }); }
      };
      if (document.querySelector('[data-how-frame]')) focusCard();
      else if (typeof window.deskV1GotoCampaignPanel === 'function') {
        window.deskV1GotoCampaignPanel('how', { campaignId: camp.id });
        setTimeout(focusCard, 60);
      }
    };
    // Live: the box is a conversation with the campaign's agent (desk-v1-campaign-chat.js
    // takes the box over; the Suggest button's fixed line goes to it as a message).
    if (window.DeskV1CampaignChat && window.DeskV1CampaignChat.mount(el.querySelector('.desk-v1-posy-box'), {
      campaign: camp, agentRef, agentName: DeskV1Kit.deskAgentName({ project, campaign: camp }),
      selection: st.selection, onScopeClick: () => _setSelection('campaign', null, null),
    })) return;
    DeskV1Kit.bindPosyBox(el.querySelector('.desk-v1-camp-posy'), 'desk-v1-camp-posy-input', (text) => {
      DeskV1Kit.toast('Sent to ' + DeskV1Kit.deskAgentName({ project, campaign: camp }) + ': “' + text + '”');
      DeskV1Kit.paintPosyReadyNoDiff(el.querySelector('.desk-v1-camp-posy'));
    }, {
      onScopeClick: () => _setSelection('campaign', null, null),
      // §5/T3: the key must be a stable id, never a label — two cards can
      // share a title (same bug desk-v1-video.js's own _posyDraftKey fixed),
      // which would collapse their Posy drafts onto one entry.
      // §3 T3 row: every draft key is prefixed `project:<pid>:` so Home's
      // project card (`anyPosyWorking('project:<pid>:')`) sees work in flight
      // anywhere under that project, not just this one campaign scope.
      draftKey: `project:${camp.projectId || ''}:campaign:${camp.id}:${st.selection.scope}:${st.selection.id || ''}`,
      taskLifecycle: true,
    });
  }

  window.deskV1FillCampaignSummary = deskV1FillCampaignSummary;
  window.deskV1FillCampaignRightColumn = deskV1FillCampaignRightColumn;
  // The Autopilot block and the limit editors compare against these.
  window.deskV1CampaignBounds = _currentBounds;
})();
