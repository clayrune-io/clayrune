const defaults = {
  checkin_enabled: false, checkin_interval_minutes: 180, checkin_start_hour: 8,
  checkin_end_hour: 20, checkin_channel: 'both', checkin_email_limit: 3,
};

export function checkinSettingsMarkup(project) {
  const settings = {...defaults, ...project};
  const number = (label, key, min, max) => `
    <label>${label}
      <input class="path-input" name="${key}" type="number" min="${min}" max="${max}"
        value="${Number(settings[key])}" style="width:62px">
    </label>`;
  return `
    <fieldset id="pfd-lead-checkin" class="settings-row"
      style="flex-direction:column;align-items:stretch;gap:8px;border:0;margin:0;min-width:0">
      <label class="settings-label">
        <input name="checkin_enabled" type="checkbox" ${settings.checkin_enabled ? 'checked' : ''}>
        Lead check-ins
      </label>
      <div class="settings-hint" data-checkin-help aria-live="polite"></div>
      <div data-checkin-fields style="display:flex;gap:8px 12px;flex-wrap:wrap;align-items:center">
        ${number('Every (minutes)', 'checkin_interval_minutes', 30, 720)}
        ${number('From local hour', 'checkin_start_hour', 0, 23)}
        ${number('Until local hour', 'checkin_end_hour', 1, 24)}
        <label>Follow-up
          <select class="path-input" name="checkin_channel">
            <option value="both" ${settings.checkin_channel === 'both' ? 'selected' : ''}>Chat, then email</option>
            <option value="chat" ${settings.checkin_channel === 'chat' ? 'selected' : ''}>Chat</option>
            <option value="email" ${settings.checkin_channel === 'email' ? 'selected' : ''}>Email</option>
          </select>
        </label>
        ${number('Emails per day', 'checkin_email_limit', 0, 24)}
      </div>
    </fieldset>`;
}

export function bindCheckinSettings(project, box) {
  const root = box.querySelector('#pfd-lead-checkin');
  const character = box.querySelector('#pfd-character');
  const help = root.querySelector('[data-checkin-help]');
  const enabled = root.querySelector('[name=checkin_enabled]');
  const channel = root.querySelector('[name=checkin_channel]');
  const updateFields = () => {
    root.querySelector('[data-checkin-fields]').style.display = enabled.checked ? 'flex' : 'none';
    root.querySelector('[name=checkin_email_limit]').disabled = channel.value === 'chat';
  };
  const updateSupport = async () => {
    const selected = character.value;
    enabled.disabled = !enabled.checked;
    help.textContent = 'Checking availability…';
    try {
      const response = await fetch(API_BASE + `/api/project/${encodeURIComponent(project.id)}/lead-checkin?character=${encodeURIComponent(selected)}`);
      if (!response.ok) throw new Error('Could not check availability');
      const result = await response.json();
      if (!root.isConnected || character.value !== selected) return;
      enabled.disabled = Boolean(result.checkin_reason && !enabled.checked);
      for (const option of channel.options) {
        option.disabled = option.value !== 'chat' &&
          (result.mail_supported === false || (option.value === 'email' && Boolean(result.email_reason)));
      }
      if (result.mail_supported === false && channel.selectedOptions[0]?.disabled) {
        channel.value = 'chat';
      }
      help.textContent = result.checkin_reason || result.email_reason ||
        'Your project lead follows up in its existing conversation when it needs you.';
      updateFields();
    } catch (error) {
      if (root.isConnected && character.value === selected) help.textContent = error.message;
    }
  };
  enabled.addEventListener('change', updateFields);
  channel.addEventListener('change', updateFields);
  character.addEventListener('change', updateSupport);
  updateFields();
  updateSupport();
}

export function checkinChanges(project) {
  const root = document.getElementById('pfd-lead-checkin');
  if (!root) return {};
  const fields = root.querySelectorAll('[name^=checkin_]');
  const changes = {};
  const enabled = root.querySelector('[name=checkin_enabled]').checked;
  for (const field of fields) {
    if (field.type === 'checkbox') {
      if (field.checked !== (project[field.name] ?? defaults[field.name])) changes[field.name] = field.checked;
      continue;
    }
    if (!enabled) continue;
    if (field.type === 'number' && (!field.value || !field.checkValidity())) {
      field.reportValidity();
      return null;
    }
    const value = field.type === 'number' ? field.valueAsNumber : field.value;
    if (value !== (project[field.name] ?? defaults[field.name])) changes[field.name] = value;
  }
  return changes;
}

export function noteLeadChatOpened(projectId, sessionId, timestamps) {
  if (document.visibilityState !== 'visible') return;
  const project = allProjects.find(p => p.id === projectId);
  const renderedThrough = timestamps?.findLast(Boolean);
  if (!project?.checkin_enabled || !renderedThrough) return;
  fetch(API_BASE + `/api/project/${encodeURIComponent(projectId)}/lead-checkin/viewed`, {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({session_id: sessionId, rendered_through: renderedThrough}),
  }).catch(() => {}); // Another explicit open or human send provides independent evidence.
}
