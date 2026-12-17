(function () {
  const pending = new Set();

  function html(version, channel, { checkLink = true } = {}) {
    if (!window.DeskV1Store.live() || version.state !== 'unknown_outcome' || version.receipt) return '';
    return `<details data-not-posted>
      <summary>Did not post</summary>
      <form>
        <p>Check the destination account for this post before releasing the spend hold.</p>
        ${checkLink ? window.DeskV1PublishingTasks.checkAccount(channel) : ''}
        <label>What did you check? <input name="reason" required maxlength="500"></label>
        <button type="submit" class="btn-secondary">Confirm and release</button>
        <p role="status"></p>
      </form>
    </details>`;
  }

  function recordHTML(version) {
    const record = version.notPosted;
    if (!record) return '';
    const esc = window.esc;
    return `<details data-not-posted-record><summary>Resolution details</summary>
      <p>Confirmed by ${esc(record.by === 'human' ? 'the dashboard operator' : record.by)}
        on <time datetime="${esc(record.at)}">${esc(new Date(record.at).toLocaleString())}</time>.</p>
      <p>${esc(record.reason)}</p>
    </details>`;
  }

  function bind(root, family, version, adopt) {
    const form = root?.querySelector('[data-not-posted] form');
    if (!form) return;
    const button = form.querySelector('button');
    const status = form.querySelector('[role="status"]');
    const key = JSON.stringify([family.id, version.id]);
    form.onsubmit = async (event) => {
      event.preventDefault();
      if (pending.has(key)) return;
      const reason = form.elements.reason.value.trim();
      if (!reason) { status.textContent = 'Enter what you checked.'; return; }
      pending.add(key);
      button.disabled = true;
      status.textContent = '';
      try {
        const url = `/api/desk/pieces/${encodeURIComponent(family.id)}/versions/${encodeURIComponent(version.id)}/not-posted`;
        const res = await window.humanProofFetch(url, { method: 'POST', body: JSON.stringify({ reason }) }, {
          title: 'Did not post',
          description: 'Re-enter your dashboard passcode to record that you checked the account and release the spend hold.',
        });
        if (res === null) return;
        if (!res.ok) throw new Error(res.body?.message || res.body?.error || `HTTP ${res.status}`);
        adopt(res.body);
      } catch (error) {
        status.textContent = error.message || String(error);
      } finally {
        pending.delete(key);
        button.disabled = false;
      }
    };
  }

  window.DeskV1NotPosted = { html, bind, recordHTML };
})();
