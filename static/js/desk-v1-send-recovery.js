// An approved post that hit an obstacle (MC-1254): what is being done about it,
// or the one thing the person has to do, with the way to do it. The server writes
// the sentence (`version.recovery.line`); "Try now" is passcode gated.
(function () {
  const pending = new Set();
  const esc = (value) => window.esc(String(value ?? ''));
  const ACCOUNT = new Set(['account_not_ready', 'reconnect', 'post_permission', 'media_permission', 'post_consent', 'credential']);

  function linkHTML(version) {
    const code = version.recovery.code;
    if (code === 'vault_locked') return '<button type="button" class="desk-v1-conn-btn" data-recovery-unlock>Unlock vault</button>';
    if (code === 'x_billing') {
      return '<a href="https://console.x.com/" target="_blank" rel="noopener noreferrer">Open X billing</a>';
    }
    if (ACCOUNT.has(code)) {
      return `<button type="button" class="desk-v1-conn-btn" data-recovery-account="${esc(version.channelId)}">Open Connections</button>`;
    }
    return '';
  }

  // With the weekday when it is not today: a minimum gap can be up to 3 days.
  function clock(value) {
    const at = new Date(value);
    const day = at.toDateString() === new Date().toDateString() ? {} : { weekday: 'short' };
    return at.toLocaleString([], { ...day, hour: 'numeric', minute: '2-digit' });
  }

  function html(version) {
    const rec = version && version.recovery;
    if (!rec || !window.DeskV1Store.live()) return '';
    const next = rec.kind === 'retry' && rec.nextAt
      ? ` Next try ${esc(clock(rec.nextAt))}.` : '';
    return `<div class="desk-v1-review-notice${rec.kind === 'retry' ? '' : ' desk-v1-review-notice-held'}"
        data-send-recovery="${esc(rec.kind)}" data-recovery-version="${esc(version.id)}" role="status">
      <span data-recovery-line>${esc(rec.line)}${next}</span>
      ${linkHTML(version)}
      <button type="button" class="desk-v1-conn-btn" data-recovery-try>Try now</button>
      <span data-recovery-error role="alert"></span>
    </div>`;
  }

  // `adopt` takes the piece the server answered with and repaints.
  function bind(root, family, version, adopt) {
    const box = root?.querySelector(`[data-recovery-version="${CSS.escape(version.id)}"]`);
    if (!box) return;
    const unlock = box.querySelector('[data-recovery-unlock]');
    if (unlock) unlock.onclick = () => window.openVaultUnlock();
    const account = box.querySelector('[data-recovery-account]');
    if (account) account.onclick = () => window.deskV1Nav('connections', { account: account.dataset.recoveryAccount });
    const button = box.querySelector('[data-recovery-try]');
    const error = box.querySelector('[data-recovery-error]');
    const key = JSON.stringify([family.id, version.id]);
    button.onclick = async () => {
      if (pending.has(key)) return;
      pending.add(key);
      button.disabled = true;
      error.textContent = '';
      try {
        const url = `/api/desk/pieces/${encodeURIComponent(family.id)}/versions/${encodeURIComponent(version.id)}/try-now`;
        const res = await window.humanProofFetch(url, { method: 'POST', body: '{}' }, {
          title: 'Try now',
          description: 'Re-enter your dashboard passcode to send this approved post now.',
        });
        if (res === null) return;
        if (!res.ok) throw new Error(res.body?.message || res.body?.error || `HTTP ${res.status}`);
        adopt(res.body);
      } catch (e) {
        error.textContent = e.message || String(e);
      } finally {
        pending.delete(key);
        button.disabled = false;
      }
    };
  }

  window.DeskV1SendRecovery = { html, bind };
})();
