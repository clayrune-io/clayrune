// The pane calls this for the human's selected profile. Passcode proof stays
// in the shared dashboard modal; list and revoke need no re-entry.
let activeDialog;

function sessionGrantButton() {
  return '<button type="button" data-session-grants style="font-size:10px;padding:0 5px;' +
    'border:1px solid #4a4a4a;border-radius:99px;background:transparent;color:#aaa;' +
    'cursor:pointer;flex:0 0 auto">Allow a chat</button>';
}

async function grantRequest(url, options) {
  const response = await fetch(url, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.message || body.error || 'Could not load chat access.');
  return body;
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

  async function refresh() {
    const data = await grantRequest(url);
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
          await grantRequest(url + '/' + encodeURIComponent(grant.agent_session_id), { method: 'DELETE' });
          await refresh();
          status.textContent = 'Access revoked.';
        } catch (error) {
          status.textContent = error.message;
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
    // A native modal sits above the dashboard's passcode window. Hide it
    // while the shared prompt is active and bring it back with the result.
    dialog.close();
    try {
      const result = await window.humanProofFetch(url, { method: 'POST', body }, {
        title: 'Allow a chat',
        description: `Allow ${label} to operate ${hosts.join(', ')} through "${profile}" for up to 4 hours.`,
      });
      if (result === null) return;
      if (!result.ok) throw new Error(result.body.message || result.body.error || 'Could not allow the chat.');
      hostsInput.value = '';
      await refresh();
      status.textContent = 'Chat access granted.';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      if (dialog.isConnected) dialog.showModal();
    }
  };
  const close = () => dialog.remove();
  dialog.querySelector('[data-close]').onclick = close;
  dialog.addEventListener('cancel', close);
  document.body.append(dialog);
  dialog.showModal();
  refresh().catch(error => { status.textContent = error.message; });
}

window.bpSessionGrantButton = sessionGrantButton;
window.bpSessionGrantEdit = openSessionGrants;
