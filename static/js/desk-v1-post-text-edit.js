// A proposal belongs to a single reply. What an applied one leaves behind belongs
// to the draft, so it survives a repaint or a second visit to the same post.
// Neither goes into the workspace store or chat history.
(function () {
  const proposals = new WeakMap();
  const unsaved = new Set(); // drafts holding agent text nobody has saved
  // draft -> { agent, wrote, other, otherUnsaved, restored }. `other` is the text
  // the note's one button swaps into the field; nothing typed is thrown away.
  const marks = new WeakMap();
  let entry, editor;

  const dirty = (draft) => unsaved.has(draft) && draft.text !== draft.saved;

  function hideNote() {
    editor?.section.removeAttribute('data-agent-text-active');
    editor?.section.querySelector('[data-agent-text-note]')?.remove();
  }

  function forget(draft) {
    unsaved.delete(draft);
    marks.delete(draft);
    if (editor?.draft === draft) hideNote();
  }

  function enter(next) {
    if (next === entry) return;
    hideNote();
    // "Put it back" lasts until the person leaves the post.
    if (editor && !(next?.route === entry?.route && next?.params.familyId === editor.id)
      && marks.get(editor.draft)?.restored) marks.delete(editor.draft);
    entry = next;
    editor = null;
  }

  function write(input, value) {
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function paint() {
    const { input, section, draft, canEdit } = editor;
    const mark = marks.get(draft);
    hideNote();
    section.setAttribute('data-agent-text-active', '');
    const note = document.createElement('div');
    note.dataset.agentTextNote = '';
    const label = document.createElement('span');
    label.setAttribute('role', 'status');
    label.textContent = mark.restored ? 'Text restored' : `Written by ${mark.agent}`;
    const swap = document.createElement('button');
    swap.type = 'button';
    swap.textContent = mark.restored ? 'Put it back' : 'Undo';
    // A press must not blur the field first: the piece page saves on blur and repaints.
    swap.onmousedown = (e) => e.preventDefault();
    swap.onclick = () => {
      if (!canEdit()) return;
      const { other, otherUnsaved } = mark;
      Object.assign(mark, { other: input.value, otherUnsaved: unsaved.has(draft), restored: !mark.restored });
      if (otherUnsaved) unsaved.add(draft); else unsaved.delete(draft);
      write(input, other);
      paint();
      input.focus({ preventScroll: true });
    };
    note.append(label, swap);
    input.before(note);
  }

  function mount(input, id, draft, canEdit) {
    const section = input.closest('[data-agent-text-section]');
    editor = { input, id, draft, canEdit, section };
    input.value = draft.text;
    if (marks.has(draft)) paint();
  }

  // `pressed`: the person asked for this proposal. On arrival it never replaces
  // a field that has changed since the agent last wrote it.
  function apply(proposal, pressed) {
    if (!editor || editor.id !== proposal.id) return false;
    const { input, draft, section } = editor;
    const mark = marks.get(draft);
    if (!pressed && mark && input.value !== mark.wrote) {
      proposal.waiting = true;
      return false;
    }
    if (!editor.canEdit() || input.readOnly
      || document.hidden || !input.getClientRects().length
      || !input.closest('.modal-window.focused')
      || document.querySelector('dialog:modal, .desk-fe-overlay, .desk-v1-lp-overlay, .desk-v1-lv-overlay')
      || [...document.querySelectorAll('.desk-v1-popup-window')].some((popup) => popup.getClientRects().length)) return false;
    // Proposals arriving one after another over untouched text share one Undo.
    const before = !pressed && mark && !mark.restored
      ? { other: mark.other, otherUnsaved: mark.otherUnsaved }
      : { other: input.value, otherUnsaved: unsaved.has(draft) };
    unsaved.add(draft);
    write(input, proposal.value);
    marks.set(draft, { ...before, agent: proposal.agent, wrote: input.value, restored: false });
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

  const statusLine = (draft, otherwise) => (dirty(draft) && !draft.failed
    ? 'Not saved yet. Save to keep this text.' : otherwise);

  // True when going to `next` (null: closing or reloading) would walk away from
  // unsaved agent text.
  function leaving(next) {
    const held = [...unsaved].filter(dirty);
    if (!held.length) return false;
    return !(next && next.route === entry?.route && next.params?.familyId === editor?.id
      && held.every((draft) => draft === editor.draft));
  }

  // The person chose Discard: every such draft goes back to its last saved text.
  function discard() {
    for (const draft of [...unsaved]) {
      const input = editor?.draft === draft && editor.input.isConnected ? editor.input : null;
      forget(draft);
      draft.text = draft.saved;
      if (input) write(input, draft.saved);
      draft.status = '';
      draft.failed = false;
    }
  }

  function receive(state, response, place, active) {
    const turn = response.turns.at(-1);
    const id = place.piece_id;
    if (response.edit?.field !== 'text' || typeof response.edit.value !== 'string' || !id
      || turn?.role !== 'agent' || turn.place?.piece_id !== id) return;
    let records = proposals.get(state);
    if (!records) proposals.set(state, records = new Map());
    const proposal = { id, text: turn.text, agent: response.agent.name, value: response.edit.value };
    if (active) apply(proposal, false);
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
    open.textContent = proposal.waiting ? 'Put it in the post' : 'Open the post to see it';
    open.onclick = () => {
      const { families, campaigns } = window.DeskV1Store.state();
      const post = families.find((family) => family.id === proposal.id);
      if (!post) {
        window.DeskV1Kit.toast('This post is no longer available.');
        return;
      }
      const campaign = campaigns.find((row) => row.id === post.campaignId);
      const away = editor?.id !== post.id || !editor.input.isConnected;
      const show = () => {
        if (away) {
          if (campaign) window.DeskV1Composer.open(campaign, post);
          else window.deskV1Nav('piece', { familyId: post.id, projectId: post.projectId });
        }
        if (apply(proposal, true)) {
          message.replaceChildren(speaker, ` ${turnText(state, turn)}`);
          editor.section.querySelector('[data-agent-text-note] button').focus({ preventScroll: true });
        } else {
          window.DeskV1Kit.toast('Open the editable Text field to see the proposal.');
        }
      };
      // Ask first, so that a Discard still carries on to the proposal.
      const next = { route: campaign ? 'composer' : 'piece', params: { familyId: post.id } };
      if (!away || !window.DeskV1PostTextLeave?.hold(next, show)) show();
    };
    message.append(' ', open);
  }

  window.DeskV1PostTextEdit = {
    enter, mount, receive, turnText, appendTurn, statusLine, leaving, discard,
    saved: forget, needsSave: (draft) => unsaved.has(draft),
  };
})();
