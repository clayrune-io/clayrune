const lastKey = 'desk-v1-last-post-project';
const projects = () => window.DeskV1Store.state().projects;

export function defaultProject(campaign, family, projectId) {
  if (family?.projectId) return family.projectId;
  if (campaign?.projectId) return campaign.projectId;
  if (projectId) return projectId;
  if (projects().length === 1) return projects()[0].id;
  let last;
  try { last = localStorage.getItem(lastKey); } catch { /* Storage may be disabled. */ }
  const preferred = window.DeskV1AgentBar?.projectId();
  return [preferred, last].find((id) => projects().some((project) => project.id === id)) || null;
}

export function rememberProject(id) {
  try { localStorage.setItem(lastKey, id); } catch { /* Storage may be disabled. */ }
}

export function mountProject(host, draft, change) {
  const text = document.createElement('span');
  const menu = document.createElement('details');
  const trigger = document.createElement('summary');
  trigger.className = 'btn-secondary';
  trigger.dataset.composerProjectChange = '';
  const picker = document.createElement('div');
  picker.dataset.composerProject = '';
  for (const { name, id } of projects()) {
    const option = document.createElement('button');
    option.type = 'button';
    option.dataset.composerProjectChoice = id;
    option.textContent = name;
    option.onclick = () => {
      menu.open = false;
      change(id);
      trigger.focus({ preventScroll: true });
    };
    picker.append(option);
  }
  menu.append(trigger, picker);
  host.append(text, menu);
  menu.onkeydown = (event) => {
    if (event.key === 'Escape' && menu.open) {
      event.stopPropagation();
      menu.open = false;
      trigger.focus({ preventScroll: true });
    }
  };
  menu.addEventListener('focusout', (event) => { if (!menu.contains(event.relatedTarget)) menu.open = false; });
  return () => {
    text.textContent = draft.projectId ? 'For: ' + (projects().find((p) => p.id === draft.projectId)?.name || draft.projectId) : '';
    trigger.textContent = draft.projectId ? 'Change' : 'Choose a project';
    menu.hidden = !!draft.fam;
    const busy = draft.busy || draft.mediaBusy || !projects().length;
    trigger.setAttribute('aria-disabled', String(!!busy));
    trigger.onclick = (event) => { if (busy) event.preventDefault(); };
    if (menu.hidden || busy) menu.open = false;
    for (const option of picker.children) {
      option.setAttribute('aria-pressed', String(option.dataset.composerProjectChoice === draft.projectId));
    }
  };
}
