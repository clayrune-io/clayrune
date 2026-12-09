// One Ask control per screen, in the Desk's title bar. Overlay windows cover that
// bar, so they carry their own; items carry one that says what the talk is about.
(function () {
  const selector = '.desk-v1-agent-button';
  const headers = [
    '[data-modal-id="__desk"] > .modal-content > .modal-header',
    '.desk-v1-popup-content [data-modal-drag-handle]', '.desk-v1-pv-bar', '.desk-v1-chat [data-chat-chrome]',
  ].join(', ');
  const escape = (value) => window.esc(String(value ?? ''));

  function html({ surface, campaignId, pieceId, projectId, title, compact = false } = {}) {
    return `<button type="button" class="desk-v1-agent-button${compact ? ' is-compact' : ''}"
      aria-haspopup="dialog" aria-label="Ask the Desk agent"${surface ? ` data-ask-surface="${escape(surface)}"
      data-ask-campaign="${escape(campaignId)}" data-ask-piece="${escape(pieceId)}"
      data-ask-project="${escape(projectId)}" data-ask-title="${escape(title)}"` : ''}>
      <span class="desk-v1-agent-button-face" aria-hidden="true"></span><span class="desk-v1-agent-button-label">Ask the Desk agent</span>
    </button>`;
  }

  function mount(open, agentFor, signal) {
    function paint() {
      document.querySelectorAll(headers).forEach((header) => {
        // A sheet that marks itself data-no-ask is the person's alone to answer.
        if (header.querySelector(selector) || header.closest('[data-no-ask]')) return;
        const controls = header.matches('[data-chat-chrome]') ? header.firstElementChild
          : header.querySelector(':scope > .modal-window-controls, :scope > [data-cm-close], :scope > button:last-child');
        header.classList.add('desk-v1-ask-header');
        if (controls) controls.insertAdjacentHTML('beforebegin', html());
        else header.insertAdjacentHTML('beforeend', html());
      });
      document.querySelectorAll(selector).forEach((button) => {
        const { name, avatar } = agentFor(button.dataset.askProject);
        const label = name ? `Ask ${name}` : 'Ask the Desk agent';
        if (button.getAttribute('aria-label') !== label) {
          button.setAttribute('aria-label', label);
          button.querySelector('.desk-v1-agent-button-label').textContent = label;
        }
        if (button.dataset.avatar !== avatar) {
          button.dataset.avatar = avatar || '';
          button.querySelector('.desk-v1-agent-button-face').innerHTML = window.DeskV1Kit.agentFaceHTML(avatar, 18);
        }
        button.title = button.dataset.askTitle ? `${label} about ${button.dataset.askTitle}` : label;
      });
      document.querySelectorAll('[data-home-ask-suggestions]').forEach((button) => {
        const { name } = agentFor(button.dataset.suggestionAgentProject);
        const label = `Ask ${name || 'the Desk agent'} for suggestions`;
        if (button.textContent !== label) button.textContent = label;
      });
    }
    const observer = new MutationObserver((records) => {
      if (records.some((record) => [...record.addedNodes].some((node) => node.nodeType === 1 && (
        node.matches(headers + ', ' + selector) || node.querySelector(headers + ', ' + selector)
      )))) paint();
    });
    observer.observe(document.body, { childList: true, subtree: true });
    signal.addEventListener('abort', () => observer.disconnect(), { once: true });
    document.addEventListener('click', (event) => {
      const button = event.target.closest?.(selector);
      if (!button) return;
      event.preventDefault();
      event.stopPropagation();
      const { askSurface, askCampaign, askPiece, askProject, askTitle } = button.dataset;
      const context = askSurface ? {
        projectId: askProject || null, title: askTitle,
        place: { surface: askSurface, campaign_id: askCampaign || null, piece_id: askPiece || null },
      } : null;
      open(button, context);
    }, { signal, capture: true });
    paint();
    return paint;
  }

  window.DeskV1AgentButton = { html, mount };
})();
