// Shared Desk window behaviour for short calendar forms.
(function () {
  function open(trigger, key, title, body) {
    const dialog = document.createElement('dialog');
    dialog.className = 'dc-calendar-sheet';
    dialog.dataset.calendarSheet = key;
    dialog.setAttribute('aria-labelledby', `dc-sheet-${key}`);
    dialog.innerHTML = `<div><header data-modal-drag-handle><h2 id="dc-sheet-${key}">${title}</h2>
      <div class="dc-calendar-sheet-actions">${window.DeskV1AgentButton.html()}
        <button type="button" data-sheet-close aria-label="Close">×</button></div></header>${body}</div>`;
    const layer = document.getElementById('modal-layer');
    layer.append(dialog);
    window.DeskV1Window.attach(key, dialog.firstElementChild, dialog);
    const observer = new MutationObserver(() => { if (!trigger.isConnected) dialog.close(); });
    observer.observe(layer, { childList: true, subtree: true });
    dialog.addEventListener('close', () => {
      observer.disconnect();
      dialog.remove();
      trigger.focus({ preventScroll: true });
    });
    dialog.querySelector('[data-sheet-close]').onclick = () => dialog.close();
    dialog.addEventListener('keydown', (event) => event.stopPropagation());
    dialog.showModal();
    return dialog;
  }

  function selectedCampaign(workspace, state) {
    const visible = workspace.campaigns.filter((campaign) => !state.excludedCampaigns.has(campaign.id));
    return state.excludedCampaigns.has('') && visible.length === 1 ? visible[0] : null;
  }

  function campaignOptions(campaigns, selected, placeholder) {
    const esc = (value) => window.esc(String(value ?? ''));
    return `<option value="">${placeholder}</option>${campaigns.map((campaign) =>
      `<option value="${esc(campaign.id)}" ${campaign.id === selected?.id ? 'selected' : ''}>${esc(campaign.plan?.title || 'Untitled campaign')}</option>`).join('')}`;
  }

  window.DeskV1CalendarSheet = { open, selectedCampaign, campaignOptions };
})();
