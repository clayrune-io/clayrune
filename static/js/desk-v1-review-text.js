// Desk v1 Review: a post with no text yet. The server refuses to approve or publish
// one, so the screen says so before the click and gives a place to write it: a plain
// text box on the review itself, in Review and in Edit text alike (Edit text can only
// offer paragraphs that exist, so an empty post had nothing to type into).
// desk-v1-review.js owns saving: this file draws the box and hands over what is typed.
// Window-bridged module, no `import` (ground rule 1).
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const KEY = 'p-empty'; // the box's slot in the review's edit values
  const REASON = 'Write the post text first';
  const empty = (text) => !String(text || '').trim();
  const nameOf = (channel) => channel?.label || channel?.identity || 'this account';
  // The composer writes posts and videos; an article has its own writer.
  const inComposer = (family) => ['post', 'video'].includes(family.kind);

  function html(family, channel, value) {
    const agent = window.DeskV1AgentBar?.agentName(family.projectId) || 'your agent';
    return `<section class="desk-v1-review-notext" data-review-notext>
      <label for="desk-v1-review-notext-input"><strong>This post has no text for ${esc(nameOf(channel))} yet.</strong>
        <span>Write it here. It saves as you type and goes to this account only.</span></label>
      <textarea id="desk-v1-review-notext-input" rows="5" data-review-notext-input placeholder="Write the post…">${esc(value)}</textarea>
      ${inComposer(family) ? `<button type="button" class="btn-secondary" data-review-notext-ask>Write it with ${esc(agent)}</button>` : ''}
    </section>`;
  }

  // The preview beside the box shows what is being written, without redrawing its film.
  function preview(root, text) {
    const copy = root.querySelector('[data-review-film] :is(.desk-v1-pv-none, .desk-v1-pv-copy)');
    if (!copy) return;
    copy.className = empty(text) ? 'desk-v1-pv-none' : 'desk-v1-pv-copy';
    copy.textContent = empty(text) ? 'No copy written yet.' : text;
  }

  function bind(root, family, version, onInput) {
    const input = root.querySelector('[data-review-notext-input]');
    if (!input) return;
    input.oninput = () => { onInput(input.value); preview(root, input.value); };
    const ask = root.querySelector('[data-review-notext-ask]');
    // The composer opens on this account, where the agent's text lands in the field.
    if (ask) ask.onclick = () => {
      const campaign = window.DeskV1Store.state().campaigns.find((row) => row.id === family.campaignId);
      window.DeskV1Composer.open(campaign, family, { versionId: version.id });
    };
  }

  const focus = (root) => root.querySelector('[data-review-notext-input]')?.focus();

  window.DeskV1ReviewText = { KEY, REASON, empty, html, bind, focus };
})();
