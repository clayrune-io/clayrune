// The persistent shell row. Chat is owned by B1 and the agent choice by DeskV1Store.
import { receive as receiveFill } from './desk-v1-post-fill.js';
import { plainLine } from './desk-v1-agent-window-markdown.js';
(function () {
  const store = () => window.DeskV1Store;
  const kit = () => window.DeskV1Kit;
  const labels = {
    home: 'Desk', calendar: 'Calendar', campaign: 'Campaign', composer: 'Post composer',
    piece: 'Piece', studio: 'Studio', storyboard: 'Storyboard', article: 'Article',
    connections: 'Connections', library: 'Material library',
  };
  const delivery = () => window.DeskV1AgentDelivery;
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
    if (route === 'intake') surface = params.kind === 'article' ? 'article' : 'studio';
    if (route === 'video') surface = 'storyboard';
    if (route === 'review' || (route === 'engagement' && campaign)) surface = 'campaign';
    if (!labels[surface]) surface = 'home';
    return {
      projectId: campaign?.projectId || piece?.projectId || params.projectId || article?.projectId || null,
      place: {
        surface,
        campaign_id: ['home', 'connections', 'library'].includes(surface) ? null : campaign?.id || null,
        piece_id: ['home', 'calendar', 'connections', 'library'].includes(surface) || piece?.suggestion ? null : piece?.id || null,
      },
    };
  }

  function placeLabel(place) {
    const { campaigns, families } = store().state();
    const title = families.find((row) => row.id === place.piece_id)?.title ||
      campaigns.find((row) => row.id === place.campaign_id)?.plan?.title;
    return title ? `${labels[place.surface]} · ${title}` : labels[place.surface];
  }

  function mount(shell) {
    current?.dispose();
    const bar = document.createElement('section');
    bar.className = 'desk-v1-agent-bar';
    bar.setAttribute('aria-label', 'Desk agent');
    bar.innerHTML = `
      <div class="desk-v1-agent-bar-row">
        <div class="desk-v1-agent-bar-identity">
          <button type="button" data-bar-identity aria-haspopup="dialog" aria-expanded="false">
            <span data-bar-face aria-hidden="true"></span><span data-bar-name>Desk agent</span>
          </button>
          <button type="button" data-bar-change aria-label="Change Desk agent" aria-haspopup="listbox" aria-expanded="false" hidden>Change</button>
        </div>
        <div class="desk-v1-agent-bar-preview">
          <p data-bar-first-guidance aria-live="polite" hidden></p>
          <button type="button" data-bar-latest aria-haspopup="dialog" aria-expanded="false" aria-live="polite"></button>
          <button type="button" data-bar-read hidden>Retry</button>
        </div>
        <form class="desk-v1-agent-bar-form" hidden>
          <input data-bar-message type="text" aria-label="Message the Desk agent" placeholder="Ask your Desk agent…" maxlength="2000" autocomplete="off">
          <button type="submit" data-bar-send>Send</button>
        </form>
        <button type="button" data-bar-pick hidden>Choose an agent</button>
        <select data-bar-project aria-label="Project for this conversation" hidden></select>
      </div>
      <div class="desk-v1-agent-bar-feedback">
        <p data-bar-post-guidance hidden></p>
        <div data-bar-about hidden><span data-bar-about-title></span><button type="button" data-bar-clear aria-label="Clear message context">×</button></div>
        <div class="desk-v1-agent-bar-status" role="status" hidden></div>
      </div>`;
    shell.append(bar);
    const modal = shell.closest('.modal-window');
    const el = (name) => bar.querySelector(`[data-bar-${name}]`);
    const form = bar.querySelector('form');
    const status = bar.querySelector('[role="status"]');
    const input = el('message');
    const projectSelect = el('project');
    const threads = new Map();
    const characters = new Map();
    let stack, project, ref, state;
    let projectChoice = null;
    let picker, picking = false, closed = false, about = null;
    const listeners = new AbortController();
    const listen = { signal: listeners.signal };
    const chat = window.DeskV1AgentWindow.mount(shell, bar, {
      placeLabel, send, draft, pick: openPicker, clear: clearAbout, state: () => state,
      retry: () => read(state, { force: true }),
      closed: () => { closePicker(); paint(); },
    });
    const paintButtons = window.DeskV1AgentButton.mount(open, agentFor, listeners.signal);
    const attach = window.DeskV1AgentAttach?.mount({ form, input, chipsAfter: bar.querySelector('.desk-v1-agent-bar-row'), drop: form, state: () => state });

    function active(st) { return !closed && bar.isConnected && state === st; }
    function closePicker() {
      if (picker?.isConnected) picker.dispatchEvent(new MouseEvent('mousedown'));
      picker = null;
    }

    function agentFor(projectId) {
      const target = projectId && projectId !== project?.id
        ? store().state().projects.find((row) => row.id === projectId) : project;
      const targetRef = kit().deskAgentRef({ project: target });
      const key = targetRef && `${target.id}/${targetRef}`;
      const resolved = kit().resolveDeskAgent(targetRef);
      if (targetRef?.startsWith('project:') && !resolved.name && !characters.has(key)) {
        characters.set(key, null);
        kit().projectAgentChoices(target, { hiredOnly: true }).then((choices) => {
          characters.set(key, choices.find((choice) => choice.ref === targetRef) || null);
          if (!closed) paint();
        });
      }
      const agent = characters.get(key) || resolved;
      return { ...agent, name: agent.name || threads.get(key)?.name };
    }

    function paint() {
      const agent = agentFor();
      const demo = store().demo();
      const usable = !!(ref && project && !demo);
      el('name').textContent = agent.name || state?.name || 'Desk agent';
      const face = el('face');
      if (face.dataset.avatar !== agent.avatar) {
        face.dataset.avatar = agent.avatar;
        face.innerHTML = kit().agentFaceHTML(agent.avatar, 32);
      }
      const latest = plainLine(window.DeskV1PostTextEdit.turnText(state, state?.turns.findLast((turn) => turn.role === 'agent')));
      const line = !project ? (store().gate()?.kind === 'loading' ? 'Loading your workspace…'
        : store().state().projects.length ? 'Choose a project to talk to its Desk agent.' : 'Your Desk agent will appear here when a project is available.')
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
      // One field at a time: the open chat window has its own.
      const raised = chat.isOpen();
      form.hidden = !usable || raised;
      bar.classList.toggle('is-chat-raised', raised);
      if (input.value !== (state?.draft || '')) input.value = state?.draft || '';
      window.DeskV1AgentField.lock(input, state?.sending, picking);
      el('send').disabled = !state?.loaded || !!(state.sending || picking) || !(window.DeskV1AgentAttach?.sendable(state, input.value) ?? input.value.trim()) || !!window.DeskV1AgentAttach?.blocked(state);
      attach?.paint(state, { hidden: !usable || raised });
      el('send').textContent = state?.retry ? 'Retry' : 'Send';
      const notice = state?.notice || state?.readError || '';
      if (status.textContent !== notice) status.textContent = notice;
      status.hidden = !status.textContent || raised;
      const topic = delivery().topic(stack, about);
      el('about').hidden = !topic || raised;
      el('about-title').textContent = topic ? `About: ${topic.title}` : '';
      for (const key of ['identity', 'latest']) el(key).setAttribute('aria-expanded', String(raised));
      chat.paint({ agent, state, about: topic, line, notice, picking, here: delivery().here(stack, about, placeFor) });
      paintButtons();
      delivery().follow(state, active, paint);
      const composer = shell.querySelector('[data-composer]');
      if (composer) composer.dispatchEvent(new Event('desk-agent-label'));
      else el('post-guidance').hidden = true;
    }

    // A POST, not the GET: the phone app re-issues GETs without the headers the server knows a person by.
    async function readThread(st) {
      try {
        return await store().api('POST', `${st.url}/read`, {});
      } catch (error) {
        if (error.status === 403) error.message = 'This conversation can only be opened from the Clayrune dashboard.';
        throw error;
      }
    }

    async function read(st, { force = false } = {}) {
      if (!st || st.sending || (st.loaded && !force) || store().demo()) return;
      if (st.loading) return st.loading;
      st.loaded = false;
      const loading = st.loading = readThread(st);
      st.readError = '';
      if (active(st)) paint();
      try {
        const answer = await loading;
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
      if (entries.at(-1).route !== 'home' || store().gate()) firstRun();
      window.DeskV1PostTextEdit.enter(entries.at(-1));
      const projects = store().state().projects;
      const scope = placeFor(entries).projectId;
      if (scope) projectChoice = scope;
      project = projects.find((row) => row.id === (about?.projectId || scope || projectChoice)) || (projects.length === 1 ? projects[0] : null);
      const projectOptions = [{ id: '', name: 'Choose a project' }, ...projects];
      const optionsKey = JSON.stringify(projectOptions.map(({ id, name }) => [id, name]));
      if (projectSelect.dataset.options !== optionsKey) {
        projectSelect.dataset.options = optionsKey;
        projectSelect.replaceChildren(...projectOptions.map(({ id, name }) => new Option(name, id)));
      }
      projectSelect.hidden = (!!scope && (!about?.projectId || about.projectId === scope)) || !projects.length || (projects.length === 1 && !!project);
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
        if (!state) chat.close(false);
      }
      paint();
    }

    async function openPicker(trigger, raise = false) {
      if (!project || picking) return;
      const target = project;
      picking = true;
      paint();
      const choices = await kit().projectAgentChoices(target, { hiredOnly: true });
      picking = false;
      if (closed || project?.id !== target.id || !trigger.isConnected) { if (!closed) paint(); return; }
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
        if (!closed) {
          sync(stack);
          read(state, { force: true });
          if (raise) open(trigger.isConnected ? trigger : el('identity'), about);
        }
      }, {
        selectedId: ref, label: 'Desk agent', title: 'Choose the Desk agent',
        place: placePicker(trigger),
      });
    }

    function open(trigger, context = null) {
      if (!stack) return;
      if (context) {
        about = { ...context, title: context.title || placeLabel(context.place) };
        sync(stack);
        if (state?.retry) state.retry = null;
      }
      if (!project) {
        const projects = store().state().projects;
        if (!projects.length) kit().toast('Open a Desk project to choose an agent.');
        else picker = kit().agentListPopover(trigger, projects, (id) => {
          projectChoice = id;
          sync(stack);
          open(trigger.isConnected ? trigger : el('identity'));
        }, { label: 'Project for this conversation', title: 'Choose a project', place: placePicker(trigger) });
        return;
      }
      if (!ref) { openPicker(trigger, true); return; }
      if (store().demo()) { kit().toast('Open your workspace to message this agent.'); return; }
      if (context?.prompt) draft(context.prompt);
      else if (about?.prompt && !state.draft) draft(about.prompt);
      chat.open(trigger);
      paint();
      chat.focus();
    }

    function placePicker(trigger) {
      return (layer, list) => {
        layer.classList.add('desk-v1-agent-bar-picker');
        list.style.setProperty('--desk-picker-left', `${trigger.getBoundingClientRect().left}px`);
        window.DeskV1AgentWindow.layer(layer, trigger);
      };
    }

    function clearAbout() {
      if (!about) { delivery().clear(stack); return; }
      about = null;
      sync(stack);
    }

    function draft(value) {
      if (!state || state.sending) return; // The field stays empty until the send settles.
      state.draft = value;
      state.retry = null;
      state.notice = '';
      paint();
    }

    async function send(event) {
      event.preventDefault();
      if (!state?.loaded || picking || state.sending || !(window.DeskV1AgentAttach?.sendable(state, state.draft) ?? state.draft.trim()) || window.DeskV1AgentAttach?.blocked(state)) return;
      const st = state;
      const attached = window.DeskV1AgentAttach?.files(st) || [];
      const typed = st.draft;
      const message = typed.trim();
      const retry = st.retry;
      const scoped = about;
      const outgoing = delivery().outgoing(stack, about, placeFor, retry);
      let place = outgoing.place;
      const known = new Set(st.turns.map((turn) => turn.id));
      let prepared = !scoped?.prepare || !!retry;
      let delivered = false;
      st.sending = true;
      st.notice = 'Sending…';
      st.draft = '';
      st.pending = { role: 'user', text: message, place, ...(attached.length ? { attachments: attached } : {}) };
      paint();
      try {
        if (!retry && scoped?.prepare) place = await scoped.prepare();
        outgoing.hold();
        prepared = true;
        if (retry) {
          const saved = await readThread(st);
          if (saved.agent?.ref !== st.ref) {
            st.retry = null;
            st.notice = 'Message refused. The Desk agent changed. Choose an agent before sending.';
            return;
          }
          st.turns = saved.thread;
          if (outgoing.saved(saved.thread, message)) {
            delivered = true;
            st.retry = null;
            st.notice = 'Your message was saved. Open the conversation to see it.';
            if (active(st) && about === scoped) about = null;
            return;
          }
        }
        const response = await store().api('POST', st.url, { agent_ref: st.ref, message, place, context: outgoing.context,
          ...(attached.length ? { attachments: attached.map(({ name, path }) => ({ name, path })) } : {}) });
        if (!closed) {
          window.DeskV1PostTextEdit.receive(st, response, place, active(st));
          receiveFill(st, response, place);
          window.DeskV1AgentActions?.receive(st, response);
        }
        if (response.campaign && place.campaign_id) {
          const campaign = store().state().campaigns.find((item) => item.id === place.campaign_id);
          window.DeskV1AskSuggestions.adopt(campaign, response.campaign);
          if (stack.at(-1)?.route === 'home') window.deskV1Render();
        }
        st.turns = response.thread || st.turns.concat(response.turns.filter((turn) => !known.has(turn.id))).slice(-100);
        delivered = true;
        st.retry = null;
        st.pending = null;
        st.notice = await outgoing.receive(st, response, closed);
        if (active(st) && about === scoped) about = null;
      } catch (error) {
        const refused = error.status >= 400 && error.status < 500;
        st.notice = `${refused ? 'Message refused' : 'Message failed'}. ${error.message}`;
        await outgoing.failed(st, place, { refused, prepared, known });
      } finally {
        outgoing.release();
        st.sending = false;
        st.pending = null;
        if (!delivered) st.draft = typed;
        else window.DeskV1AgentAttach?.clear(st);
        if (active(st)) paint();
      }
    }

    async function request(trigger, context, message) {
      const prior = about;
      open(trigger, context);
      const st = state;
      const scoped = about;
      if (!st || !chat.isOpen()) return;
      try {
        await read(st);
      } catch {
        return; // The original read paints its retry state.
      }
      if (!active(st) || !st.loaded || about !== scoped) return;
      if (st.sending || st.draft.trim()) {
        about = prior;
        sync(stack);
        kit().toast('Finish your current message before asking for suggestions.');
        return;
      }
      draft(message);
      await send({ preventDefault() {} });
    }

    el('identity').onclick = el('latest').onclick = (event) => open(event.currentTarget);
    el('change').onclick = (event) => openPicker(event.currentTarget);
    el('pick').onclick = (event) => openPicker(event.currentTarget);
    el('read').onclick = () => read(state, { force: true });
    el('clear').onclick = clearAbout;
    projectSelect.onchange = () => {
      about = null;
      projectChoice = projectSelect.value;
      sync(stack);
    };
    input.oninput = () => draft(input.value);
    window.DeskV1AgentField.bindSend(input, el('send'), () => state);
    form.onsubmit = send;
    window.addEventListener('desk-agent-place-changed', () => { if (stack) paint(); }, listen);
    window.addEventListener('desk-agent-attach-changed', () => { if (stack && !closed) paint(); }, listen);
    window.addEventListener('desk-agent-changed', (event) => {
      if (event.detail === project?.id && !picking) { sync(stack); read(state, { force: true }); }
      else paintButtons();
    }, listen);
    kit().onAgentsReady(() => { if (!closed && stack) paint(); });

    function measure(immediate) {
      const rect = bar.getBoundingClientRect();
      const edge = Math.round(rect.top);
      const body = document.body.style;
      if (!rect.height || modal.classList.contains('minimized')) {
        body.removeProperty('--desk-bar-edge');
        chat.close(false);
        return;
      }
      if (body.getPropertyValue('--desk-bar-edge') !== `${edge}px`) body.setProperty('--desk-bar-edge', `${edge}px`);
      if (immediate === true) chat.layoutNow();
      else chat.layout();
      // A positioned window can outlive a bar resize (history, send status,
      // or the keyboard). Keep its existing horizontal position and size.
      document.querySelectorAll('.desk-v1-popup-window.is-positioned').forEach((popup) => {
        const top = parseFloat(popup.style.top);
        if (!Number.isFinite(top)) return;
        const rect = popup.getBoundingClientRect();
        const lift = Math.min(rect.top, rect.bottom - edge);
        if (lift > 0) popup.style.top = `${top - lift}px`;
      });
    }
    const resize = new ResizeObserver(measure);
    resize.observe(bar);
    resize.observe(modal);
    window.addEventListener('resize', measure, listen);
    // The shared mobile viewport writes the new height before publishing this
    // event. Move the bar's edge and the floating chat in that same update.
    document.addEventListener('mc:app-height-changed', () => {
      if (innerWidth <= 960) measure(true);
    }, listen);
    const position = new MutationObserver(measure);
    position.observe(modal, { attributes: true, attributeFilter: ['style', 'class'] });
    const removal = new MutationObserver(() => { if (!modal.isConnected) current?.dispose(); });
    removal.observe(modal.parentNode, { childList: true });

    function guidance(id, line) {
      const currentPost = stack?.at(-1);
      const scoped = currentPost?.route === 'composer' && currentPost.params.familyId === id;
      const node = el('post-guidance');
      node.textContent = scoped ? line : '';
      node.hidden = !node.textContent;
    }

    function firstRun(line) {
      const node = el('first-guidance');
      if (node.textContent !== (line || '')) node.textContent = line || '';
      node.hidden = !line;
      el('latest').hidden = !!line;
    }

    current = { sync, open, request, guidance, firstRun, agentFor, projectId: () => project?.id, dispose() {
      closed = true;
      window.DeskV1PostTextEdit.enter(null);
      chat.dispose();
      closePicker();
      listeners.abort();
      resize.disconnect();
      position.disconnect();
      removal.disconnect();
      document.body.style.removeProperty('--desk-bar-edge');
      current = null;
    } };
  }

  function popupBottom() {
    const rect = document.querySelector('.desk-v1-agent-bar')?.getBoundingClientRect();
    return rect?.height ? rect.top : undefined;
  }

  window.DeskV1AgentBar = { mount, popupBottom, projectId: () => current?.projectId(), sync: (stack) => current?.sync(stack),
    firstRun: (line) => current?.firstRun(line),
    guidance: (id, line) => current?.guidance(id, line), agentName: (projectId) => current?.agentFor(projectId)?.name,
    request: (...args) => current?.request(...args),
    openDraft: (button, context) => current?.open(button, context),
  };
})();
