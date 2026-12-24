// How posts get out of one account, and what is left to set up (docs/desk_v1/FIRE_AND_FORGET_PLAN.md unit 1).
//
// The server decides (`account.posting`, mc/desk_posting_route.py); this module only says it in plain words, on a
// Connections tile, on the account's detail and on Connect's Result screen. Each button opens a step that already
// exists and keeps that step's own passcode: nothing here grants, saves or checks anything by itself.
// Window-bridged module, no `import` (ground rule 1).
(function () {
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const MODES = Object.freeze({
    automatic: 'Posts go out by themselves',
    post_it: 'You press Post it when it is time',
    read_only: 'Clayrune only reads this account',
  });
  const FIXES = Object.freeze({
    signin: 'Sign in', browser_signin: 'Sign in', setup: 'Open setup', permissions: 'Open Permissions',
    unlock: 'Unlock', secrets: 'Open Secrets', post_by_hand: 'Post by hand',
  });

  const route = (ch) => (ch && ch.posting && MODES[ch.posting.mode] ? ch.posting : null);
  const blockers = (ch) => route(ch)?.blockers || [];
  const blocked = (ch) => blockers(ch).length > 0;

  // The one line a tile has room for.
  function tileNote(ch) {
    const p = route(ch);
    if (!p) return '';
    const left = blockers(ch);
    if (!left.length) return MODES[p.mode];
    return left.length > 1 ? `${left[0].text} (+${left.length - 1} more)` : left[0].text;
  }

  function html(ch, { ready = false } = {}) {
    const p = route(ch);
    if (!p) return '';
    const left = blockers(ch);
    const body = left.length
      ? left.map((b) => `<div class="desk-v1-posting-left" data-posting-blocker="${esc(b.code)}">
          <span>${esc(b.text)}</span>
          ${FIXES[b.fix] ? `<button type="button" class="desk-v1-conn-btn desk-v1-conn-btn-inline" data-posting-fix="${esc(b.fix)}">${FIXES[b.fix]}</button>` : ''}
        </div>`).join('')
      : `<p class="desk-v1-posting-mode">${ready && p.mode !== 'read_only' ? '<strong data-posting-ready>Ready.</strong> ' : ''}${MODES[p.mode]}</p>`;
    return `<section class="desk-v1-posting" data-posting="${esc(p.mode)}" data-posting-left="${left.length}">
        <h3>Posting</h3>${body}</section>`;
  }

  const _card = (id) => document.querySelector(`[data-conn-account="${CSS.escape(id)}"]`);

  // Shows the account's own card first: every step below starts from it.
  function open(ch, fix, repaint) {
    if (fix === 'unlock') { window.openVaultUnlock?.(); return; }
    if (fix === 'secrets') { window.openSecretsVault?.(); return; }
    window.DeskV1ConnectWizard?.close();
    window.DeskV1ConnTiles.select(ch.id);
    repaint();
    const card = _card(ch.id);
    if (fix === 'post_by_hand') { card?.querySelector('[data-linkedin-hand-enable]')?.click(); return; }
    if (fix === 'browser_signin') {
      const profile = ch.browser_setup?.refs?.browser_profile || ch.browser_profile;
      window.DeskV1AccountSignin?.start(ch, 'browser', profile, card, repaint);
      return;
    }
    if (fix === 'signin' && card?.querySelector('[data-as-row="api"]')) {
      window.DeskV1AccountSignin?.start(ch, 'api', '', card, repaint);
      return;
    }
    window.DeskV1ConnectionStatus?.reopen({ kind: 'account', id: ch.id, record: ch, step: fix === 'permissions' ? 'permissions' : 'setup' }, repaint);
  }

  function bind(root, ch, repaint) {
    root?.querySelectorAll('[data-posting-fix]').forEach((b) => b.addEventListener('click', () => open(ch, b.dataset.postingFix, repaint)));
  }

  // ── Connect's Result screen: the account was written a moment ago, so it is read back once from the server ──
  const _fresh = new Map();      // account id -> { account }
  function forget(id) { _fresh.delete(id); }
  function _load(id, repaint) {
    if (_fresh.has(id)) return _fresh.get(id).account;
    const entry = { account: null };
    _fresh.set(id, entry);
    window.DeskV1Store.api('GET', '/api/desk/accounts')
      .then((rows) => { entry.account = (Array.isArray(rows) ? rows : []).find((a) => a.id === id) || null; })
      .catch((e) => { console.warn('[posting-route] ' + (e && e.message || e)); })
      .then(() => { if (entry.account && _fresh.get(id) === entry) repaint(); });
    return null;
  }
  function resultHTML(id, repaint) {
    if (!id || !window.DeskV1Store?.live()) return '';
    return html(_load(id, repaint), { ready: true });
  }
  function bindResult(root, id, repaint) {
    const account = _fresh.get(id)?.account;
    if (account) bind(root, account, repaint);
  }

  window.DeskV1PostingRoute = Object.freeze({ blocked, tileNote, html, bind, resultHTML, bindResult, forget, MODES, FIXES });
})();
