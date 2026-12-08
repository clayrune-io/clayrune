// A proposal belongs to a single reply, and an applied draft belongs to the
// mounted editor. Neither goes into the workspace store or chat history.
(function () {
  const proposals = new WeakMap();
  const unsaved = new WeakSet();
  let entry, editor, mark;

  function clearMark() {
    if (editor) {
      editor.section.removeAttribute('data-agent-text-active');
      editor.section.querySelector('[data-agent-text-note]')?.remove();
    }
    mark = null;
  }

  function enter(next) {
    if (next === entry) return;
    clearMark();
    entry = next;
    editor = null;
  }

  function write(input, value) {
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function paint() {
    const { input, section, draft, canEdit } = editor;
    section.setAttribute('data-agent-text-active', '');
    const note = document.createElement('div');
    note.dataset.agentTextNote = '';
    const label = document.createElement('span');
    label.setAttribute('role', 'status');
    label.textContent = `Written by ${mark.agent}`;
    const undo = document.createElement('button');
    undo.type = 'button';
    undo.textContent = 'Undo';
    undo.onclick = () => {
      if (!canEdit()) return;
      const { before, wasUnsaved } = mark;
      clearMark();
      if (!wasUnsaved) unsaved.delete(draft);
      write(input, before);
      input.focus({ preventScroll: true });
    };
    note.append(label, undo);
    input.before(note);
  }

  function mount(input, id, draft, canEdit) {
    const section = input.closest('[data-agent-text-section]');
    editor = { input, id, draft, canEdit, section };
    input.value = draft.text;
    if (mark?.draft === draft) paint();
  }

  function apply(proposal) {
    if (!editor || editor.id !== proposal.id || !editor.canEdit() || editor.input.readOnly
      || document.hidden || !editor.input.getClientRects().length
      || !editor.input.closest('.modal-window.focused')
      || document.querySelector('dialog:modal, .desk-fe-overlay, .desk-v1-lp-overlay, .desk-v1-lv-overlay')
      || [...document.querySelectorAll('.desk-v1-popup-window')].some((popup) => popup.getClientRects().length)) return false;
    const { input, draft, section } = editor;
    const snapshot = mark?.draft === draft ? mark : { before: input.value, wasUnsaved: unsaved.has(draft) };
    clearMark();
    mark = { ...snapshot, draft, agent: proposal.agent };
    unsaved.add(draft);
    write(input, proposal.value);
    paint();
    // Scroll with the raised chat's reserved space in place.
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        if (!section.matches('[data-agent-text-active]') || !section.isConnected) return;
        if (input.matches('[data-composer-text]')) {
          input.scrollIntoView({ block: 'nearest' });
          input.previousElementSibling.scrollIntoView({ block: 'nearest' });
        } else {
          section.scrollIntoView({ block: 'nearest' });
        }
      });
    });
    delete proposal.value;
    return true;
  }

  function saved(draft) {
    unsaved.delete(draft);
    if (mark?.draft === draft) clearMark();
  }

  function receive(state, response, place, active) {
    const turn = response.turns.at(-1);
    const id = place.piece_id;
    if (response.edit?.field !== 'text' || typeof response.edit.value !== 'string' || !id
      || turn?.role !== 'agent' || turn.place?.piece_id !== id) return;
    let records = proposals.get(state);
    if (!records) proposals.set(state, records = new Map());
    const proposal = { id, text: turn.text, agent: response.agent.name, value: response.edit.value };
    if (active) apply(proposal);
    records.set(turn.id, proposal);
    if (records.size > 100) records.delete(records.keys().next().value);
  }

  function turnText(state, turn) {
    const proposal = proposals.get(state)?.get(turn?.id);
    return proposal && proposal.value === undefined
      ? proposal.text.replace(/^Proposed new text for /, 'Wrote text in ')
      : turn?.text;
  }

  function appendTurn(message, speaker, state, turn) {
    message.append(speaker, ` ${turnText(state, turn)}`);
    const proposal = proposals.get(state)?.get(turn.id);
    if (proposal?.value === undefined) return;
    const open = document.createElement('button');
    open.type = 'button';
    open.dataset.agentTextOpen = '';
    open.textContent = 'Open the post to see it';
    open.onclick = () => {
      const { families, campaigns } = window.DeskV1Store.state();
      const post = families.find((family) => family.id === proposal.id);
      if (!post) {
        window.DeskV1Kit.toast('This post is no longer available.');
        return;
      }
      const campaign = campaigns.find((row) => row.id === post.campaignId);
      if (editor?.id !== post.id || !editor.input.isConnected) {
        if (campaign) window.DeskV1Composer.open(campaign, post);
        else window.deskV1Nav('piece', { familyId: post.id, projectId: post.projectId });
      }
      if (apply(proposal)) {
        message.replaceChildren(speaker, ` ${turnText(state, turn)}`);
        editor.section.querySelector('[data-agent-text-note] button').focus({ preventScroll: true });
      } else {
        window.DeskV1Kit.toast('Open the editable Text field to see the proposal.');
      }
    };
    message.append(' ', open);
  }

  window.DeskV1PostTextEdit = { enter, mount, receive, turnText, appendTurn, saved, needsSave: (draft) => unsaved.has(draft) };
})();
