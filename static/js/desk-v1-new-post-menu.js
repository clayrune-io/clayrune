(function () {
  const sheet = window.DeskV1CalendarSheet;
  const kinds = ['Post', 'Article', 'Video', 'Image'];

  function open(trigger, workspace, state, repaint) {
    const day = trigger.dataset.homeNewPost;
    const campaign = sheet.selectedCampaign(workspace, state);
    const label = day ? 'Add to this day' : 'New post';
    const date = day ? `<p><time datetime="${window.esc(day)}">${window.esc(day)}</time></p>` : '';
    const held = day && workspace.campaigns.length ? '<button type="button" data-hold-time>Hold a time</button>' : '';
    const projects = workspace.projects.map((project) => new Option(project.name, project.id).outerHTML);
    const dialog = sheet.open(trigger, 'new-post', label, `<form>${date}
      <label>Campaign <select name="campaign">${sheet.campaignOptions(workspace.campaigns, campaign, 'No campaign')}</select></label>
      <label>Project <select name="project"><option value="">Choose a project</option>${projects.join('')}</select></label>
      <div class="dc-kind-options">${kinds.map((kind) =>
        `<button type="button" data-new-kind="${kind.toLowerCase()}">${day && kind === 'Post' ? 'New post' : kind}</button>`).join('')}${held}</div>
      <p role="status" hidden></p>
    </form>`);
    const form = dialog.querySelector('form');
    const project = form.elements.project;
    const selectedCampaign = () => workspace.campaigns.find((item) => item.id === form.elements.campaign.value);
    project.value = campaign?.projectId || window.DeskV1AgentBar?.projectId()
      || (workspace.projects.length === 1 ? workspace.projects[0].id : '');
    const syncProject = () => {
      const selected = selectedCampaign();
      if (selected) project.value = selected.projectId;
      project.disabled = !!selected;
      project.parentElement.hidden = !!selected || workspace.projects.length < 2;
    };
    form.elements.campaign.onchange = syncProject;
    syncProject();
    dialog.querySelector('[data-hold-time]')?.addEventListener('click', () => {
      dialog.close();
      window.DeskV1HoldTime.open(trigger, day, workspace, state, repaint, selectedCampaign());
    });
    dialog.querySelectorAll('[data-new-kind]').forEach((button) => button.onclick = () => {
      const selected = selectedCampaign();
      const options = { calendarHome: state, day, projectId: project.value };
      const kind = button.dataset.newKind;
      if (kind !== 'post' && !options.projectId && !selected) {
        const status = dialog.querySelector('[role="status"]');
        status.textContent = 'Choose a project for this draft.';
        status.hidden = false;
        project.focus();
        return;
      }
      dialog.close();
      if (kind === 'post') window.DeskV1Composer.open(selected, null, options);
      else window.DeskV1CalendarIntake.open(kind, selected, options);
    });
  }

  window.DeskV1NewPostMenu = { open };
})();
