const esc = (value) => window.esc(String(value ?? ''));

export function mountFrame(body, params, draft, campaign) {
  let host = body;
  if (params.calendarHome) {
    body.innerHTML = '<div class="desk-v1-composer-background" inert></div><div class="desk-v1-composer-overlay"></div>';
    window.deskV1RenderCalendarHome(body.firstElementChild, { calendarHome: params.calendarHome });
    host = body.lastElementChild;
  }
  const campaignCrumb = campaign && !params.calendarHome ? `<span aria-hidden="true">›</span>
    <button type="button" data-composer-crumb="campaign">${esc(campaign.plan.title || 'Campaign')}</button>` : '';
  const crumb = params.calendarHome ? '‹ Calendar' : 'Desk';
  const heading = draft.fam?.title || 'New post';
  host.innerHTML = `<section class="desk-v1-composer" data-composer data-composer-family="${esc(draft.id)}"
      ${params.calendarHome ? 'role="dialog" aria-labelledby="desk-composer-heading"' : ''}>
    <div class="desk-v1-composer-top">
      <nav class="desk-v1-composer-breadcrumb" aria-label="Breadcrumb">
        <button type="button" data-composer-crumb="home">${crumb}</button>${campaignCrumb}
        <span aria-hidden="true">›</span><strong id="desk-composer-heading" aria-current="page">${esc(heading)}</strong>
      </nav>
      ${window.DeskV1AgentButton.html()}
      ${params.calendarHome ? '<button type="button" class="btn-secondary" data-composer-close aria-label="Close post">×</button>' : ''}
    </div>
    <div class="desk-v1-composer-content">
      <div class="desk-v1-composer-sheet" data-agent-text-section>
        <div data-composer-project-line></div><div data-composer-name></div>
        <h2>1. Accounts</h2><div data-composer-channels></div>
        <label for="desk-v1-composer-text">2. Text</label>
        <textarea id="desk-v1-composer-text" data-composer-text maxlength="100000" rows="5" placeholder="What would you like to share?" aria-describedby="desk-v1-composer-count" ${draft.locked ? 'readonly' : ''}>${esc(draft.text)}</textarea>
        <p data-composer-text-lock class="desk-v1-composer-hint" ${draft.locked ? '' : 'hidden'}>Sent posts and archived pieces cannot be edited here.</p>
        <p data-composer-text-approved class="desk-v1-composer-hint" hidden>This post is approved. If you save a change to the text, it goes back to To review.</p>
        <div id="desk-v1-composer-count" data-composer-count class="desk-v1-composer-hint"></div>
        <button type="button" class="btn-secondary" data-composer-reuse>Start from an existing post</button>
        <div data-composer-media-section></div>
        <div data-composer-campaign-section></div>
        <div data-composer-date></div>
        <button type="button" class="btn-secondary" data-composer-when aria-expanded="false">When</button>
        <div data-composer-schedule hidden></div>
      </div>
    </div>
    <footer class="desk-v1-composer-footer">
      <div class="desk-v1-composer-feedback">
        <p data-composer-guidance></p><p data-composer-campaign-note role="status"></p><p data-composer-status role="status"></p>
      </div>
      <div class="desk-v1-composer-actions">
        <button type="button" class="btn-secondary" data-composer-save>Save draft</button>
        <button type="button" class="btn-add" data-composer-review>Submit for review</button>
      </div>
    </footer>
  </section>`;
  if (params.calendarHome) body.scrollTop = 0; // The calendar can be scrolled when the overlay opens.
  const root = host.querySelector('[data-composer]');
  const back = () => {
    if (draft.busy || draft.mediaBusy) return;
    if (params.calendarHome && window.deskV1CanGoBack()) window.deskV1Back();
    else window.deskV1JumpTo('home');
  };
  root.querySelector('[data-composer-crumb="home"]').onclick = back;
  if (campaignCrumb) root.querySelector('[data-composer-crumb="campaign"]').onclick =
    () => window.deskV1JumpTo('campaign', { campaignId: campaign.id, projectId: campaign.projectId });
  if (params.calendarHome) {
    root.querySelector('[data-composer-close]').onclick = back;
    root.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && !event.defaultPrevented && !event.target.closest('dialog[open]')) {
        event.stopPropagation();
        back();
      }
    });
  }
  return root;
}
