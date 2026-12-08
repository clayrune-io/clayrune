// "+ New campaign": one small sheet that makes a campaign as a label for posts.
// Name, colour, optional dates, project. Nothing is approved, limited or
// scheduled; the brief, goal, accounts and limits are edited later from the
// campaign drawer. Nothing exists until Create, so closing leaves nothing behind.
import { defaultProject } from './desk-v1-composer-project.js';

(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const workspace = () => window.DeskV1Store.state();
  const palette = () => window.DeskV1CampaignPalette;
  let dialog = null;
  let observer = null;

  // The record a new label is. The calendar tells these ids apart so that
  // adding one never shifts the derived colour of an older campaign.
  function record({ name, color, projectId, starts, ends }) {
    const plan = {
      title: name, brief: '', audience: '',
      goal: { outcome: '', target: null, deadline: null, tracked: false },
      accounts: [], angle: '', samples: [],
      cadence: { per_week: null }, end: { date: ends || null, post_cap: null },
      replies: 'drafts', paid: false,
      generation: 'No video generation planned for this campaign',
    };
    // Not `term`: Start opens the term, and a half-made one would stop it.
    if (starts) plan.start = { date: starts };
    return {
      id: 'camp-label-' + Date.now() + '-' + Math.random().toString(36).slice(2, 6),
      state: 'draft', projectId: projectId || null, color: color || undefined, subject: null,
      goal: { current: 0 }, rules: {}, map: { stop: 'how', done: [] }, plan,
    };
  }

  function close() {
    if (!dialog) return;
    observer.disconnect();
    dialog.close();
    dialog.remove();
    dialog = null;
  }

  function formHTML(color, projectId) {
    const projects = workspace().projects || [];
    return `<header class="dc-sheet-head" data-modal-drag-handle>
        <h2 id="dc-sheet-title">New campaign</h2>
        <button type="button" class="btn-secondary" data-cs-close aria-label="Close new campaign">×</button>
      </header>
      <form novalidate data-cs-form>
        <label class="dc-sheet-field"><span>1. Name</span>
          <input type="text" data-cs-name maxlength="80" autocomplete="off" aria-required="true"></label>
        <div class="dc-sheet-field"><span>2. Colour: <strong data-cs-colour>${esc(palette().label(color))}</strong></span>
          ${palette().pickerHTML(color)}</div>
        <div class="dc-sheet-dates">
          <label class="dc-sheet-field"><span>3. Starts <small>optional</small></span><input type="date" data-cs-starts></label>
          <label class="dc-sheet-field"><span>Ends <small>optional</small></span><input type="date" data-cs-ends></label>
        </div>
        <label class="dc-sheet-field"><span>4. Project</span>
          <select data-cs-project>${projectId ? '' : '<option value="">Pick a project</option>'}${projects.map((project) =>
            `<option value="${esc(project.id)}" ${project.id === projectId ? 'selected' : ''}>${esc(project.name)}</option>`).join('')}</select></label>
        <p class="dc-sheet-note">A campaign is a label for your posts. Creating one approves and schedules nothing.</p>
        <p class="dc-sheet-error" role="alert" data-cs-error></p>
        <footer>
          <button type="button" class="btn-secondary" data-cs-cancel>Cancel</button>
          <button type="submit" class="btn-add" data-cs-create>Create campaign</button>
        </footer>
      </form>`;
  }

  // `host` is the page that asked: the sheet closes if that page goes away.
  // `created(campaign)` redraws it once the campaign is saved.
  function open({ host, projectId, created } = {}) {
    close();
    const opener = document.activeElement;
    const state = { color: palette().nextUnused(workspace().campaigns || []), busy: false };
    dialog = document.createElement('dialog');
    dialog.className = 'dc-sheet';
    dialog.dataset.campaignSheet = '';
    dialog.setAttribute('aria-labelledby', 'dc-sheet-title');
    const content = document.createElement('div');
    content.innerHTML = formHTML(state.color, defaultProject(null, null, projectId));
    dialog.append(content);
    document.getElementById('modal-layer').append(dialog);
    window.DeskV1Window.attach('new-campaign', content, dialog);
    const field = (name) => content.querySelector(`[data-cs-${name}]`);
    const dismiss = () => {
      if (state.busy) return;
      close();
      if (opener?.isConnected) opener.focus({ preventScroll: true });
    };
    field('close').onclick = dismiss;
    field('cancel').onclick = dismiss;
    dialog.addEventListener('cancel', (event) => { event.preventDefault(); dismiss(); });
    dialog.addEventListener('keydown', (event) => event.stopPropagation());
    observer = new MutationObserver(() => { if (host && !host.isConnected) close(); });
    observer.observe(document.body, { childList: true, subtree: true });
    palette().bindPicker(content, (color) => {
      state.color = color;
      field('colour').textContent = palette().label(color);
    });
    const refuse = (message, input) => {
      field('error').textContent = message;
      input?.focus();
    };
    field('form').onsubmit = async (event) => {
      event.preventDefault();
      if (state.busy) return;
      const name = field('name').value.trim();
      const projects = workspace().projects || [];
      const [starts, ends] = [field('starts').value, field('ends').value];
      if (!name) return refuse('Give the campaign a name.', field('name'));
      if (starts && ends && ends < starts) return refuse('Ends is before Starts.', field('ends'));
      if (!field('project').value && projects.length) return refuse('Pick a project.', field('project'));
      const campaign = record({ name, color: state.color, projectId: field('project').value, starts, ends });
      const redraw = () => { if (created) created(campaign); else window.deskV1Render(); };
      state.busy = true;
      field('create').disabled = true;
      field('error').textContent = '';
      const result = await window.deskV1SaveNewDraft(campaign, {
        label: `Created campaign “${name}”`,
        // A refusal changed nothing on screen, and redrawing the page under an
        // open sheet would close it. Only Undo, with the sheet gone, redraws.
        repaint: () => { if (!dialog) window.deskV1Render(); },
      });
      state.busy = false;
      if (!result.ok) {
        // Keep what was typed: the person can fix it and press Create again.
        if (dialog) { field('create').disabled = false; refuse('Not saved: ' + result.error); }
        return;
      }
      close();
      redraw();
    };
    dialog.showModal();
    field('name').focus();
  }

  window.DeskV1CampaignSheet = { open, close, record };
})();
