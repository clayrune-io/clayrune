// C4: fresh saved drafts, with destination accounts bounded by the target plan.
(function () {
  const store = () => window.DeskV1Store;
  const copy = (v) => JSON.parse(JSON.stringify(v));
  const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2);
  const pending = new Set();
  let closePicker = null;

  // Demo projection only. Live copies are assembled under the backend store lock.
  function localDraft(source, campaign, id) {
    const seen = new Set();
    const versions = (source.versions || []).filter((v) => {
      if ((campaign && !(campaign.plan.accounts || []).includes(v.channelId)) || seen.has(v.channelId)
          || !store().state().channels.some((c) => c.id === v.channelId)
          || ['archived', 'skipped'].includes(v.state)) return false;
      seen.add(v.channelId); return true;
    }).map((v) => ({ id: 'cv-' + uid(), channelId: v.channelId, state: 'drafting', revision: 0,
      body: v.body || '', format: v.format, approved: null, claimsState: {},
      ...(v.claims ? { claims: v.claims.map((c) => ({ ...copy(c), text: c.original || c.text, verdict: c.source ? 'ok' : 'blocked' })) } : {}) }));
    const origin = store().state().campaigns.find((item) => item.id === source.campaignId);
    return { id, campaignId: campaign?.id ?? null, projectId: campaign ? campaign.projectId : source.projectId || origin?.projectId, kind: 'post',
      title: (source.title || 'Untitled post').slice(0, 193) + ' (copy)', body: source.body || '',
      assets: (source.assets || []).map((a) => ({ ...copy(a), id: 'asset-' + uid() })),
      versions, draft: { status: 'drafting' } };
  }

  async function duplicate(source, campaign, repaint) {
    if (pending.has(source.id)) return;
    pending.add(source.id);
    try {
      return await window.deskV1QueuePiece(source.id, async () => {
        const draft = localDraft(source, campaign, 'fam-copy-' + uid());
        const families = store().state().families;
        const result = await store().write({
          label: 'Duplicated post as a draft',
          apply: () => { if (!families.includes(draft)) families.push(draft); },
          unapply: () => {
            const i = families.indexOf(draft); if (i >= 0) families.splice(i, 1);
            // Undo from inside the copy's composer must not strand you on a deleted draft.
            const shown = document.querySelector('[data-composer]')?.dataset.composerFamily;
            if (shown === draft.id && window.deskV1CanGoBack()) window.deskV1Back();
          },
          request: async () => {
            const saved = await store().api('POST', '/api/desk/pieces/' + encodeURIComponent(source.id) + '/duplicate',
              { id: draft.id, campaign_id: campaign?.id ?? null });
            Object.keys(draft).forEach((key) => { delete draft[key]; }); Object.assign(draft, saved);
            return saved;
          },
          undoRequest: () => window.deskV1QueuePiece(draft.id, () => store().api('DELETE', '/api/desk/pieces/' + encodeURIComponent(draft.id))),
          repaint,
        });
        if (result.ok) window.DeskV1Composer.open(campaign, draft);
        return result;
      });
    } catch (e) {
      window.DeskV1Kit.toast('Could not duplicate post: ' + (e.message || e));
    } finally { pending.delete(source.id); }
  }

  function campaignPicker(trigger, source, targets, repaint) {
    if (closePicker) closePicker();
    const picker = document.createElement('div');
    picker.className = 'desk-v1-addto-menu desk-v1-post-targets';
    picker.setAttribute('role', 'menu'); picker.setAttribute('aria-label', 'Duplicate to campaign');
    const host = trigger.parentElement;
    if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    const close = (focus = true) => {
      picker.remove(); document.removeEventListener('click', outside); closePicker = null;
      if (focus && trigger.isConnected) trigger.focus();
    };
    const outside = (event) => { if (!picker.contains(event.target)) close(false); };
    closePicker = close;
    const projects = store().state().projects;
    for (const campaign of targets) {
      const button = document.createElement('button');
      button.type = 'button'; button.setAttribute('role', 'menuitem');
      button.textContent = campaign
        ? `${campaign.plan.title || 'Untitled campaign'} · ${projects.find((p) => p.id === campaign.projectId)?.name || campaign.projectId || 'No project'}`
        : 'No campaign';
      button.onclick = (event) => { event.stopPropagation(); close(); duplicate(source, campaign, repaint); };
      picker.appendChild(button);
    }
    picker.onkeydown = (event) => {
      const buttons = [...picker.querySelectorAll('button')], index = buttons.indexOf(document.activeElement);
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
      else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault(); (buttons[(index + (event.key === 'ArrowDown' ? 1 : buttons.length - 1)) % buttons.length]).focus();
      }
    };
    host.appendChild(picker); window.DeskV1Kit.placePopover(picker, trigger);
    document.addEventListener('click', outside);
    picker.querySelector('button')?.focus();
  }

  function menu(el, close, source, campaign, trigger, repaint, calendar) {
    const same = el.querySelector('[data-menu-dup]');
    if (source.kind !== 'post') {
      if (store().live()) {
        same.disabled = true;
        same.title = 'This action is not connected yet. Nothing was sent or changed.';
      } else same.onclick = () => {
        close();
        const id = source.id + '-copy-' + uid();
        const draft = { id, campaignId: source.campaignId, kind: source.kind, title: source.title + ' (copy)',
          wordCount: source.wordCount, versions: [{ id: id + '-v1', channelId: null, state: 'drafting', revision: 0 }] };
        const families = store().state().families;
        store().write({
          label: `Duplicated “${source.title}”`, repaint,
          apply: () => { families.push(draft); repaint(); },
          unapply: () => { const index = families.indexOf(draft); if (index >= 0) families.splice(index, 1); },
        });
      };
      return;
    }
    same.disabled = pending.has(source.id);
    same.onclick = () => { close(); duplicate(source, campaign, repaint); };
    const other = document.createElement('button');
    other.type = 'button'; other.dataset.menuDupCampaign = ''; other.textContent = 'Duplicate to campaign…';
    const targets = store().state().campaigns.filter((c) => (calendar || c.id !== campaign?.id) && c.state !== 'archived');
    if (calendar) targets.push(null);
    other.disabled = !targets.length || pending.has(source.id);
    other.onclick = (event) => {
      // This click belongs to the removed parent menu, not the new picker.
      event.stopPropagation();
      close();
      campaignPicker(trigger, source, targets, repaint);
    };
    same.after(other);
  }
  window.DeskV1ComposerDuplicate = { menu };
})();
