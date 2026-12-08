// Campaign planning intake and the shared piece media actions.
(function () {
  function esc(s) { return window.esc ? window.esc(s) : String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

  function _fx() { return window.DeskV1Store.state(); }
  function _campaign(id) { return (_fx().campaigns || []).find((c) => c.id === id) || null; }
  function _channel(id) { return (_fx().channels || []).find((c) => c.id === id) || null; }
  function _family(id) { return _fx().families.find((family) => family.id === id); }

  // ── R1-W S4: the live routes ─────────────────────────────────────────────
  function _isLive() { return window.DeskV1Store.live(); }
  function _api(method, url, body) { return window.DeskV1Store.api(method, url, body); }
  function _pieceUrl(id) { return '/api/desk/pieces/' + encodeURIComponent(id); }

  // One write at a time per piece: a create-card's title edit, an upload and a
  // delete can be clicked faster than the route answers, and a PATCH that
  // overtakes the POST that makes the piece would 404. The chain never rejects
  // (each caller still gets its own result); a failed link does not block the
  // next one.
  const _chain = {};
  function _after(pieceId) { return _chain[pieceId] || Promise.resolve(); }
  function _queue(pieceId, fn) {
    const p = _after(pieceId).then(async () => {
      const fam = (_fx().families || []).find((f) => f.id === pieceId);
      if (fam && window.DeskV1SuggestionPieces) await window.DeskV1SuggestionPieces.ensure(fam);
      return fn();
    });
    _chain[pieceId] = p.catch(() => {});
    return p;
  }
  window.deskV1AfterPieceSaved = _after; // the piece page waits on it too
  window.deskV1QueuePiece = _queue;      // Studio's save-to-review runs through it

  // The material library and the existing-article list are server data (M22),
  // read when a What is opened live. The fixture's own are used in demo mode.
  // `error` is a real failure shown as one, never an empty library.
  const _mats = { for: null, into: null, promise: null, error: null };
  function _ensureMaterials(campaignId) {
    if (!_isLive()) return Promise.resolve();
    if (_mats.promise && _mats.for === campaignId && _mats.into === _fx()) return _mats.promise;
    _mats.for = campaignId;
    _mats.into = _fx();
    _mats.error = null;
    _mats.promise = _api('GET', '/api/desk/materials' + (campaignId ? '?campaign_id=' + encodeURIComponent(campaignId) : '')).then((m) => {
      const st = _fx();
      st.materialLibrary = (m && m.library) || { video: [], image: [] };
      st.projectMedia = (m && m.projects) || [];
      st.existingArticles = (m && m.articles) || [];
    }).catch((e) => { _mats.error = e && e.message ? e.message : String(e); });
    return _mats.promise;
  }

  let _seq = 0;
  function _uid() { return Date.now().toString(36) + (++_seq).toString(36); }

  // ── vocabulary ───────────────────────────────────────────────────────────
  const TYPES = [
    { id: 'article', kind: 'article', label: 'Article' },
    { id: 'video', kind: 'video', label: 'Video' },
    { id: 'image', kind: 'image', label: 'Image' },
  ];

  const SOURCES = window.DeskV1WhatAddModal.sources;
  const R2_8_NOTE = {
    record: 'Recording from the product opens in Studio (R2-8).',
    capture: 'Capturing from the product opens in Studio (R2-8).',
    online: 'Online sources (YouTube, Google Drive, Dropbox) open in Studio (R2-8).',
    create: 'Create new opens the storyboard in Studio (R2-8).',
    generate: 'Generate opens in Studio (R2-8). Abstract visuals only — never the product UI.',
    write: 'Write new opens the article writer (R2-8).',
  };

  // ── state — one What mount per campaign; survives its own repaints ───────
  const _states = new WeakMap();
  const _state = (campaign) => _states.get(campaign.intakeParams);
  let _cur = null; // the state of the mount currently on screen

  function _camp() { return _cur?.campaign; }
  function _isMounted() { return !!(_cur && _cur.el && _cur.el.isConnected && (!_cur.el.dataset.panel || _cur.el.dataset.panel === 'what')); }

  // ── commands ─────────────────────────────────────────────────────────────
  // An unnamed piece is named Video1, Post2, ... by the SERVER (mc/desk_piece_names.py).
  // Live, the create-card starts blank ("Naming…") and takes the server's name from
  // the POST response; demo mode has no server, so it applies the same rule locally.
  function _serialTitle(camp, kind) {
    return window.DeskV1PieceNames.next(_fx().families, camp.id, kind, camp.projectId);
  }

  function _addCreate(camp, type, plannedAt) {
    const st = _state(camp);
    const fam = {
      id: 'fam-new-' + _uid(), campaignId: camp.id, projectId: camp.projectId, plannedAt,
      kind: type.kind, title: '', assets: [], versions: [],
    };
    if (!_isLive()) fam.title = fam.defaultTitle = _serialTitle(camp, type.kind);
    const card = { id: 'create-' + _uid(), familyId: fam.id, source: null };
    DeskV1Store.write({
      label: `Added ${/^[aeiou]/i.test(type.label) ? 'an' : 'a'} ${type.label.toLowerCase()} piece`,
      apply: () => { _fx().families.push(fam); st.creates.unshift(card); _repaint(`[data-what-create="${card.id}"] [data-what-title]`); },
      unapply: () => {
        const arr = _fx().families; const i = arr.findIndex((f) => f.id === fam.id); if (i >= 0) arr.splice(i, 1);
        const j = st.creates.indexOf(card); if (j >= 0) st.creates.splice(j, 1);
      },
      repaint: () => _repaint(),
      request: () => _queue(fam.id, async () => {
        const saved = await _api('POST', '/api/desk/pieces', { id: fam.id, campaign_id: camp.id,
          project_id: camp.projectId, planned_at: plannedAt, kind: fam.kind });
        _takeServerName(card, fam, saved);
        return saved;
      }),
      undoRequest: () => _queue(fam.id, () => _api('DELETE', _pieceUrl(fam.id))),
    });
  }

  // The server's serial name for a piece created unnamed. A title typed while the
  // POST was in flight stays (its PATCH is queued behind this create).
  function _takeServerName(card, fam, saved) {
    if (!saved) return;
    fam.defaultTitle = saved.defaultTitle || null;
    if (fam.title) return;
    fam.title = saved.title || '';
    const input = document.querySelector(`[data-what-create="${card.id}"] [data-what-title]`);
    if (input && !input.value) input.value = fam.title;
  }

  function _removeCreate(camp, card) {
    const st = _state(camp);
    const fam = _family(card.familyId);
    const famIdx = _fx().families.indexOf(fam);
    const cardIdx = st.creates.indexOf(card);
    DeskV1Store.write({
      label: `Removed the new ${fam ? fam.kind : 'piece'}`,
      destructive: true,
      apply: () => {
        const i = _fx().families.indexOf(fam); if (i >= 0) _fx().families.splice(i, 1);
        const j = st.creates.indexOf(card); if (j >= 0) st.creates.splice(j, 1);
        _repaint();
      },
      unapply: () => {
        if (fam && famIdx >= 0) _fx().families.splice(Math.min(famIdx, _fx().families.length), 0, fam);
        st.creates.splice(Math.min(cardIdx, st.creates.length), 0, card);
      },
      repaint: () => _repaint(),
      request: () => (fam ? _queue(fam.id, () => _api('DELETE', _pieceUrl(fam.id))) : Promise.resolve(null)),
      undoRequest: () => (fam ? _queue(fam.id, () => _api('POST', '/api/desk/pieces',
        { id: fam.id, campaign_id: camp.id, project_id: camp.projectId, planned_at: fam.plannedAt,
          kind: fam.kind, title: fam.title })) : Promise.resolve(null)),
    });
  }

  // A title typed into a create-card. Demo mode keeps the plain local edit it
  // always was (no Undo toast per keystroke-commit); live also PATCHes it.
  function _renameCreate(fam, input) {
    const prev = fam.title;
    // Clearing the box restores the piece's serial name (Video1), not a placeholder.
    const next = input.value.trim() || fam.defaultTitle || prev;
    input.value = next;
    if (!_isLive()) { fam.title = next; return; }
    if (next === prev) return;
    const patch = (title) => () => _queue(fam.id, () => _api('PATCH', _pieceUrl(fam.id), { title }));
    DeskV1Store.write({
      label: `Renamed “${prev}”`,
      apply: () => { fam.title = next; },
      unapply: () => { fam.title = prev; },
      repaint: () => _repaint(),
      request: patch(next),
      undoRequest: patch(prev),
    });
  }

  // The card finishes into an ordinary list row once the piece has content.
  function _closeCreate(camp, card) {
    const st = _state(camp);
    const j = st.creates.indexOf(card);
    if (j >= 0) st.creates.splice(j, 1);
  }

  // The M21 call for one asset, and the server's own answer written back onto
  // the optimistic asset (its stored path and thumbnail URL). `upload` is a File
  // (multipart, saved under data/uploads); otherwise the asset must already be a
  // file under data/uploads (`asset.path`, a material-library file). An asset
  // with neither (a Studio source that has produced no file) is REFUSED here, so
  // the user is told it was not saved instead of seeing a thumbnail that is gone
  // on reload.
  function _assetRequest(fam, asset, upload, repaint) {
    return () => _queue(fam.id, async () => {
      let out;
      if (upload) {
        const fd = new FormData();
        fd.append('file', upload, upload.name || 'upload');
        fd.append('id', asset.id);
        fd.append('title', asset.title || upload.name || '');
        out = await _api('POST', _pieceUrl(fam.id) + '/assets', fd);
      } else if (asset.path) {
        out = await _api('POST', _pieceUrl(fam.id) + '/assets', { id: asset.id, path: asset.path, title: asset.title });
      } else {
        throw new Error('this source has not produced a file that can be saved yet');
      }
      const saved = ((out && out.assets) || []).find((a) => a.id === asset.id);
      if (!saved || !saved.path) throw new Error('the upload response did not return the attached media file; reload the piece to check its saved media');
      Object.assign(asset, { kind: saved.kind, title: saved.title, path: saved.path, src: saved.src, play: saved.play });
      if (upload) _mats.promise = null; // the file now sits in the library's Uploads folder
      if (repaint) repaint(); // the thumbnail is now the server's, not the local blob
      return out;
    });
  }
  function _assetUndo(fam, asset) {
    return () => _queue(fam.id, () => _api('DELETE', _pieceUrl(fam.id) + '/assets/' + encodeURIComponent(asset.id)));
  }

  function _attachAsset(camp, fam, asset, card, upload) {
    const st = _state(camp);
    const cardIdx = card ? st.creates.indexOf(card) : -1;
    DeskV1Store.write({
      label: `Added “${asset.title}” to “${fam.title}”`,
      apply: () => {
        fam.assets = (fam.assets || []).concat([asset]);
        if (card) _closeCreate(camp, card);
        _repaint();
      },
      unapply: () => {
        fam.assets = (fam.assets || []).filter((a) => a.id !== asset.id);
        if (card && cardIdx >= 0 && st.creates.indexOf(card) < 0) st.creates.splice(Math.min(cardIdx, st.creates.length), 0, card);
      },
      repaint: () => _repaint(),
      request: _assetRequest(fam, asset, upload, () => _repaint()),
      undoRequest: _assetUndo(fam, asset),
    });
  }

  function _pickExistingArticle(camp, fam, art, card) {
    const st = _state(camp);
    const cardIdx = st.creates.indexOf(card);
    const prev = { title: fam.title, wordCount: fam.wordCount, source: fam.source || null };
    const patch = (title, words, source) => () => _queue(fam.id, () => _api('PATCH', _pieceUrl(fam.id),
      { title, word_count: words == null ? null : words, source }));
    DeskV1Store.write({
      label: `Picked “${art.title}”`,
      apply: () => {
        fam.title = art.title; fam.wordCount = art.words; fam.source = { kind: 'article', ref: art.id };
        _closeCreate(camp, card); _repaint();
      },
      unapply: () => {
        fam.title = prev.title; fam.wordCount = prev.wordCount; fam.source = prev.source;
        if (st.creates.indexOf(card) < 0) st.creates.splice(Math.min(cardIdx, st.creates.length), 0, card);
      },
      repaint: () => _repaint(),
      request: patch(art.title, art.words, { kind: 'article', ref: art.id }),
      undoRequest: patch(prev.title, prev.wordCount, prev.source),
    });
  }

  // The piece leaves its create-card for the list the moment its storyboard
  // opens, so coming back shows it as a row (with its render status).
  function _openStoryboard(camp, fam) {
    const card = _state(camp).creates.find((c) => c.familyId === fam.id);
    if (card) _closeCreate(camp, card);
    window.DeskV1WhatAddModal.hide();
    window.DeskV1VideoOpen.open(fam, camp);
  }

  // ── repaint ──────────────────────────────────────────────────────────────
  function _repaint(focusSel) {
    if (!_isMounted()) return;
    const camp = _camp();
    if (!camp) return;
    _paint(_cur.el, camp);
    if (focusSel) { const f = _cur.el.querySelector(focusSel) || document.querySelector('[data-what-add-modal]')?.querySelector(focusSel); if (f) f.focus({ preventScroll: true }); }
  }

  // ── view ─────────────────────────────────────────────────────────────────
  function _libTilesHTML(kind) {
    const lib = (_fx().materialLibrary || {})[kind === 'video' ? 'video' : 'image'] || [];
    if (!_isLive()) {
      return lib.map((m) => `
        <button type="button" class="desk-v1-what-folder" data-what-folder="${esc(m.id)}">
          <img class="desk-v1-what-folder-thumb" src="${esc(m.thumb)}" alt="">
          <span class="desk-v1-what-folder-name">${esc(m.title)}</span>
          <span class="desk-v1-what-folder-count">${esc(m.files)} files</span>
        </button>`).join('');
    }
    if (_mats.error) return `<div class="desk-v1-what-later" data-what-lib-error>Could not load the material library: ${esc(_mats.error)}</div>`;
    const files = lib.flatMap((m) => (m.items || []).map((it) => ({ it, folder: m.title })));
    if (!files.length) return '<div class="desk-v1-what-later" data-what-lib-empty>The material library has no files yet. Upload one from this computer.</div>';
    return files.map(({ it, folder }) => `
        <button type="button" class="desk-v1-what-folder" data-what-libfile="${esc(it.path)}">
          ${it.src ? `<img class="desk-v1-what-folder-thumb" src="${esc(it.src)}" alt="">` : '<span class="desk-v1-what-folder-thumb desk-v1-what-thumb-blank" aria-hidden="true">▶</span>'}
          <span class="desk-v1-what-folder-name">${esc(it.title)}</span>
          <span class="desk-v1-what-folder-count">${esc(folder)}</span>
        </button>`).join('');
  }

  function _uploadBodyHTML(kind) {
    return `<div class="desk-v1-what-upload">
      <div class="desk-v1-what-dropzone" data-what-dropzone tabindex="0" role="group" aria-label="Drop a file here">
        <div class="desk-v1-what-dropzone-text">Drop ${kind === 'video' ? 'a video' : 'an image'} here</div>
        <button type="button" class="btn-secondary" data-what-browse>Browse this computer</button>
        <input type="file" class="desk-v1-what-file" data-what-file accept="${kind === 'video' ? window.DeskV1MediaFormats.videoAccept : 'image/*'}" hidden>
      </div>
      <div class="desk-v1-what-lib-title">Material library</div>
      <div class="desk-v1-what-lib" data-what-lib>${_libTilesHTML(kind)}</div>
      ${_isLive() && window.DeskV1ProjectMedia ? window.DeskV1ProjectMedia.html() : ''}
    </div>`;
  }

  function _browseBodyHTML() {
    const arts = _fx().existingArticles || [];
    if (_isLive() && _mats.error) return `<div class="desk-v1-what-later" data-what-lib-error>Could not load existing articles: ${esc(_mats.error)}</div>`;
    if (_isLive() && !arts.length) return '<div class="desk-v1-what-later" data-what-lib-empty>No other articles in the Desk yet.</div>';
    return `<div class="desk-v1-what-browse" data-what-browse-list>${arts.map((a) => `
      <button type="button" class="desk-v1-what-existing" data-what-existing="${esc(a.id)}">
        <span class="desk-v1-what-existing-title">${esc(a.title)}</span>
        <span class="desk-v1-what-existing-meta">${esc(a.words)} words</span>
      </button>`).join('')}</div>`;
  }

  function _createHTML(card, fam, camp) {
    const kind = fam.kind;
    const srcList = SOURCES[kind];
    let bodyHTML = '';
    if (srcList && !card.source) {
      bodyHTML = window.DeskV1WhatAddModal.choicesHTML(kind);
    } else if (srcList) {
      const src = srcList.find((s) => s.id === card.source);
      const changeSource = '<button type="button" class="desk-v1-what-change" data-what-change-source>Change source</button>';
      const chip = `<div class="desk-v1-what-chiprow"><span class="desk-v1-what-chip" data-what-chip>${esc(src ? src.label : card.source)}</span>${changeSource}</div>`;
      let inner;
      if (card.source === 'upload' || card.source === 'library') inner = _uploadBodyHTML(kind);
      else if (card.source === 'import') inner = window.DeskV1WhatArticleImport.html();
      else if (card.source === 'browse') inner = _browseBodyHTML();
      else {
        const studioBody = window.DeskV1Studio ? window.DeskV1Studio.sourceBodyHTML(card.source, { card, fam, camp }) : null;
        inner = studioBody || `<div class="desk-v1-what-later" data-what-later>${esc(R2_8_NOTE[card.source] || 'Opens in Studio (R2-8).')}</div>`;
      }
      bodyHTML = chip + inner;
    }
    return `<div class="desk-v1-what-create" data-what-create="${esc(card.id)}" data-family-id="${esc(fam.id)}" data-kind="${esc(kind)}" data-source="${esc(card.source || '')}">
      <div class="desk-v1-what-create-head">
        <label class="desk-v1-what-kind" for="what-name-${esc(card.id)}">Name</label>
        <input id="what-name-${esc(card.id)}" maxlength="200" type="text" class="desk-v1-what-create-title" data-what-title value="${esc(fam.title)}" placeholder="Naming…" aria-label="Title of the new ${esc(kind)}">
      </div>
      ${bodyHTML}
      <button type="button" class="desk-v1-what-create-x" data-what-remove>Discard this draft</button>
    </div>`;
  }

  function contextHTML(camp, plannedAt) {
    const day = plannedAt && window.DeskV1CalendarDates.dayKey(new Date(plannedAt));
    return `<p data-intake-context>${esc(camp.plan?.title || (camp.id ? 'Campaign' : 'No campaign'))}
      ${day ? ` · <time datetime="${esc(day)}">${esc(day)}</time>` : ''}</p>`;
  }

  // The article writer (frame 12) takes the list's place inside the campaign
  // frame; Save / Back return to the list.
  function _paintWriter(el, camp, st) {
    const fam = _family(st.writer.familyId);
    if (!fam || !window.DeskV1Studio) { st.writer = null; return false; }
    el.innerHTML = `<div class="desk-v1-what" data-what>${contextHTML(camp, st.plannedAt)}
      ${window.DeskV1Studio.writerHTML(fam, camp, st.writer.tab, { backLabel: 'Back to draft',
        provenance: camp.id ? undefined : '' })}</div>`;
    window.DeskV1Studio.wireWriter(el.querySelector('[data-writer]'), fam, camp, st.writer.tab, {
      onTab: (i) => { st.writer.tab = i; _repaint(`[data-writer-tab="${i}"]`); },
      onBack: () => { st.writer = null; _repaint(); },
      onSave: () => {
        let undoMark = null;
        const bodyBefore = fam.body || '';
        const bodyNext = fam.draft.tabs[st.writer.tab].body;
        DeskV1Store.write({
          label: `Saved “${fam.title}” to Posts`,
          apply: () => { fam.body = bodyNext; undoMark = window.DeskV1Studio.markInReview(fam); st.writer = null; _repaint(); },
          unapply: () => { fam.body = bodyBefore; if (undoMark) undoMark(); },
          repaint: () => _repaint(),
          request: async () => { await _queue(fam.id, () => _api('PATCH', _pieceUrl(fam.id), { body: bodyNext })); return window.DeskV1Studio.persistInReview(fam, undoMark); },
          undoRequest: async () => { await _queue(fam.id, () => _api('PATCH', _pieceUrl(fam.id), { body: bodyBefore })); return window.DeskV1Studio.persistInReview(fam, undoMark, true); },
        });
      },
    });
    if (window.DeskV1ArticleMedia) window.DeskV1ArticleMedia.wire(el.querySelector('[data-writer]'), fam.draft.tabs[st.writer.tab]);
    return true;
  }

  function _paint(el, camp) {
    const st = _state(camp);
    if (st.writer && _paintWriter(el, camp, st)) { window.DeskV1WhatAddModal.hide(); return; }
    const active = st.creates.map((c) => ({ c, f: _family(c.familyId) })).find((x) => x.f);
    el.innerHTML = `<div class="desk-v1-what" data-what>${contextHTML(camp, st.plannedAt)}
      <button type="button" class="btn-secondary" data-intake-back>Back</button></div>`;
    el.querySelector('[data-intake-back]').onclick = window.deskV1Back;
    if (active) {
      const modal = window.DeskV1WhatAddModal.render(active.f.kind,
        contextHTML(camp, st.plannedAt) + _createHTML(active.c, active.f, camp),
        () => { _closeCreate(camp, active.c); _repaint(); }, el);
      _wireCreates(modal, camp, st);
    } else window.DeskV1WhatAddModal.hide(true);
  }

  // ── wiring ───────────────────────────────────────────────────────────────
  function _attachFromFile(camp, fam, card, file, kind) {
    const error = window.DeskV1MediaFormats.error(file, kind);
    if (error) { DeskV1Kit.toast(error); return; }
    const isImg = kind === 'image' || /^image\//.test(file.type || '');
    const src = isImg && typeof URL !== 'undefined' && URL.createObjectURL ? URL.createObjectURL(file) : null;
    _attachAsset(camp, fam, { id: 'asset-' + _uid(), kind: kind === 'video' ? 'video' : 'image', title: file.name || 'Upload', src }, card, file);
  }

  function _wireCreates(el, camp, st) {
    // create-cards
    el.querySelectorAll('[data-what-create]').forEach((cardEl) => {
      const card = st.creates.find((c) => c.id === cardEl.dataset.whatCreate);
      const fam = _family(cardEl.dataset.familyId);
      if (!card || !fam) return;
      const title = cardEl.querySelector('[data-what-title]');
      title.onchange = () => _renameCreate(fam, title);
      cardEl.querySelector('[data-what-remove]').onclick = () => _removeCreate(camp, card);
      cardEl.querySelectorAll('[data-what-source]').forEach((b) => b.onclick = () => {
        card.source = b.dataset.whatSource;
        // Write new opens the article writer, Create new the storyboard: each
        // is a page of its own, not a body inside the card.
        if (card.source === 'write' && window.DeskV1Studio) { _closeCreate(camp, card); st.writer = { familyId: fam.id, tab: 0 }; _repaint(); return; }
        if (card.source === 'create' && typeof window.deskV1Nav === 'function') { _openStoryboard(camp, fam); return; }
        if (_isLive() && ['upload', 'library', 'browse'].includes(card.source)) {
          _ensureMaterials(camp.id).then(() => _repaint('[data-what-change-source]'));
          return;
        }
        _repaint('[data-what-change-source]');
      });
      const done = () => {
        _closeCreate(camp, card);
        _repaint();
      };
      if (card.source === 'import') window.DeskV1WhatArticleImport.wire(cardEl, { fam, camp }, done);
      if (window.DeskV1Studio) {
        window.DeskV1Studio.wireSourceBody(cardEl, { card, fam, camp }, {
          attach: (asset) => _attachAsset(camp, fam, asset, card),
          repaint: () => _repaint(),
          openStoryboard: () => _openStoryboard(camp, fam),
        });
      }
      const change = cardEl.querySelector('[data-what-change-source]');
      if (change) change.onclick = () => { card.source = null; _repaint(`[data-what-create="${card.id}"] [data-what-source]`); };

      // Upload body
      const file = cardEl.querySelector('[data-what-file]');
      const browse = cardEl.querySelector('[data-what-browse]');
      if (browse && file) browse.onclick = () => file.click();
      if (file) file.onchange = () => { if (file.files && file.files[0]) _attachFromFile(camp, fam, card, file.files[0], fam.kind); };
      const zone = cardEl.querySelector('[data-what-dropzone]');
      if (zone) {
        ['dragenter', 'dragover'].forEach((t) => zone.addEventListener(t, (e) => { e.preventDefault(); zone.classList.add('pd-drop-hover'); }));
        zone.addEventListener('dragleave', () => zone.classList.remove('pd-drop-hover'));
        zone.addEventListener('drop', (e) => {
          e.preventDefault(); zone.classList.remove('pd-drop-hover');
          const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
          if (f) _attachFromFile(camp, fam, card, f, fam.kind);
        });
      }
      cardEl.querySelectorAll('[data-what-libfile]').forEach((b) => b.onclick = () => {
        const lib = (_fx().materialLibrary || {})[fam.kind === 'video' ? 'video' : 'image'] || [];
        const it = lib.flatMap((m) => m.items || []).find((x) => x.path === b.dataset.whatLibfile);
        if (it) _attachAsset(camp, fam, { id: 'asset-' + _uid(), kind: it.kind, title: it.title, path: it.path, src: it.src }, card);
      });
      if (window.DeskV1ProjectMedia) window.DeskV1ProjectMedia.mount(cardEl.querySelector('[data-project-media]'), {
        summaries: _fx().projectMedia || [], kinds: [fam.kind === 'video' ? 'video' : 'image'],
        onPick: (it) => _attachAsset(camp, fam, { id: 'asset-' + _uid(), kind: it.kind, title: it.title, path: it.path, src: it.src }, card),
      });
      cardEl.querySelectorAll('[data-what-folder]').forEach((b) => b.onclick = () => {
        const lib = (_fx().materialLibrary || {})[fam.kind === 'video' ? 'video' : 'image'] || [];
        const m = lib.find((x) => x.id === b.dataset.whatFolder);
        if (m) _attachAsset(camp, fam, { id: 'asset-' + _uid(), kind: fam.kind === 'video' ? 'video' : 'image', title: m.title, src: m.thumb }, card);
      });
      // Browse existing (article)
      cardEl.querySelectorAll('[data-what-existing]').forEach((b) => b.onclick = () => {
        const art = (_fx().existingArticles || []).find((a) => a.id === b.dataset.whatExisting);
        if (art) _pickExistingArticle(camp, fam, art, card);
      });
    });

  }

  // The two source rows always head the ＋ Add media menu (Ron 2026-10-31),
  // above however many library files follow.
  const _MEDIA_SOURCES = [
    { id: '__computer', label: 'From this computer…' },
    { id: '__projects', label: 'From your projects…' },
  ];
  function _pickMediaSource(id, fam, onDone) {
    if (id === '__computer') { window.DeskV1LocalUpload.open(fam, (asset, file) => _addMedia(fam, asset, onDone, file)); return true; }
    if (id === '__projects') { window.DeskV1LibraryPicker.open({ kinds: [fam.kind === 'video' ? 'video' : 'image'], onPick: (it) => _addMedia(fam, { id: 'asset-' + _uid(), kind: it.kind, title: it.title, path: it.path, src: it.src }, onDone) }); return true; }
    return false;
  }

  // ── `＋ Add media`: pick a Material library folder (rows and the piece page) ─
  // `onDone` repaints whichever surface opened it.
  function openAddMedia(triggerEl, fam, onDone) {
    if (_isLive()) {
      _ensureMaterials(fam.campaignId).then(() => _openAddMediaLive(triggerEl, fam, onDone));
      return;
    }
    const lib = _fx().materialLibrary || {};
    const isVideo = fam.kind === 'video';
    const folders = (isVideo ? lib.video : lib.image) || [];
    const items = _MEDIA_SOURCES.concat(folders.map((m) => ({ id: m.id, label: `${m.title} (${m.files})` })));
    DeskV1Kit.addToMenu(triggerEl, items, (id) => {
      if (_pickMediaSource(id, fam, onDone)) return;
      const m = folders.find((x) => x.id === id);
      if (!m) return;
      const asset = { id: 'asset-' + _uid(), kind: isVideo ? 'video' : 'image', title: m.title, src: m.thumb };
      _addMedia(fam, asset, onDone);
    }, { noAppendNew: true });
  }

  function _addMedia(fam, asset, onDone, upload) {
    const repaint = () => { if (onDone) onDone(); };
    return DeskV1Store.write({
      label: `Added “${asset.title}” to “${fam.title}”`,
      apply: () => { fam.assets = (fam.assets || []).concat([asset]); repaint(); },
      unapply: () => { fam.assets = (fam.assets || []).filter((a) => a.id !== asset.id); },
      repaint,
      request: _assetRequest(fam, asset, upload, repaint),
      undoRequest: _assetUndo(fam, asset),
    });
  }

  // Live: the menu lists the library's FILES (a piece carries files), each one
  // an M21 attach by path. A failed materials read is said, not shown as empty.
  function _openAddMediaLive(triggerEl, fam, onDone) {
    if (_mats.error) DeskV1Kit.toast(`Could not load the material library: ${_mats.error}`);
    const lib = _fx().materialLibrary || {};
    const files = (_mats.error ? [] : ((fam.kind === 'video' ? lib.video : lib.image) || []))
      .flatMap((m) => (m.items || []).map((it) => ({ it, folder: m.title })));
    DeskV1Kit.addToMenu(triggerEl, _MEDIA_SOURCES.concat(files.map(({ it, folder }) => ({ id: it.path, label: `${folder} / ${it.title}` }))), (path) => {
      if (_pickMediaSource(path, fam, onDone)) return;
      const hit = files.find((x) => x.it.path === path);
      if (!hit) return;
      _addMedia(fam, { id: 'asset-' + _uid(), kind: hit.it.kind, title: hit.it.title, path: hit.it.path, src: hit.it.src }, onDone);
    }, { noAppendNew: true });
  }

  // MC-1024: Studio's `Use in a campaign`. A library item Studio made becomes a
  // piece of its own in the campaign's What (one piece, one asset), the same two
  // writes a create-card's library pick makes (M14 create, M21 attach by path).
  // Live needs the item's FILE: an item with none is refused here, before the
  // piece is made, so no empty piece is left behind. Resolves true once written.
  async function useLibraryItem(campaignId, item) {
    const camp = _campaign(campaignId);
    if (!camp || !item) return false;
    const kind = item.kind === 'video' ? 'video' : 'image';
    if (_isLive() && !item.path) {
      DeskV1Kit.toast(`“${item.title}” has no saved file yet, so it cannot be added to a campaign.`);
      return false;
    }
    const fam = { id: 'fam-new-' + _uid(), campaignId: camp.id, kind, title: item.title, assets: [], versions: [] };
    const asset = { id: 'asset-' + _uid(), kind, title: item.title, path: item.path || undefined, src: item.src || null };
    const r = await DeskV1Store.write({
      label: `Added “${item.title}” to “${(camp.plan && camp.plan.title) || 'the campaign'}”`,
      apply: () => { fam.assets = [asset]; _fx().families.push(fam); _repaint(); },
      unapply: () => { const i = _fx().families.indexOf(fam); if (i >= 0) _fx().families.splice(i, 1); },
      repaint: () => _repaint(),
      request: async () => {
        await _queue(fam.id, () => _api('POST', '/api/desk/pieces', { id: fam.id, campaign_id: camp.id, kind, title: fam.title }));
        return _assetRequest(fam, asset, null, () => _repaint())();
      },
      undoRequest: () => _queue(fam.id, () => _api('DELETE', _pieceUrl(fam.id))),
    });
    return !!(r && r.ok);
  }
  // Studio saves a file into the library behind this campaign's cached read.
  function invalidateMaterials() { _mats.promise = null; }

  // ── entry ────────────────────────────────────────────────────────────────
  function mount(el, params, scope, plannedAt, family) {
    let st = _states.get(params);
    const fresh = !st;
    if (fresh) {
      st = { campaign: { ...scope, intakeParams: params }, plannedAt, creates: [],
        writer: family ? { familyId: family.id, tab: 0 } : null };
      _states.set(params, st);
    }
    st.el = el;
    _cur = st;
    const type = TYPES.find((item) => item.kind === params.kind);
    if (fresh && !family && type) _addCreate(st.campaign, type, plannedAt);
    else _paint(el, st.campaign);
  }

  window.deskV1WhatEditArticle = (fam) => {
    window.deskV1Nav('intake', { campaignId: fam.campaignId, projectId: fam.projectId, familyId: fam.id, kind: 'article' });
  };
  window.DeskV1WhatIntake = { mount };
  window.deskV1RepaintWhat = _repaint;
  window.deskV1WhatAddMedia = openAddMedia;
  window.deskV1WhatUseLibraryItem = useLibraryItem;
  window.deskV1WhatInvalidateMaterials = invalidateMaterials;
})();
