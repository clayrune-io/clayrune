// Calendar placement used by the campaign When tray and Calendar Home.
(function () {
  const esc = (s) => window.esc(String(s ?? ''));
  const state = () => window.DeskV1Store.state();
  const versions = (fam) => window.DeskV1ComposerChannels.versions(fam);
  const when = (v) => window.deskV1CalendarVersionWhen(v);
  let drag = null;

  function reason(fam, channelId) {
    const camp = state().campaigns.find((c) => c.id === fam.campaignId);
    const ch = state().channels.find((c) => c.id === channelId);
    if (!ch || !(camp?.plan?.accounts || []).includes(channelId)) return 'Outside this post’s campaign accounts';
    if (fam.archivedAt) return 'This post is archived';
    if (ch.health === 'held') return window.DeskV1Kit.channelCapabilityCopy(ch);
    const v = versions(fam).find((v) => v.channelId === channelId);
    if (v && window.DeskV1ComposerChannels.sent(v)) return 'This destination has already been sent';
    if (v && when(v)) return 'This destination already has a time; move its calendar chip';
    if (ch.platform === 'youtube') return window.DeskV1YouTubePost.errors(v?.body || fam.body, fam.assets)[0] || '';
    // MediaFormats validates uploads, not platform destinations. No shared
    // per-platform media-duration refusal exists; unknown cases are allowed.
    return '';
  }
  const placing = new Set();
  async function schedule(fam, channelId, at, repaint) {
    const refusal = reason(fam, channelId);
    if (refusal) { window.DeskV1Kit.toast(refusal); return { ok: false, error: refusal }; }
    if (!at || isNaN(at)) return { ok: false, error: 'Choose a date and time.' };
    if (placing.has(fam.id)) return { ok: false, error: 'This post is already being placed.' };
    placing.add(fam.id);
    try {
      await window.deskV1QueuePiece(fam.id, async () => {
        // Recheck after an earlier write settles; a double drop must not create duplicates.
        const refusal = reason(fam, channelId);
        if (refusal) throw new Error(refusal);
        const camp = state().campaigns.find((c) => c.id === fam.campaignId);
        const selected = new Set(versions(fam).map((v) => v.channelId)); selected.add(channelId);
        await window.DeskV1ComposerChannels.sync(camp, { fam, selected, repaint });
      });
      const v = versions(fam).find((v) => v.channelId === channelId);
      const result = await window.deskV1CalendarRescheduleVersion(v.id, at, repaint);
      return result;
    } catch (e) {
      const error = e.message || String(e); window.DeskV1Kit.toast(`Time not saved: ${error}`); repaint();
      return { ok: false, error };
    } finally {
      placing.delete(fam.id);
    }
  }
  function keyboard(root, card, fam, repaint, focusAfterPlace) {
    const existing = root.querySelector('[data-cal-tray-picker]');
    if (existing) {
      const sameTrigger = existing.previousElementSibling === card;
      existing.remove();
      if (sameTrigger) return;
    }
    const camp = state().campaigns.find((c) => c.id === fam.campaignId);
    const pop = document.createElement('div'); pop.dataset.calTrayPicker = ''; pop.className = 'desk-v1-cal-tray-picker';
    pop.innerHTML = `<label>Channel <select data-cal-tray-channel>${window.DeskV1ComposerChannels.accounts(camp).map((ch) => {
      const refusal = reason(fam, ch.id);
      return `<option value="${esc(ch.id)}" ${refusal ? 'disabled' : ''}>${esc(ch.label || ch.identity || ch.platform)}${refusal ? ` — ${esc(refusal)}` : ''}</option>`;
    }).join('')}</select></label><label>Date and time <input type="datetime-local" data-cal-tray-time></label>
      <button type="button" data-cal-tray-save>Set time</button><button type="button" data-cal-tray-cancel>Cancel</button><p role="status"></p>`;
    card.after(pop);
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Place ' + fam.title);
    const channel = pop.querySelector('select');
    const submit = pop.querySelector('[data-cal-tray-save]');
    if (!channel.value) {
      submit.disabled = true;
      pop.querySelector('[role="status"]').textContent = 'This post has no available campaign account.';
    }
    window.DeskV1Kit.placePopover(pop, card);
    pop.querySelector('[data-cal-tray-cancel]').onclick = () => { pop.remove(); card.focus(); };
    pop.onkeydown = (e) => { if (e.key === 'Escape') { e.stopPropagation(); pop.remove(); card.focus(); } };
    pop.querySelector('[data-cal-tray-save]').onclick = async (e) => {
      const input = pop.querySelector('[data-cal-tray-time]');
      if (!input.value || !input.validity.valid) { pop.querySelector('[role="status"]').textContent = 'Choose a date and time.'; return; }
      e.target.disabled = true;
      const result = await schedule(fam, pop.querySelector('select').value, new Date(input.value), repaint);
      if (result?.ok) focusAfterPlace?.();
      else if (pop.isConnected) { pop.querySelector('[role="status"]').textContent = result?.error || 'Time unchanged'; e.target.disabled = false; }
    };
    channel.focus({ preventScroll: true });
  }
  function bind(root, repaint, {
    targetSelector, channelFor, focusAfterPlace, dragSourceSelector = 'button',
    timeForDay = (day) => new Date(day + 'T12:00:00'),
  }) {
    root.querySelectorAll('[data-unsched-family]').forEach((card) => {
      const fam = state().families.find((f) => f.id === card.dataset.unschedFamily);
      card.onclick = () => {
        if (!card.dataset.dragged) keyboard(root, card, fam, repaint, focusAfterPlace);
      };
      const source = card.closest(dragSourceSelector);
      source.addEventListener('pointerdown', (event) => {
        if (event.target.closest('[data-cal-info], [data-cal-tray-picker], [data-home-tray-edit], [data-post-actions], .desk-v1-agent-button')) return;
        let targets = new Map();
        let hover = null;
        const targetAt = (x, y) => document.elementFromPoint(x, y)?.closest(targetSelector);
        const setHover = (cell, active) => {
          if (!cell) return;
          cell.classList.toggle('pd-drop-hover', active);
          const preview = cell.querySelector('.desk-v1-cal-cell-preview');
          if (preview) preview.textContent = active ? cell.title : '';
        };
        window.PointerDrag.begin(source, event, {
          isDragActive: () => !!drag, getDragState: () => drag, setDragState: (value) => { drag = value; },
          draggingClass: 'desk-v1-cal-unscheduled-dragging', ghostClass: 'pd-ghost desk-v1-cal-chip-ghost',
          ghostHTML: () => esc(fam.title), ghostRotationDeg: -3, ghostOffsetX: 18, ghostOffsetY: 18,
          onActivate: () => {
            card.dataset.dragged = 'true';
            root.querySelector('[data-cal-tray-picker]')?.remove();
            window.DeskV1CalendarPreview.hide();
            targets = new Map([...root.querySelectorAll(targetSelector)].map((cell) => {
              const channelId = channelFor(fam, cell);
              const refusal = channelId ? reason(fam, channelId) : 'This post has no available campaign account';
              cell.classList.add(refusal ? 'desk-v1-cal-target-refused' : 'desk-v1-cal-target-ok');
              cell.title = refusal || `Schedule ${cell.dataset.dayKey}`;
              return [cell, channelId];
            }));
          },
          onMove: (s, x, y) => {
            const cell = targetAt(x, y);
            if (cell === hover) return;
            setHover(hover, false);
            hover = targets.has(cell) ? cell : null;
            setHover(hover, true);
          },
          onDrop: (s, x, y) => {
            const cell = targetAt(x, y);
            return targets.has(cell) ? cell : null;
          },
          afterDrop: (s, target) => {
            if (!target) return;
            const channelId = targets.get(target);
            if (channelId) schedule(fam, channelId, timeForDay(target.dataset.dayKey), repaint);
            else window.DeskV1Kit.toast('This post has no available campaign account.');
          },
          onTeardown: () => {
            setHover(hover, false);
            for (const cell of targets.keys()) {
              cell.classList.remove('desk-v1-cal-target-ok', 'desk-v1-cal-target-refused');
              cell.removeAttribute('title');
            }
          },
          onEnd: () => { setTimeout(() => { delete card.dataset.dragged; }, 0); },
        });
      });
    });
  }

  window.DeskV1CalendarPlacement = { bind, reason };
})();
