// MC-1151 P4b: the Agent listings summary and link in a campaign's channel overview.
// A manual checklist, not an account: it is never part of the campaign's plan.
(function () {
  const NS = window.DeskV1AgentChannel = window.DeskV1AgentChannel || {};
  const seen = new Map();   // campaign id -> the last summary line, so a repaint does not flash

  function summary(view) {
    if (!view.exists) return 'No checklist yet.';
    const r = view.readiness;
    return r.applicable ? `Listings started that apply: ${r.applicable}. Ready to copy: ${r.ready_to_copy}.` : 'No listing started yet.';
  }

  async function render(mount, camp) {
    if (!mount || !camp || !camp.projectId || !window.DeskV1Store.live()) return;
    mount.innerHTML = `<section class="desk-v1-al-entry" aria-label="Agent listings">
      <div>
        <div class="desk-v1-al-entry-title">Agent listings</div>
        <div class="desk-v1-al-dim">A checklist you work through by hand. It is not an account and nothing is posted.</div>
        <div class="desk-v1-al-dim" data-al-summary></div>
      </div>
      <button type="button" class="btn-secondary desk-v1-al-btn" data-al-open>Open agent listings</button>
    </section>`;
    const line = mount.querySelector('[data-al-summary]');
    line.textContent = seen.get(camp.id) || '';
    mount.querySelector('[data-al-open]').onclick = () => window.deskV1Nav('listings', { campaignId: camp.id });
    let text;
    try { text = summary(await window.DeskV1Store.api('GET', NS.base(camp.projectId, camp.id))); }
    catch (e) { text = 'Its status could not be read.'; }
    seen.set(camp.id, text);
    if (line.isConnected) line.textContent = text;
  }

  window.deskV1RenderAgentListingsEntry = render;
})();
