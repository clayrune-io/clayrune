// Files attached to a message to the Desk agent: a paperclip button (a file chooser,
// which is also the camera/gallery picker on a phone), a pasted picture, or a file
// dropped on the composer. Each file is uploaded at once with the route the main
// agent chat uses (`/api/agent/upload-image`); the message then names the saved files
// (mc/desk_agent_attachments.py checks them again on the server).
//
// State lives on the conversation (`state.files`), so the bar's field and the chat
// window's field show the same chips. Nothing here touches the thread state except
// `files`; the bar and the window own everything else. Window-bridged, no `import`.
(function () {
  // Pinned against mc/desk_agent_attachments.py by tests/test_desk_agent_attachments.py.
  const MAX_FILES = 5;
  const IMAGE_TYPES = 'png jpg jpeg gif webp';
  const TEXT_TYPES = 'txt md markdown csv tsv json yaml yml toml ini log css js mjs ts tsx jsx py rb go rs java c h cpp sh sql';
  const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
  const MAX_TEXT_BYTES = 2 * 1024 * 1024;
  const ACCEPTED = 'Pictures (png, jpg, gif, webp) and text files (txt, md, csv, json, code) can be attached; other files such as PDFs, archives and videos cannot.';
  const IMAGES = new Set(IMAGE_TYPES.split(' '));
  const TEXTS = new Set(TEXT_TYPES.split(' '));
  const MIME_EXT = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp' };
  const CHANGED = 'desk-agent-attach-changed';
  let seq = 0;

  const toast = (message) => window.DeskV1Kit?.toast(message);
  const changed = () => window.dispatchEvent(new Event(CHANGED));

  function extOf(file) {
    const named = /\.([A-Za-z0-9]{1,8})$/.exec(file.name || '');
    return (named ? named[1] : MIME_EXT[file.type] || '').toLowerCase();
  }
  const kindOf = (ext) => (IMAGES.has(ext) ? 'image' : TEXTS.has(ext) ? 'text' : null);

  // The reason a file cannot be attached, or '' when it can.
  function refusal(file, ext, kind) {
    const name = file.name || 'This file';
    if (!kind) return `"${name}" cannot be attached. ${ACCEPTED}`;
    if (file.size > (kind === 'image' ? MAX_IMAGE_BYTES : MAX_TEXT_BYTES)) {
      return `"${name}" is too large to attach (the limit for this kind of file is ${(kind === 'image' ? MAX_IMAGE_BYTES : MAX_TEXT_BYTES) / 1048576} MB).`;
    }
    return '';
  }

  async function upload(entry, file) {
    const form = new FormData();
    form.append('file', file, entry.upName);
    try {
      const res = await fetch('/api/agent/upload-image', { method: 'POST', body: form });
      let json = null;
      try { json = await res.json(); } catch { /* A non-JSON body: the status text says enough. */ }
      if (!res.ok || !json?.ok || !json.path) throw new Error(json?.error || `HTTP ${res.status}`);
      entry.path = json.path;
      entry.status = 'ready';
    } catch (error) {
      entry.status = 'failed';
      entry.error = `Upload failed: ${error.message}`;
    }
    changed();
  }

  function add(state, files) {
    if (!state || state.sending) return;
    const list = state.files || (state.files = []);
    for (const file of files) {
      const ext = extOf(file);
      const kind = kindOf(ext);
      const why = refusal(file, ext, kind);
      if (why) { toast(why); continue; }
      if (list.length >= MAX_FILES) { toast(`Attach at most ${MAX_FILES} files to one message.`); break; }
      // A pasted picture has a generic name; keep what the browser gave, add an extension if it has none.
      const name = file.name || `pasted-image.${ext}`;
      const entry = { id: ++seq, name, upName: /\.[A-Za-z0-9]{1,8}$/.test(name) ? name : `${name}.${ext}`,
        kind, size: file.size, status: 'uploading', preview: kind === 'image' ? URL.createObjectURL(file) : '' };
      list.push(entry);
      upload(entry, file);
    }
    changed();
  }

  function remove(state, id) {
    if (!state || state.sending) return;
    const entry = state.files?.find((file) => file.id === id);
    if (!entry) return;
    if (entry.preview) URL.revokeObjectURL(entry.preview);
    state.files = state.files.filter((file) => file !== entry);
    changed();
  }

  const files = (state) => (state?.files || []).filter((file) => file.status === 'ready')
    .map(({ name, kind, path }) => ({ name, kind, path }));
  // A message may be only files; Send needs text or at least one uploaded file.
  const sendable = (state, text) => !!text.trim() || files(state).length > 0;
  const blocked = (state) => !!state?.files?.some((file) => file.status !== 'ready');

  function clear(state) {
    for (const file of state?.files || []) if (file.preview) URL.revokeObjectURL(file.preview);
    if (state) state.files = [];
  }

  function chip(entry, state, locked) {
    const node = document.createElement('span');
    node.className = 'desk-v1-agent-attach-chip';
    node.dataset.attachChip = entry.name;
    node.dataset.status = entry.status;
    if (entry.preview) {
      const img = document.createElement('img');
      img.src = entry.preview;
      img.alt = '';
      node.append(img);
    }
    const label = document.createElement('span');
    label.className = 'desk-v1-agent-attach-name';
    label.textContent = entry.name;
    node.append(label);
    if (entry.status !== 'ready') {
      const note = document.createElement('small');
      note.textContent = entry.status === 'uploading' ? 'Uploading…' : `${entry.error} Remove it to send.`;
      node.append(note);
    }
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = '×';
    button.setAttribute('aria-label', `Remove ${entry.name}`);
    button.disabled = locked;
    button.onclick = () => remove(state, entry.id);
    node.append(button);
    return node;
  }

  // `parts`: { form, input, chipsAfter, drop, state }. Adds the paperclip to `form`,
  // a row of chips after `chipsAfter`, and the paste and drop handlers. `paint(state,
  // {hidden})` redraws the chips; the caller calls it from its own paint.
  function mount({ form, input, chipsAfter, drop, state }) {
    const picker = document.createElement('input');
    picker.type = 'file';
    picker.multiple = true;
    picker.hidden = true;
    picker.tabIndex = -1;
    picker.dataset.attachPicker = '';
    // `image/*` so a phone offers its gallery and camera; refusal() still stops a bmp or svg.
    picker.accept = ['image/*', ...TEXTS].map((ext) => (ext === 'image/*' ? ext : `.${ext}`)).join(',');
    const clip = document.createElement('button');
    clip.type = 'button';
    clip.className = 'desk-v1-agent-attach-btn';
    clip.dataset.attachButton = '';
    clip.textContent = '\u{1F4CE}';
    clip.setAttribute('aria-label', 'Attach a file');
    clip.title = `Attach a picture or text file (up to ${MAX_FILES})`;
    const row = document.createElement('div');
    row.className = 'desk-v1-agent-attach-chips';
    row.dataset.attachChips = '';
    row.hidden = true;
    form.insertBefore(clip, input);
    form.append(picker);
    chipsAfter.after(row);

    clip.onclick = () => picker.click();
    picker.onchange = () => { add(state(), [...picker.files]); picker.value = ''; };
    input.addEventListener('paste', (event) => {
      const pasted = [...(event.clipboardData?.files || [])];
      if (!pasted.length) return; // text pastes as usual
      event.preventDefault();
      add(state(), pasted);
    });
    const carrying = (event) => [...(event.dataTransfer?.types || [])].includes('Files');
    drop.addEventListener('dragover', (event) => {
      if (!carrying(event)) return;
      event.preventDefault();
      drop.classList.add('is-attach-dropping');
    });
    drop.addEventListener('dragleave', (event) => {
      if (!drop.contains(event.relatedTarget)) drop.classList.remove('is-attach-dropping');
    });
    drop.addEventListener('drop', (event) => {
      if (!carrying(event)) return;
      event.preventDefault();
      drop.classList.remove('is-attach-dropping');
      add(state(), [...event.dataTransfer.files]);
    });

    let shown = '';
    function paint(st, { hidden = false } = {}) {
      const list = st?.files || [];
      const locked = !!st?.sending;
      clip.disabled = locked || !st?.loaded || list.length >= MAX_FILES;
      const key = hidden + '|' + locked + '|' + list.map((f) => `${f.id}:${f.status}`).join(',');
      if (key === shown) return;
      shown = key;
      row.hidden = hidden || !list.length;
      row.replaceChildren(...list.map((entry) => chip(entry, st, locked)));
    }
    return { paint };
  }

  // The files of one turn, under its text: a thumbnail for a picture, a name for a text
  // file. A turn read back from the server carries `path`, so a reload still shows them.
  function appendTurn(message, turn) {
    if (!turn.attachments?.length) return;
    const row = document.createElement('span');
    row.className = 'desk-v1-agent-attach-sent';
    row.dataset.attachSent = '';
    for (const file of turn.attachments) {
      const node = document.createElement('span');
      node.className = 'desk-v1-agent-attach-chip';
      node.dataset.attachChip = file.name;
      if (file.kind === 'image' && file.path) {
        const link = document.createElement('a');
        const href = `/api/serve-image?path=${encodeURIComponent(file.path)}`;
        link.href = href;
        link.target = '_blank';
        link.rel = 'noopener';
        link.title = file.name;
        const img = document.createElement('img');
        img.src = href;
        img.alt = file.name;
        img.onerror = () => img.replaceWith(Object.assign(document.createElement('span'), { textContent: file.name }));
        link.append(img);
        node.append(link);
      } else {
        const label = document.createElement('span');
        label.className = 'desk-v1-agent-attach-name';
        label.textContent = file.name;
        node.append(label);
      }
      const note = file.viewable === false ? 'this engine could not open the picture'
        : file.truncated ? 'only the start was shown' : '';
      if (note) {
        const small = document.createElement('small');
        small.textContent = note;
        node.append(small);
      }
      row.append(node);
    }
    message.append(row);
  }

  window.DeskV1AgentAttach = { mount, appendTurn, files, blocked, sendable, clear, add, CHANGED };
})();
