// The persistent shell row. Chat is owned by B1 and the agent choice by DeskV1Store.
(function () {
  const store = () => window.DeskV1Store;
  const kit = () => window.DeskV1Kit;
  const labels = {
    home: 'Desk', calendar: 'Calendar', campaign: 'Campaign', composer: 'Post composer',
    piece: 'Piece', studio: 'Studio', storyboard: 'Storyboard', article: 'Article',
    connections: 'Connections', library: 'Material library',
  };
  const library = '.desk-fe-overlay, .desk-v1-lp-overlay, .desk-v1-lv-overlay';
  let current;

  function placeFor(stack) {
    const { route, params } = stack.at(-1);
    const { campaigns, families } = store().state();
    const articleScreen = route === 'studio-create' && window.DeskV1StudioArticle?.handles(params);
    const article = articleScreen && window.DeskV1StudioArticle.find(params.itemId);
    const campaignId = params.campaignId || article?.campaignId || null;
    const familyId = params.familyId || article?.pieceId;
    const piece = familyId || params.versionId ? families.find((row) =>
      familyId ? row.id === familyId : row.campaignId === campaignId && row.versions?.some((v) => v.id === params.versionId)) : null;
    const campaign = campaigns.find((row) => row.id === (campaignId || piece?.campaignId));
    let surface = route;
    if (route === 'campaign' && ['when', 'calendar'].includes(params.panel)) surface = 'calendar';
    if (route === 'studio-create') surface = articleScreen ? 'article' : 'studio';
    if (route === 'video') surface = 'storyboard';
    if (route === 'review' || (route === 'engagement' && campaign)) surface = 'campaign';
    if (!labels[surface]) surface = 'home';
    return {
      projectId: campaign?.projectId || piece?.projectId || params.projectId || article?.projectId || null,
      place: {
        surface,
        campaign_id: ['home', 'connections', 'library'].includes(surface) ? null : campaign?.id || null,
        piece_id: ['home', 'calendar', 'connections', 'library'].includes(surface) ? null : piece?.id || null,
      },
    };
  }

  function placeLabel(place) {
    const { campaigns, families } = store().state();
    const title = families.find((row) => row.id === place.piece_id)?.title ||
      campaigns.find((row) => row.id === place.campaign_id)?.title;
    return title ? `${labels[place.surface]} · ${title}` : labels[place.surface];
  }

  function mount(shell) {
    current?.dispose();
    const bar = document.createElement('section');
    bar.className = 'desk-v1-agent-bar';
    bar.setAttribute('aria-label', 'Desk agent');
    bar.innerHTML = `
      <div class="desk-v1-agent-bar-history" id="desk-agent-history" role="region" aria-label="Conversation history" tabindex="0" hidden></div>
      <div class="desk-v1-agent-bar-row">
        <div class="desk-v1-agent-bar-identity">
          <button type="button" data-bar-identity aria-controls="desk-agent-history" aria-expanded="false">
            <span data-bar-face aria-hidden="true"></span><span data-bar-name>Desk agent</span>
          </button>
          <button type="button" data-bar-change aria-label="Change Desk agent" aria-haspopup="listbox" aria-expanded="false" hidden>Change</button>
        </div>
        <div class="desk-v1-agent-bar-preview">
          <button type="button" data-bar-latest aria-controls="desk-agent-history" aria-expanded="false"></button>
          <button type="button" data-bar-read hidden>Retry</button>
        </div>
        <form class="desk-v1-agent-bar-form" hidden>
          <input data-bar-message type="text" aria-label="Message the Desk agent" placeholder="Ask your Desk agent…" maxlength="2000" autocomplete="off">
          <button type="submit" data-bar-send>Send</button>
        </form>
        <button type="button" data-bar-pick hidden>Choose an agent</button>
        <select data-bar-project aria-label="Project for this conversation" hidden></select>
      </div>
      <div class="desk-v1-agent-bar-status" role="status" hidden></div>`;
    shell.append(bar);
    const modal = shell.closest('.modal-window');
    const el = (name) => bar.querySelector(`[data-bar-${name}]`);
    const history = bar.querySelector('.desk-v1-agent-bar-history');
    const form = bar.querySelector('form');
    const status = bar.querySelector('[role="status"]');
    const input = el('message');
    const projectSelect = el('project');
    const threads = new Map();
    let stack, project, ref, state;
    let projectChoice = null;
    let picker, picking = false, closed = false;

    function active(st) { return !closed && bar.isConnected && state === st; }
    function closePicker() {
      if (picker?.isConnected) picker.dispatchEvent(new MouseEvent('mousedown'));
      picker = null;
    }

    function paintHistory() {
      history.replaceChildren();
      let lastPlace;
      for (const turn of state?.turns || []) {
        if (turn.place && JSON.stringify(turn.place) !== lastPlace) {
          const divider = document.createElement('p');
          divider.className = 'desk-v1-agent-bar-place';
          divider.textContent = `Now on: ${placeLabel(turn.place)}`;
          history.append(divider);
          lastPlace = JSON.stringify(turn.place);
        }
        const line = document.createElement('p');
        const speaker = document.createElement('strong');
        speaker.textContent = turn.role === 'user' ? 'You' : turn.agent || el('name').textContent;
        line.append(speaker, ` ${turn.text}`);
        history.append(line);
      }
      if (!history.childElementCount) history.textContent = el('latest').textContent;
      history.scrollTop = history.scrollHeight;
    }

    function paint() {
      const agent = kit().resolveDeskAgent(ref);
      const demo = store().demo();
      const usable = !!(ref && project && !demo);
      el('name').textContent = agent.name || state?.name || 'Desk agent';
      const face = el('face');
      if (face.dataset.avatar !== agent.avatar) {
        face.dataset.avatar = agent.avatar;
        face.innerHTML = kit().agentFaceHTML(agent.avatar, 32);
      }
      const latest = state?.turns.findLast((turn) => turn.role === 'agent')?.text;
      const line = !project ? 'Choose a project to talk to its Desk agent.'
        : !ref ? 'Choose who you want to talk to.'
        : demo ? 'Open your workspace to message this agent.'
        : state.loading || picking ? 'Loading conversation…'
        : state.readError ? 'Conversation could not be loaded.'
        : latest || 'What would you like help with?';
      el('latest').textContent = line;
      el('latest').title = line;
      el('read').hidden = !state?.readError;
      el('identity').disabled = el('latest').disabled = !usable;
      el('identity').title = project ? `Conversation for ${project.name}` : '';
      el('change').hidden = !project || !ref;
      el('pick').hidden = !project || !!ref;
      el('change').disabled = el('pick').disabled = picking;
      form.hidden = !usable;
      input.readOnly = !!(state?.sending || picking);
      el('send').disabled = !state?.loaded || !!(state.sending || picking) || !input.value.trim();
      el('send').textContent = state?.retry ? 'Retry' : 'Send';
      status.textContent = state?.notice || state?.readError || '';
      status.hidden = !status.textContent;
      if (!history.hidden) paintHistory();
    }

    function expand(open) {
      history.hidden = !open;
      for (const key of ['identity', 'latest']) el(key).setAttribute('aria-expanded', String(open));
      if (open) paintHistory();
    }

    async function read(st, { force = false } = {}) {
      if (!st || st.sending || st.loading || (st.loaded && !force) || store().demo()) return;
      st.loaded = false;
      st.loading = true;
      st.readError = '';
      if (active(st)) paint();
      try {
        const answer = await store().api('GET', st.url);
        if (answer.agent?.ref !== st.ref) throw new Error('The Desk agent changed. Choose an agent or reopen the Desk.');
        st.name = answer.agent.name;
        st.turns = answer.thread;
        st.loaded = true;
      } catch (error) {
        st.readError = error.message;
      } finally {
        st.loading = false;
        if (active(st)) paint();
      }
    }

    function sync(entries) {
      stack = entries;
      const projects = store().state().projects;
      const scope = placeFor(entries).projectId || [...entries].reverse()
        .map((entry) => placeFor([entry]).projectId).find(Boolean);
      if (scope) projectChoice = scope;
      project = projects.find((row) => row.id === (scope || projectChoice)) || (projects.length === 1 ? projects[0] : null);
      const projectOptions = [{ id: '', name: 'Choose a project' }, ...projects];
      const optionsKey = JSON.stringify(projectOptions.map(({ id, name }) => [id, name]));
      if (projectSelect.dataset.options !== optionsKey) {
        projectSelect.dataset.options = optionsKey;
        projectSelect.replaceChildren(...projectOptions.map(({ id, name }) => new Option(name, id)));
      }
      projectSelect.hidden = !!scope || !projects.length || (projects.length === 1 && !!project);
      projectSelect.value = project?.id || '';
      ref = kit().deskAgentRef({ project });
      const key = ref && `${project.id}/${ref}`;
      if (key && !threads.has(key)) threads.set(key, {
        ref, url: `/api/desk/projects/${encodeURIComponent(project.id)}/chat`, turns: [], draft: '',
      });
      const next = threads.get(key);
      if (state !== next) {
        closePicker();
        state = next;
        input.value = state?.draft || '';
        if (!picking) read(state, { force: true });
        if (!state) expand(false);
      }
      paint();
    }

    async function openPicker(trigger) {
      if (!project || picking) return;
      const target = project;
      picking = true;
      paint();
      const choices = await kit().projectAgentChoices(target);
      picking = false;
      if (closed || project?.id !== target.id) { if (!closed) paint(); return; }
      paint();
      const items = choices.map((choice) => ({ ...choice, id: choice.ref }));
      if (!items.length) {
        kit().toast(`Hire an agent on ${target.name} to start a Desk conversation.`);
        return;
      }
      picker = kit().agentListPopover(trigger, items, async (id) => {
        if (id === ref) return;
        picking = true;
        await store().setDeskAgent(target, id, choices.find((choice) => choice.ref === id)?.name, window.deskV1Render);
        picking = false;
        if (!closed) { sync(stack); read(state, { force: true }); }
      }, { selectedId: ref, label: 'Desk agent', title: 'Choose the Desk agent' });
      picker.classList.add('desk-v1-agent-bar-picker');
    }

    async function send(event) {
      event.preventDefault();
      if (!state?.loaded || picking || state.sending || !input.value.trim()) return;
      const st = state;
      const message = input.value.trim();
      const place = st.retry?.place || (document.querySelector(library)
        ? { surface: 'library', campaign_id: null, piece_id: null }
        : placeFor(stack).place);
      st.sending = true;
      st.notice = 'Sending…';
      paint();
      try {
        const response = await store().api('POST', st.url, { agent_ref: st.ref, message, place });
        const known = new Set(st.turns.map((turn) => turn.id));
        st.turns = response.thread || st.turns.concat(response.turns.filter((turn) => !known.has(turn.id))).slice(-100);
        st.draft = '';
        st.retry = null;
        st.notice = response.turns.findLast((turn) => turn.suggest_error)?.suggest_error || '';
        if (active(st)) input.value = '';
      } catch (error) {
        const refused = error.status >= 400 && error.status < 500;
        st.notice = `${refused ? 'Message refused' : 'Message failed'}. ${error.message}`;
        st.retry = refused ? null : { place };
      } finally {
        st.sending = false;
        if (active(st)) paint();
      }
    }

    el('identity').onclick = el('latest').onclick = () => expand(history.hidden);
    el('change').onclick = (event) => openPicker(event.currentTarget);
    el('pick').onclick = (event) => openPicker(event.currentTarget);
    el('read').onclick = () => read(state, { force: true });
    projectSelect.onchange = () => { projectChoice = projectSelect.value; sync(stack); };
    input.oninput = () => { state.draft = input.value; state.retry = null; state.notice = ''; paint(); };
    form.onsubmit = send;
    const listeners = new AbortController();
    const listen = { signal: listeners.signal };
    window.addEventListener('desk-agent-changed', (event) => {
      if (event.detail === project?.id && !picking) { sync(stack); read(state, { force: true }); }
    }, listen);
    kit().onAgentsReady(() => { if (!closed && stack) paint(); });

    function measure() {
      const rect = bar.getBoundingClientRect();
      const edge = Math.round(rect.top);
      const body = document.body.style;
      if (!rect.height) {
        body.removeProperty('--desk-bar-edge');
        return;
      }
      body.setProperty('--desk-bar-edge', `${edge}px`);
    }
    const resize = new ResizeObserver(measure);
    resize.observe(bar);
    resize.observe(modal);
    window.addEventListener('resize', measure, listen);
    const position = new MutationObserver(measure);
    position.observe(modal, { attributes: true, attributeFilter: ['style', 'class'] });
    const removal = new MutationObserver(() => { if (!modal.isConnected) current?.dispose(); });
    removal.observe(modal.parentNode, { childList: true });

    current = { sync, dispose() {
      closed = true;
      closePicker();
      listeners.abort();
      resize.disconnect();
      position.disconnect();
      removal.disconnect();
      document.body.style.removeProperty('--desk-bar-edge');
      current = null;
    } };
  }

  window.DeskV1AgentBar = { mount, sync: (stack) => current?.sync(stack) };
})();
