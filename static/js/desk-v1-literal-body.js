// The text a person is approving, character for character, on a screen whose other
// views of it are formatted: the review screen's paragraphs drop `# ` marks and
// join lines, a platform preview may split or restyle them, and a video with only
// a Studio render has no preview at all. Those sit beside this, never instead of
// it. Never clamp or collapse this block: Approve counts on it being on screen.
// Window-bridged module, no `import` (ground rule 1).
(function () {
  const html = (text) => `<section class="dc-literal" data-literal-body>
    <h2 class="dc-literal-label">Exact text you are approving</h2>
    <div class="dc-literal-text" data-literal-text>${window.esc(String(text || ''))}</div>
  </section>`;

  // An edit in progress: what is shown is what the save will send.
  function set(root, text) {
    const node = root?.querySelector('[data-literal-text]');
    if (node) node.textContent = String(text || '');
  }

  window.DeskV1LiteralBody = { html, set };
})();
