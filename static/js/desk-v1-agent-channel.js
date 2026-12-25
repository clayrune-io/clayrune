// MC-1151 P4b: the Agent listings screen (spec docs/desk_v1/AGENT_CHANNEL_SPEC.md section 7).
// State, server calls and events. The HTML is built by desk-v1-agent-channel-cards.js,
// -editor.js and -report.js; the campaign's entry link is -entry.js. Window-bridged, no `import`.
//
// Every status on screen is the server's read (mc/desk_agent_listing_view.py). Nothing
// here decides that a listing applies, is ready, was submitted or is live. What a person
// types stays in `st.forms` until the server has it, so a refused or stale save loses nothing.
(function () {
  const NS = window.DeskV1AgentChannel = window.DeskV1AgentChannel || {};
  const states = new Map();   // campaign id -> screen state, kept while the page lives

  NS.esc = (value) => window.esc(String(value == null ? '' : value));
  NS.itemKey = (surfaceId, artifactId) => `${surfaceId}~${artifactId || ''}`;
  NS.domId = (key) => String(key).replace('~', '-');

  // Stored text is data: a link is made only for http and https.
  NS.safeUrl = function (value) {
    const text = String(value == null ? '' : value);
    if (!/^https?:\/\//i.test(text)) return '';
    try { return /^https?:$/.test(new URL(text).protocol) ? text : ''; } catch (e) { return ''; }
  };
  NS.linkHTML = function (value) {
    const url = NS.safeUrl(value);
    if (!url) return `<span class="desk-v1-al-url">${NS.esc(value)}</span>`;
    return `<a class="desk-v1-al-url" href="${NS.esc(url)}" target="_blank" rel="noopener noreferrer" data-act="open-url" data-fid="url:${NS.esc(url)}">${NS.esc(url)}</a>`;
  };

  NS.base = (pid, cid) => `/api/desk/agent-listings/${encodeURIComponent(pid)}/${encodeURIComponent(cid)}`;

  function stateFor(cid, pid) {
    let st = states.get(cid);
    if (!st || st.pid !== pid) {
      st = { cid, pid, data: null, loadError: '', busy: '', open: null, conflict: false, notes: {}, fallback: {},
        forms: { facts: {}, drafts: {}, evidence: {}, outcome: {} }, opened: new Set(), root: null };
      states.set(cid, st);
    }
    return st;
  }

  NS.find = function (st, key) {
    const [surfaceId, artifactId] = String(key).split('~');
    const surface = st.data && st.data.surfaces.find((s) => s.surface_id === surfaceId);
    const item = surface && surface.items.find((i) => (i.artifact_id || '') === artifactId);
    return surface && item ? { surface, item, key } : null;
  };

  // What the editor shows: what was typed, else the draft, else the recorded facts.
  NS.values = function (st, found) {
    const typed = (st.forms.drafts[found.key] || {}).fields || {};
    const draft = found.item.draft;
    const out = {};
    for (const f of found.surface.fields) {
      out[f.name] = typed[f.name] !== undefined ? typed[f.name]
        : draft ? (draft.fields[f.name] || '') : (found.item.prefill[f.name] || '');
    }
    return out;
  };
  NS.cited = function (st, found, name) {
    const typed = (st.forms.drafts[found.key] || {}).evidence || {};
    if (typed[name]) return typed[name];
    const draft = found.item.draft;
    return (draft && draft.field_evidence[name]) || [];
  };
  NS.dirty = function (st, found) {
    const draft = found.item.draft;
    if (!draft) return false;
    const values = NS.values(st, found);
    return found.surface.fields.some((f) => values[f.name] !== (draft.fields[f.name] || '') ||
      [...NS.cited(st, found, f.name)].sort().join() !== [...(draft.field_evidence[f.name] || [])].sort().join());
  };

  // ── painting ─────────────────────────────────────────────────────────────
  function paint(st, focus) {
    const root = st.root;
    if (!root || !root.isConnected) return;
    const active = document.activeElement;
    const keep = root.contains(active) ? { fid: active.dataset.fid, from: active.selectionStart, to: active.selectionEnd } : null;
    root.innerHTML = NS.pageHTML(st);
    root.setAttribute('aria-busy', st.busy ? 'true' : 'false');
    const fid = focus || (keep && keep.fid);
    const node = fid && root.querySelector(`[data-fid="${CSS.escape(fid)}"]`);
    if (!node) return;
    node.focus({ preventScroll: !focus });
    if (!focus && keep.from != null && node.setSelectionRange) { try { node.setSelectionRange(keep.from, keep.to); } catch (e) { /* not a text control */ } }
    if (focus) node.scrollIntoView({ block: 'center' });
  }

  // A slow answer must not put an older checklist back on screen.
  function adopt(st, view) {
    const have = st.data && st.data.checklist;
    if (have && (!view.checklist || view.checklist.revision < have.revision)) return;
    st.data = view;
  }

  const message = (err) => (err && err.body && err.body.message) || (err && err.message) || 'The request failed.';
  NS.note = (st, key, tone, text) => { st.notes[key] = { tone, text }; };

  async function load(st) {
    try { adopt(st, await window.DeskV1Store.api('GET', NS.base(st.pid, st.cid))); st.loadError = ''; }
    catch (e) { st.loadError = message(e); }
    paint(st);
  }

  // One write at a time. `where` names the place a failure is reported. A stale checklist
  // is never retried: the typed text stays and the person chooses when to load.
  async function write(st, where, method, path, body) {
    if (st.busy) return null;
    st.busy = where;
    delete st.notes[where];
    paint(st);
    let failed = false;
    try {
      const view = await window.DeskV1Store.api(method, NS.base(st.pid, st.cid) + path, body);
      adopt(st, view);
      return view;
    } catch (e) {
      refused(st, where, e.body, message(e));
      failed = true;
      return null;
    } finally {
      st.busy = '';
      paint(st);
      // The button pressed can be a screen away from where the reason is written.
      if (failed) show(st, where);
    }
  }

  function show(st, where) {
    const node = st.root && st.root.querySelector(`[data-msg="${CSS.escape(where)}"]`);
    if (node) node.scrollIntoView({ block: 'center' });
  }

  function refused(st, where, body, text) {
    if (body && body.error === 'revision_conflict') {
      st.conflict = true;
      NS.note(st, where, 'warn', 'Nothing was saved: the checklist changed. What you typed is still here.');
      return;
    }
    NS.note(st, where, 'error', `Not saved. ${text}`);
  }

  const revision = (st) => st.data.checklist.revision;

  // ── product facts ────────────────────────────────────────────────────────
  const ARTIFACT_KEYS = ['id', 'kind', 'name', 'public_url', 'identity', 'version'];
  const plainArtifact = (a) => Object.fromEntries(ARTIFACT_KEYS.filter((k) => a[k]).map((k) => [k, a[k]]));

  async function saveArtifacts(st, list, after) {
    const view = await write(st, 'facts', 'PUT', '/artifacts', { checklist_revision: revision(st), artifacts: list });
    if (view) { after(); paint(st); }
  }

  function saveFact(st) {
    const form = st.forms.facts;
    const next = { kind: form.kind || st.data.artifact_kinds[0], name: form.name || '', public_url: form.public_url || '',
      identity: form.identity || '', version: form.version || '' };
    const list = st.data.artifacts.map(plainArtifact);
    const at = list.findIndex((a) => a.id === form.id);
    const entry = plainArtifact(Object.assign(next, at >= 0 ? { id: form.id } : {}));
    if (at >= 0) list[at] = entry; else list.push(entry);
    return saveArtifacts(st, list, () => { st.forms.facts = {}; });
  }

  function removeFact(st, id) {
    const artifact = st.data.artifacts.find((a) => a.id === id);
    if (!artifact) return;
    window.DeskV1Kit.openConfirmSheet({
      title: `Remove ${artifact.name}?`,
      body: 'Listings you started for it keep their drafts and your reports. They can no longer be copied.',
      confirmLabel: 'Remove',
      onConfirm: () => saveArtifacts(st, st.data.artifacts.filter((a) => a.id !== id).map(plainArtifact),
        () => { if (st.forms.facts.id === id) st.forms.facts = {}; }),
    });
  }

  // ── listings ─────────────────────────────────────────────────────────────
  async function openEditor(st, key) {
    let found = NS.find(st, key);
    if (!found) return;
    if (st.open === key) { st.open = null; paint(st, `open:${key}`); return; }
    if (!found.item.entry_id) {
      const view = await write(st, key, 'POST', '/entries',
        { surface_id: found.surface.surface_id, artifact_id: found.item.artifact_id });
      if (!view) return;
      found = NS.find(st, key);
      if (!found) return;
    }
    st.open = key;
    paint(st, `f:${key}:${found.surface.fields[0].name}`);
  }

  async function prepare(st, key) {
    const found = NS.find(st, key);
    if (!found) return;
    const fields = NS.values(st, found);
    const cited = {};
    for (const f of found.surface.fields) { const ids = NS.cited(st, found, f.name); if (ids.length) cited[f.name] = ids; }
    delete st.fallback[key];
    const sent = Object.assign({}, st.forms.drafts[key]);
    const view = await write(st, key, 'POST', '/drafts',
      { checklist_revision: revision(st), entry_id: found.item.entry_id, fields, field_evidence: cited });
    if (!view) return;
    // Every edit makes a new object, so a change made while this was saving is kept.
    const now = st.forms.drafts[key] || {};
    if (now.fields === sent.fields && now.evidence === sent.evidence) delete st.forms.drafts[key];
    NS.note(st, key, view.result === 'pass' ? 'ok' : 'warn',
      view.result === 'pass' ? 'Draft saved. It passed the check.' : 'Draft saved. The check held it; the reasons are listed below.');
    paint(st, `result:${key}`);
  }

  async function recheck(st, key) {
    const found = NS.find(st, key);
    if (!found || !found.item.draft) return;
    const view = await write(st, key, 'POST', `/drafts/${encodeURIComponent(found.item.draft.id)}/recheck`,
      { checklist_revision: revision(st) });
    if (view) paint(st, `result:${key}`);
  }

  async function answer(st, key, requirement, value) {
    const found = NS.find(st, key);
    if (!found) return;
    await write(st, key, 'PUT', '/requirements', { checklist_revision: revision(st), surface_id: found.surface.surface_id,
      artifact_id: found.item.artifact_id, answers: { [requirement]: value } });
  }

  // Save the person's own evidence for one field and tick it there.
  async function saveEvidence(st, key, name, excerpt, sourceUrl) {
    const view = await write(st, key, 'POST', '/evidence', { checklist_revision: revision(st), excerpt,
      source_url: sourceUrl, source_kind: 'owner_provided', field_bindings: [name] });
    if (!view) return null;
    const draft = st.forms.drafts[key] = st.forms.drafts[key] || {};
    draft.evidence = Object.assign({}, draft.evidence, { [name]: [...NS.cited(st, NS.find(st, key), name), view.evidence_id] });
    return view;
  }

  // "This is my address": the address is its own excerpt and its own page.
  async function myAddress(st, key, name) {
    const found = NS.find(st, key);
    const known = found && found.item.addresses[name];
    if (!known) return;
    if (!await saveEvidence(st, key, name, known.value, known.value)) return;
    NS.note(st, key, 'ok', 'Saved as your address. Prepare the draft to check it.');
    paint(st, `f:${key}:${name}`);
  }

  async function addEvidence(st, key, name) {
    const found = NS.find(st, key);
    if (!found) return;
    const slot = `${key}:${name}`;
    const form = st.forms.evidence[slot] || {};
    const view = await saveEvidence(st, key, name, form.excerpt || '', form.source_url || '');
    if (!view) return;
    if ((st.forms.evidence[slot] || form) === form) { delete st.forms.evidence[slot]; st.opened.delete(`add:${slot}`); }
    NS.note(st, key, 'ok', 'Evidence saved and ticked for this field. Prepare the draft to check it.');
    paint(st, `ev:${slot}:${view.evidence_id}`);
  }

  // ── copy and download: the exact bytes the export route returns ──────────
  async function exportBytes(st, key) {
    const found = NS.find(st, key);
    const draft = found && found.item.draft;
    if (!draft) return null;
    delete st.notes[key];
    delete st.fallback[key];
    const url = `${NS.base(st.pid, st.cid)}/drafts/${encodeURIComponent(draft.id)}/export?content_hash=${encodeURIComponent(draft.content_hash)}`;
    let res;
    try { res = await fetch(url, { cache: 'no-store' }); }
    catch (e) { NS.note(st, key, 'error', `Nothing was copied. Could not reach the server: ${e.message}`); paint(st); return null; }
    if (res.ok) return { found, draft, bytes: await res.arrayBuffer() };
    let body = null;
    try { body = await res.json(); } catch (e) { /* not JSON: the status says enough */ }
    NS.note(st, key, 'error', `Nothing was copied. ${(body && body.message) || `HTTP ${res.status}`}`);
    await load(st);   // the status on screen is out of date
    return null;
  }

  async function copy(st, key) {
    const out = await exportBytes(st, key);
    if (!out) return;
    const text = new TextDecoder('utf-8', { ignoreBOM: true }).decode(out.bytes);
    try {
      await navigator.clipboard.writeText(text);
      NS.note(st, key, 'ok', `Copied draft ${out.draft.number}. Copying does not submit anything.`);
      paint(st);
    } catch (e) {
      st.fallback[key] = text;
      NS.note(st, key, 'error', 'The browser did not allow copying. Nothing was copied. Select the text below and copy it yourself.');
      paint(st, `fallback:${key}`);
      const box = st.root.querySelector(`[data-fid="${CSS.escape(`fallback:${key}`)}"]`);
      if (box) box.select();
    }
  }

  async function download(st, key) {
    const out = await exportBytes(st, key);
    if (!out) return;
    const surface = out.found.surface;
    const name = surface.surface_id === 'llms_txt' ? 'llms.txt'
      : `${surface.surface_id.replace(/_/g, '-')}.${({ json: 'json', markdown: 'md' })[surface.format] || 'txt'}`;
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([out.bytes], { type: 'text/plain' }));
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    NS.note(st, key, 'ok', `Downloaded ${name}, draft ${out.draft.number}. Nothing was submitted.`);
    paint(st);
  }

  // ── what the person did with it (passcode) ───────────────────────────────
  async function report(st, key) {
    const found = NS.find(st, key);
    if (!found || st.busy) return;
    const where = `report:${key}`;
    const form = st.forms.outcome[key] || {};
    const drafts = found.item.passed_drafts;
    const draft = drafts.find((d) => d.id === form.revision_id) || drafts[0];
    if (!draft) return;
    delete st.notes[where];
    if (typeof window.humanProofFetch !== 'function') { NS.note(st, where, 'error', 'The passcode prompt is not available.'); paint(st); return; }
    const payload = { checklist_revision: revision(st), entry_id: found.item.entry_id, revision_id: draft.id,
      content_hash: draft.content_hash, outcome: form.outcome || '', listing_url: form.listing_url || null,
      reason: form.reason || '', supersedes: form.supersedes || null };
    st.busy = where;
    let res = null;
    try {
      res = await window.humanProofFetch((typeof API_BASE === 'string' ? API_BASE : '') + NS.base(st.pid, st.cid) + '/outcomes',
        { method: 'POST', body: JSON.stringify(payload) },
        { title: 'Record your report', description: 'Re-enter your dashboard passcode to record what you did with this listing. Nothing is sent to the directory.', busyText: 'Saving…' });
    } finally { st.busy = ''; }
    if (res === null) NS.note(st, where, 'warn', 'Cancelled. Nothing was recorded.');
    else if (!res.ok) refused(st, where, res.body, (res.body && (res.body.message || res.body.error)) || `HTTP ${res.status}`);
    else { adopt(st, res.body); delete st.forms.outcome[key]; NS.note(st, where, 'ok', 'Your report was recorded.'); }
    paint(st, `save-report:${key}`);
    show(st, where);
  }

  // ── events ───────────────────────────────────────────────────────────────
  function jump(st, fid) {
    const node = st.root.querySelector(`[data-fid="${CSS.escape(fid)}"]`);
    if (node) { node.focus({ preventScroll: true }); node.scrollIntoView({ block: 'center' }); }
  }

  const ACTIONS = {
    'start': (st) => write(st, 'page', 'POST', '', {}),
    'retry': (st) => load(st),
    'load-new': async (st) => { st.conflict = false; st.notes = {}; await load(st); },
    'fact-save': (st) => saveFact(st),
    'fact-none': (st) => saveArtifacts(st, [], () => {}),
    'fact-edit': (st, d) => { const a = st.data.artifacts.find((x) => x.id === d.id); if (a) { st.forms.facts = plainArtifact(a); paint(st, 'fact:name'); } },
    'fact-cancel': (st) => { st.forms.facts = {}; paint(st, 'fact:name'); },
    'fact-remove': (st, d) => removeFact(st, d.id),
    'answer': (st, d) => answer(st, d.key, d.requirement, ({ true: true, false: false })[d.value] ?? null),
    'open': (st, d) => openEditor(st, d.key),
    'prepare': (st, d) => prepare(st, d.key),
    'recheck': (st, d) => recheck(st, d.key),
    'add-evidence': (st, d) => addEvidence(st, d.key, d.name),
    'my-address': (st, d) => myAddress(st, d.key, d.name),
    'copy': (st, d) => copy(st, d.key),
    'download': (st, d) => download(st, d.key),
    'report': (st, d) => report(st, d.key),
    'jump': (st, d) => jump(st, d.to),
  };

  function onClick(st, event) {
    const node = event.target.closest('[data-act]');
    if (!node || !st.root.contains(node)) return;
    if (node.dataset.act === 'open-url') {
      if (typeof window.openBrowserPane === 'function') { event.preventDefault(); window.openBrowserPane(node.getAttribute('href'), st.pid); }
      return;
    }
    const act = ACTIONS[node.dataset.act];
    if (act) act(st, node.dataset);
  }

  function onInput(st, event) {
    const node = event.target;
    const { form, key, name } = node.dataset;
    if (node.dataset.cite !== undefined) {
      const found = NS.find(st, key);
      if (!found) return;
      const ids = new Set(NS.cited(st, found, name));
      if (node.checked) ids.add(node.value); else ids.delete(node.value);
      const draft = st.forms.drafts[key] = st.forms.drafts[key] || {};
      draft.evidence = Object.assign({}, draft.evidence, { [name]: [...ids] });
    } else if (form === 'facts') st.forms.facts[name] = node.value;
    else if (form === 'draft') {
      const draft = st.forms.drafts[key] = st.forms.drafts[key] || {};
      draft.fields = Object.assign({}, draft.fields, { [name]: node.value });
    } else if (form === 'evidence') {
      const slot = node.dataset.slot;
      st.forms.evidence[slot] = Object.assign({}, st.forms.evidence[slot], { [name]: node.value });
    } else if (form === 'outcome') st.forms.outcome[key] = Object.assign({}, st.forms.outcome[key], { [name]: node.value });
    else return;
    // Typing never repaints; only the "changed since this draft" line follows it.
    if (form === 'draft') {   // the address line is only about the text it was given on
      const line = st.root.querySelector(`#al-${CSS.escape(NS.domId(key))}-${CSS.escape(name)} ~ [data-address]`);
      if (line) {
        const [judged, changed] = line.children;
        const current = node.value === judged.dataset.judged && judged.dataset.sameTicks === 'true';
        judged.hidden = !current;
        changed.hidden = current || !node.value;
      }
    }
    const found = key && NS.find(st, key);
    const stale = found && st.root.querySelector(`[data-unsaved="${CSS.escape(key)}"]`);
    if (stale) stale.hidden = !NS.dirty(st, found);
  }

  function render(el, params) {
    const camp = (window.DeskV1Store.state().campaigns || []).find((c) => c.id === params.campaignId);
    const say = (text) => { el.innerHTML = `<div class="desk-v1-stub-inline">${NS.esc(text)}</div>`; };
    if (!camp) return say('Campaign not found.');
    if (!window.DeskV1Store.live()) return say('Agent listings need the live Desk. The demo data has none.');
    if (!camp.projectId) return say('Choose a project for this campaign first.');
    const st = stateFor(camp.id, camp.projectId);
    const root = document.createElement('div');
    root.className = 'desk-v1-al';
    root.dataset.agentListings = camp.id;
    el.replaceChildren(root);
    st.root = root;
    root.addEventListener('click', (e) => onClick(st, e));
    root.addEventListener('input', (e) => onInput(st, e));
    root.addEventListener('change', (e) => onInput(st, e));
    // <details> does not bubble its toggle: capture it, so a repaint keeps it open.
    root.addEventListener('toggle', (e) => {
      const id = e.target.dataset && e.target.dataset.keep;
      if (id) { if (e.target.open) st.opened.add(id); else st.opened.delete(id); }
    }, true);
    paint(st);
    load(st);
  }

  window.deskV1RenderAgentListings = render;
})();
