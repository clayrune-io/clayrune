// The pane calls this for the human's selected profile. Passcode proof stays
// in the shared dashboard modal.
let activeDialog;

function sessionGrantButton() {
  return '<button type="button" data-session-grants style="font-size:10px;padding:0 5px;' +
    'border:1px solid #4a4a4a;border-radius:99px;background:transparent;color:#aaa;' +
    'cursor:pointer;flex:0 0 auto">Allow a chat</button>';
}

function openSessionGrants(profile) {
  activeDialog?.remove();
  const url = (window.API_BASE || '') + '/api/browser/profiles/' + encodeURIComponent(profile) + '/session-grants';
  const dialog = document.createElement('dialog');
  activeDialog = dialog;
  dialog.setAttribute('aria-labelledby', 'browser-session-grants-title');
  dialog.style.cssText = 'width:min(26rem,calc(100% - 32px));max-height:85dvh;' +
    'border:1px solid #555;border-radius:10px;padding:16px;color:#eee;background:#242424;color-scheme:dark';
  dialog.innerHTML = `
    <h3 id="browser-session-grants-title" style="margin:0 0 12px">Allow a chat</h3>
    <form style="display:grid;gap:8px">
      <label for="browser-grant-chat">Manual chat</label>
      <select id="browser-grant-chat" required></select>
      <label for="browser-grant-hosts">IP addresses, separated by commas</label>
      <input id="browser-grant-hosts" type="text" placeholder="192.168.1.1" maxlength="2200"
        autocomplete="off" autocapitalize="off" spellcheck="false" required>
      <div><button type="submit" class="btn-add" disabled>Allow</button></div>
    </form>
    <p role="status" aria-live="polite"></p>
    <ul aria-label="Live grants" style="padding-left:18px"></ul>
    <button type="button" data-close>Close</button>`;
  const form = dialog.querySelector('form');
  const chats = dialog.querySelector('select');
  const hostsInput = dialog.querySelector('input');
  const approve = dialog.querySelector('[type="submit"]');
  const status = dialog.querySelector('[role="status"]');
  const list = dialog.querySelector('ul');
  let data = { chats: [], grants: [] };

  async function prove(endpoint, options, description) {
    // The shared passcode modal needs focus above the native grant dialog.
    const reopen = dialog.open;
    if (reopen) dialog.close();
    try {
      const result = await window.humanProofFetch(endpoint, options, { title: 'Allow a chat', description });
      if (result === null || !dialog.isConnected) return null;
      if (!result.ok) throw new Error(result.body.message || result.body.error || 'Could not update chat access.');
      return result.body;
    } finally {
      if (reopen && dialog.isConnected) dialog.showModal();
    }
  }

  function render() {
    const selected = chats.value;
    const labels = new Map(data.chats.map(chat => [chat.agent_session_id,
      `${chat.name}${chat.incognito ? ' (Incognito)' : ''} · ${chat.project_id} · ${chat.agent_session_id}`]));
    chats.replaceChildren(new Option(labels.size ? 'Choose a chat' : 'No manual chats available', ''));
    for (const [sid, label] of labels) chats.add(new Option(label, sid));
    chats.value = labels.has(selected) ? selected : '';
    approve.disabled = labels.size === 0;
    list.replaceChildren();
    for (const grant of data.grants) {
      const row = document.createElement('li');
      const label = labels.get(grant.agent_session_id) || grant.agent_session_id;
      const until = new Date(grant.expires_at * 1000).toLocaleTimeString();
      row.textContent = `${label} · ${grant.hosts.join(', ')} · until ${until} `;
      const revoke = document.createElement('button');
      revoke.type = 'button';
      revoke.textContent = 'Revoke';
      revoke.setAttribute('aria-label', 'Revoke access for ' + label);
      revoke.onclick = async () => {
        status.textContent = '';
        revoke.disabled = true;
        try {
          const result = await prove(url + '/' + encodeURIComponent(grant.agent_session_id), { method: 'DELETE' },
            `Revoke access for ${label} through "${profile}".`);
          if (!result) return;
          data.grants = data.grants.filter(item => item.agent_session_id !== grant.agent_session_id);
          render();
          status.textContent = 'Access revoked.';
        } catch (error) {
          status.textContent = error.message;
        } finally {
          revoke.disabled = false;
        }
      };
      row.append(revoke);
      list.append(row);
    }
  }

  form.onsubmit = async event => {
    event.preventDefault();
    status.textContent = '';
    const hosts = hostsInput.value.split(',').map(value => value.trim()).filter(Boolean);
    if (!hosts.length) { status.textContent = 'Enter an IP address.'; return; }
    const body = JSON.stringify({ agent_session_id: chats.value, hosts });
    const label = chats.selectedOptions[0].textContent;
    try {
      const result = await prove(url, { method: 'POST', body },
        `Allow ${label} to operate ${hosts.join(', ')} through "${profile}" for up to 4 hours.`);
      if (!result) return;
      hostsInput.value = '';
      data.grants = data.grants.filter(item => item.agent_session_id !== result.grant.agent_session_id);
      data.grants.push(result.grant);
      render();
      status.textContent = 'Chat access granted.';
    } catch (error) {
      status.textContent = error.message;
    }
  };
  const close = () => dialog.remove();
  dialog.querySelector('[data-close]').onclick = close;
  dialog.addEventListener('cancel', close);
  document.body.append(dialog);
  prove(url + '/list', { method: 'POST' }, `View manual chats and live grants for "${profile}".`)
    .then(result => {
      if (!result) { close(); return; }
      data = result;
      render();
      dialog.showModal();
    })
    .catch(error => {
      if (!dialog.isConnected) return;
      status.textContent = error.message;
      dialog.showModal();
    });
}

window.bpSessionGrantButton = sessionGrantButton;
window.bpSessionGrantEdit = openSessionGrants;
