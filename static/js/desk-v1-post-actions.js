// Post actions for dated, unscheduled and archived cards.
(function () {
  const terminal = new Set(['verified_published', 'you_reported', 'not_posted', 'failed', 'skipped', 'archived']);
  const restorable = new Set(['drafting', 'needs_review', 'planned']);
  const pendingSkip = new Set();
  const store = () => window.DeskV1Store;
  const kit = () => window.DeskV1Kit;
  const esc = (value) => window.esc(String(value));
  let closeMenu;

  function skipped(family) {
    const versions = family.versions || [];
    return versions.some((version) => version.state === 'skipped')
      && versions.every((version) => terminal.has(version.state) || window.DeskV1ComposerChannels.sent(version));
  }

  function openPiece(family, campaign, composerOptions) {
    // A video post is a post: the composer holds its words, accounts and time.
    // Its film is edited in the Studio, reached from inside the composer.
    if (['post', 'video'].includes(family.kind)) return window.DeskV1Composer.open(campaign, family, composerOptions);
    const review = family.versions.find((version) => version.state === 'needs_review');
    window.deskV1Nav('piece', { campaignId: campaign?.id, familyId: family.id,
      projectId: campaign?.projectId || family.projectId, versionId: review?.id || null });
  }

  function changed(trigger, repaint) {
    const card = trigger.closest('[data-home-post], [data-home-archived-post], [data-home-tray-post]');
    const root = card?.closest('#desk-v1-body');
    return () => {
      const hadFocus = card?.contains(document.activeElement) || document.activeElement === document.body;
      repaint();
      if (!root?.isConnected || !hadFocus || trigger.isConnected) return;
      const attr = ['data-home-post', 'data-home-archived-post', 'data-home-tray-post'].find((key) => card.hasAttribute(key));
      const id = CSS.escape(card.getAttribute(attr));
      const trayFallback = attr === 'data-home-tray-post' ? '[data-home-tray-close], [data-home-tray-collapse]' : '';
      const next = [`[${attr}="${id}"] [data-post-actions]`, trayFallback, '[data-home-filter][aria-pressed="true"]', '[data-home-filters]']
        .filter(Boolean).flatMap((selector) => [...root.querySelectorAll(selector)]).find((button) => button.offsetWidth);
      next?.focus({ preventScroll: true });
    };
  }

  async function skip(family, repaint) {
    if (pendingSkip.has(family.id)) return;
    const targets = family.versions.filter((version) => !terminal.has(version.state));
    if (!targets.length) { kit().toast('Nothing to change — every version already concluded.'); return; }
    const label = `Skipped “${family.title}”`;
    if (!store().live()) {
      const before = targets.map((version) => version.state);
      return store().write({
        label, destructive: true, repaint,
        apply: () => { targets.forEach((version) => { version.state = 'skipped'; }); repaint(); },
        unapply: () => { targets.forEach((version, i) => { version.state = before[i]; }); },
      });
    }
    pendingSkip.add(family.id);
    try {
      await window.deskV1QueuePiece(family.id, async () => {
        if (family.archivedAt || !store().state().families.includes(family)) return;
        for (const version of family.versions) {
          const before = version.state;
          if (terminal.has(before)) continue;
          const path = '/api/desk/pieces/' + encodeURIComponent(family.id) + '/versions/' + encodeURIComponent(version.id);
          const persist = async (state) => {
            const saved = await store().api('PATCH', path, { state });
            Object.assign(family.versions.find((row) => row.id === version.id), saved.versions.find((row) => row.id === version.id));
            repaint();
          };
          await store().write({
            label, destructive: true, apply: () => {}, unapply: () => {},
            request: () => persist('skipped'),
            undoRequest: restorable.has(before)
              ? () => window.deskV1QueuePiece(family.id, () => persist(before)) : undefined,
            irreversible: restorable.has(before) ? false
              : () => label + '. Undo unavailable: the previous state cannot be restored here.',
          });
        }
      });
    } finally { pendingSkip.delete(family.id); }
  }

  function button(family) {
    return `<button type="button" data-post-actions="${esc(family.id)}" aria-label="More actions for ${esc(family.title)}"
      aria-haspopup="menu" aria-expanded="false">⋯</button>`;
  }

  function openMenu(trigger, family, campaign, { repaint, extra, calendar = false }) {
    const alreadyOpen = trigger.getAttribute('aria-expanded') === 'true';
    closeMenu?.(false);
    if (alreadyOpen) return;
    const update = calendar ? changed(trigger, repaint) : repaint;
    const hidden = family.archivedAt || skipped(family);
    const popup = document.createElement('div');
    popup.className = 'desk-v1-camp-cardmenu desk-v1-post-actions-menu';
    popup.setAttribute('role', 'menu');
    popup.setAttribute('aria-label', 'Post actions');
    popup.innerHTML = hidden ? '' : '<button type="button" data-menu-dup>Duplicate</button><button type="button" data-menu-skip>Skip</button>';
    const close = (focus = true) => {
      popup.remove();
      trigger.setAttribute('aria-expanded', 'false');
      document.removeEventListener('click', outside);
      closeMenu = null;
      if (focus && trigger.isConnected) trigger.focus({ preventScroll: true });
    };
    const outside = (event) => { if (!popup.contains(event.target) && !trigger.contains(event.target)) close(false); };
    const add = (key, label, handler) => {
      const action = document.createElement('button');
      action.type = 'button';
      action.setAttribute('data-menu-' + key, '');
      action.textContent = label;
      action.onclick = () => { close(); handler(); };
      popup.append(action);
    };
    if (!hidden) {
      extra?.(popup, close);
      popup.querySelector('[data-menu-skip]').onclick = () => { close(); skip(family, update); };
      window.DeskV1ComposerDuplicate.menu(popup, close, family, campaign, trigger, update, calendar);
      const chip = trigger.closest('[data-cal-preview-version]')?.querySelector('[data-chip-version]');
      const version = family.versions.find((item) => item.id === chip?.dataset.chipVersion);
      if (version && window.deskV1CalendarVersionWhen(version)) {
        add('date-time', 'Date and time', () => window.DeskV1CalendarDetail.open(chip, family, version, update));
      }
    }
    const lifecycle = window.DeskV1PieceLifecycle;
    add('archive', hidden ? 'Restore post' : 'Archive', () => lifecycle.archive(family, Boolean(hidden), update));
    add('delete-piece', 'Delete post', () => {
      if (calendar && !hidden && window.DeskV1PostDeleteScope.ask(trigger, family, update)) return;
      kit().openConfirmSheet({
        title: `Delete “${family.title}”?`, body: 'This post and its versions will be moved to Trash.',
        confirmLabel: 'Delete', cancelLabel: 'Cancel',
        onConfirm: () => lifecycle.remove(family, update), onDecline: () => trigger.focus({ preventScroll: true }),
      });
      document.querySelector('.desk-v1-rules-confirm-overlay [data-confirm-decline]')?.focus();
    });
    const actions = () => [...popup.querySelectorAll('button:enabled')];
    popup.querySelectorAll('button').forEach((action) => action.setAttribute('role', 'menuitem'));
    popup.onkeydown = (event) => {
      if (event.key === 'Escape') { event.stopPropagation(); event.preventDefault(); close(); }
      if (event.key === 'Tab') { close(); return; }
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const enabled = actions();
      const offset = event.key === 'ArrowDown' ? 1 : -1;
      const index = (enabled.indexOf(document.activeElement) + offset + enabled.length) % enabled.length;
      enabled[event.key === 'Home' ? 0 : event.key === 'End' ? enabled.length - 1 : index].focus();
    };
    closeMenu = close;
    trigger.setAttribute('aria-expanded', 'true');
    trigger.after(popup);
    kit().placePopover(popup, trigger);
    document.addEventListener('click', outside);
    actions()[0]?.focus({ preventScroll: true });
  }

  function bind(root, repaint) {
    root.querySelectorAll('[data-post-actions]').forEach((trigger) => {
      trigger.onclick = () => {
        const { families, campaigns } = store().state();
        const family = families.find((item) => item.id === trigger.dataset.postActions);
        if (!family) return;
        const campaign = campaigns.find((item) => item.id === family.campaignId);
        openMenu(trigger, family, campaign, { repaint, calendar: true });
      };
    });
  }

  window.DeskV1PostActions = { openMenu, openPiece, skipped, button, bind, close: () => closeMenu?.(false) };
})();
