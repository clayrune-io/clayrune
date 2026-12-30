// Claude account connections are managed by Claude; this group selects them per project.
const snapshots = new Map();
const stateLabels = {
  connected: 'Connected', needs_sign_in: 'Needs sign-in', checking: 'Checking connection',
  unavailable: 'Unavailable',
};

export function invalidateAccountConnectors(projectId) {
  snapshots.delete(projectId);
}

function inventory(projectId) {
  const saved = snapshots.get(projectId);
  if (saved && saved.expires > Date.now()) return saved.result;
  const entry = { expires: Infinity, result: null };
  entry.result = fetch(API_BASE + `/api/project/${encodeURIComponent(projectId)}/connectors`)
    .then(async (response) => {
      if (!response.ok) throw new Error('Could not load Claude account connectors.');
      const data = await response.json();
      entry.expires = Date.now() + (data.catalogue_state === 'loading' ? 0 : 15000);
      return data;
    }).catch((error) => {
      entry.expires = 0;
      throw error;
    });
  snapshots.set(projectId, entry);
  return entry.result;
}

function element(tag, text, attributes = {}) {
  const node = document.createElement(tag);
  node.textContent = text;
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

export function showAccountConnectors(container, projectId, search) {
  const group = element('section', '', { 'aria-label': 'From your Claude account', class: 'mcp-row' });
  group.style.cssText = 'padding:10px 12px; border-top:1px solid var(--border); display:grid; gap:6px';
  group.append(element('strong', 'From your Claude account'));
  const description = element('div', 'Manage connections in Claude’s connector settings.');
  description.style.cssText = 'font-size:11px; color:var(--text-mute)';
  group.append(description);
  const status = element('div', '', { role: 'status' });
  const list = element('div', '');
  group.append(status, list);
  container.append(group);

  if (!projectId) {
    status.textContent = 'Choose a project to view its account connectors.';
    return;
  }

  async function render(retries = 0) {
    try {
      const data = await inventory(projectId);
      if (!group.isConnected) return;
      if (data.catalogue_state === 'loading' && retries < 8) {
        status.textContent = 'Checking Claude account connectors…';
        setTimeout(() => { if (group.isConnected) render(retries + 1); }, 1500);
        return;
      }
      if (data.catalogue_state !== 'ready') {
        status.textContent = 'Claude account connectors are temporarily unavailable.';
        return;
      }
      const connectors = data.connectors.filter(row => row.source === 'claude_account'
        && row.name.toLowerCase().includes(search));
      status.textContent = connectors.length ? '' : 'No Claude account connectors found.';
      list.replaceChildren();
      for (const row of connectors) {
        const name = row.name.replace(/^claude\.ai /, '');
        const line = element('div', '', { class: 'mcp-account-connector' });
        line.style.cssText = 'display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px; padding:6px 0';
        const label = element('span', name);
        label.style.overflowWrap = 'anywhere';
        const control = element('label', stateLabels[row.state] || stateLabels.unavailable);
        control.style.cssText = 'display:flex; align-items:center; gap:8px; font-size:11px; color:var(--text-mute)';
        const toggle = element('input', '', { type: 'checkbox', role: 'switch', 'aria-label': name });
        toggle.checked = row.enabled;
        toggle.disabled = !row.configurable;
        if (toggle.disabled) toggle.title = 'Inherited from the project’s MCP configuration';
        toggle.addEventListener('change', async () => {
          toggle.disabled = true;
          status.textContent = '';
          try {
            const response = await fetch(API_BASE + `/api/project/${encodeURIComponent(projectId)}/claude-account-connectors`, {
              method: 'PUT', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ name: row.name, enabled: toggle.checked }),
            });
            if (!response.ok) throw new Error('Could not save the connector setting.');
            invalidateAccountConnectors(projectId);
            row.enabled = toggle.checked;
          } catch (error) {
            toggle.checked = row.enabled;
            status.textContent = error.message;
          } finally {
            toggle.disabled = false;
          }
        });
        control.append(toggle);
        line.append(label, control);
        list.append(line);
      }
    } catch (error) {
      status.textContent = error.message;
    }
  }

  status.textContent = 'Checking Claude account connectors…';
  render();
}
