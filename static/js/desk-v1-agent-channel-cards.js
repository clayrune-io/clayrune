// MC-1151 P4b: the Agent listings page, product facts and listing cards.
// HTML only; state and events are desk-v1-agent-channel.js. Window-bridged, no `import`.
// Every value from the server goes through `esc`; a state is always a word, never only a colour.
(function () {
  const NS = window.DeskV1AgentChannel = window.DeskV1AgentChannel || {};
  const e = (v) => NS.esc(v);

  const WORDS = {
    status: { applicable: 'Applies', needs_information: 'Needs information', not_applicable: 'Does not apply' },
    preparation: { needs_information: 'Needs information', draft: 'Draft', needs_changes: 'Needs changes',
      unreviewed: 'Unreviewed', ready_to_copy: 'Ready to copy' },
    outcome: { not_reported: 'Not reported', submitted: 'Submitted, user reported', listed: 'Listed, user reported',
      rejected: 'Rejected, user reported', withdrawn: 'Withdrawn, user reported' },
    answer: { confirmed: 'Confirmed', missing: 'Missing', not_answered: 'Not answered' },
    mark: { confirmed: '✓', missing: '✕', not_answered: '?' },
    kind: { mcp_server: 'MCP server', plugin: 'Plugin', skill: 'Skill', library: 'Library', app_integration: 'App integration' },
  };
  NS.words = WORDS;
  NS.word = (set, value) => (WORDS[set] || {})[value] || String(value);

  NS.noteHTML = function (st, where) {
    const note = st.notes[where];
    if (!note) return '';
    return `<div class="desk-v1-al-msg" data-tone="${e(note.tone)}" role="${note.tone === 'error' ? 'alert' : 'status'}" data-msg="${e(where)}">${e(note.text)}</div>`;
  };
  NS.button = function (act, fid, label, { data = {}, primary = false, pressed, disabled = false } = {}) {
    const attrs = Object.entries(data).map(([k, v]) => ` data-${k}="${e(v)}"`).join('');
    return `<button type="button" class="${primary ? 'btn-add' : 'btn-secondary'} desk-v1-al-btn" data-act="${e(act)}" data-fid="${e(fid)}"${attrs}${pressed === undefined ? '' : ` aria-pressed="${pressed}"`}${disabled ? ' disabled' : ''}>${e(label)}</button>`;
  };
  NS.detailsHTML = function (st, id, summary, body) {
    return `<details class="desk-v1-al-details" data-keep="${e(id)}"${st.opened.has(id) ? ' open' : ''}><summary data-fid="sum:${e(id)}">${e(summary)}</summary>${body}</details>`;
  };

  // ── product facts ──────────────────────────────────────────────────────
  function factsHTML(st) {
    const d = st.data;
    const busy = !!st.busy;
    const form = st.forms.facts;
    const rows = d.artifacts.map((a) => `<li class="desk-v1-al-fact" data-artifact="${e(a.id)}">
      <div><strong>${e(a.name)}</strong> <span class="desk-v1-al-dim">${e(NS.word('kind', a.kind))}${a.version ? `, version ${e(a.version)}` : ''}</span></div>
      <div>${NS.linkHTML(a.public_url)}</div>
      <div class="desk-v1-al-dim">${a.identity ? `Exact name: ${e(a.identity)}` : 'No exact name given'}</div>
      <div class="desk-v1-al-actions">${NS.button('fact-edit', `fact-edit:${a.id}`, 'Edit', { data: { id: a.id }, disabled: busy })}${NS.button('fact-remove', `fact-remove:${a.id}`, 'Remove', { data: { id: a.id }, disabled: busy })}</div>
    </li>`).join('');
    const none = !d.artifacts_declared
      ? `<p>You have not said what this product ships.</p><div class="desk-v1-al-actions">${NS.button('fact-none', 'fact-none', 'It ships nothing you can install', { disabled: busy })}</div>`
      : d.artifacts.length ? '' : '<p>You said this product ships nothing you can install.</p>';
    const input = (name, label, extra = '') => `<label class="desk-v1-al-label">${e(label)}
      <input type="text" data-form="facts" data-name="${name}" data-fid="fact:${name}" value="${e(form[name] || '')}" ${extra}></label>`;
    return `<section class="desk-v1-al-card" aria-labelledby="desk-v1-al-facts" data-facts>
      <h3 id="desk-v1-al-facts">What you ship</h3>
      ${none}
      <ul class="desk-v1-al-list">${rows}</ul>
      <fieldset class="desk-v1-al-fieldset">
        <legend>${form.id ? 'Change this item' : 'Add something you ship'}</legend>
        <label class="desk-v1-al-label">Kind <select data-form="facts" data-name="kind" data-fid="fact:kind">${d.artifact_kinds.map((k) =>
          `<option value="${e(k)}"${form.kind === k ? ' selected' : ''}>${e(NS.word('kind', k))}</option>`).join('')}</select></label>
        ${input('name', 'Name')}
        ${input('public_url', 'Public page or repository (https://)', 'inputmode="url"')}
        ${input('identity', 'Exact package, server or skill name (optional)')}
        ${input('version', 'Version (optional)')}
        <div class="desk-v1-al-actions">${NS.button('fact-save', 'fact-save', form.id ? 'Save changes' : 'Add', { primary: true, disabled: busy })}${form.id ? NS.button('fact-cancel', 'fact-cancel', 'Cancel') : ''}</div>
      </fieldset>
      ${NS.noteHTML(st, 'facts')}
    </section>`;
  }

  // The counts leave out listings that do not apply, so "none" is not "none started".
  NS.readinessLine = function (view) {
    const r = view.readiness;
    if (r.applicable) return `Listings started that apply: ${r.applicable}. Ready to copy: ${r.ready_to_copy}.`;
    const started = view.surfaces.some((s) => s.items.some((i) => i.entry_id));
    return started ? 'No started listing applies now.' : 'No listing started yet.';
  };

  // ── one listing ────────────────────────────────────────────────────────
  function requirementsHTML(st, key, item) {
    if (!item.requirements.length) return '';
    return `<ul class="desk-v1-al-reqs">${item.requirements.map((r) => {
      const ask = (value, label, pressed) => NS.button('answer', `ans:${key}:${r.key}:${value}`, label,
        { data: { key, requirement: r.key, value }, pressed, disabled: !!st.busy });
      return `<li class="desk-v1-al-req" data-state="${e(r.answer)}" data-requirement="${e(r.key)}">
        <div><span aria-hidden="true">${NS.words.mark[r.answer] || '?'}</span> <strong class="desk-v1-al-state">${e(NS.word('answer', r.answer))}</strong>: ${e(r.label)}</div>
        <div class="desk-v1-al-dim">${e(r.detail)}</div>
        ${r.derived ? '<div class="desk-v1-al-dim">Read from what you ship. Change it there.</div>'
          : `<div class="desk-v1-al-actions" role="group" aria-label="${e(`Your answer: ${r.label}`)}">${ask('true', 'I have this', r.answer === 'confirmed')}${ask('false', 'I do not have it', r.answer === 'missing')}${r.answer === 'not_answered' ? '' : ask('null', 'Clear answer')}</div>`}
      </li>`;
    }).join('')}</ul>`;
  }

  function artifactLine(st, surface, item) {
    if (surface.product_level || !item.artifact_id) return '';
    const a = st.data.artifacts.find((x) => x.id === item.artifact_id);
    return `<h4>${a ? `${e(a.name)} <span class="desk-v1-al-dim">${e(NS.word('kind', a.kind))}</span>` : 'An item you removed'}</h4>`;
  }

  // A listing that does not apply any more has no editor. Its draft is history.
  function keptDraftHTML(st, key, draft) {
    const body = `<pre class="desk-v1-al-preview" tabindex="0" data-fid="preview:${e(key)}" aria-label="Exact text">${e(draft.rendered_text)}</pre>`;
    return NS.detailsHTML(st, `kept:${key}`, `Read draft ${draft.number} (kept, cannot be copied)`, body);
  }

  function copyHTML(st, key, item) {
    if (!item.draft) return '';
    if (item.status === 'not_applicable') {
      return '<p class="desk-v1-al-dim">Copy is off: this listing does not apply.</p>';
    }
    if (item.draft.address_changed) {
      return '<p class="desk-v1-al-dim">Copy is off: an address in this draft is not one you have recorded now. Open the draft to fix it.</p>';
    }
    if (item.preparation !== 'ready_to_copy') {
      return '<p class="desk-v1-al-dim">Copy is off until the check passes this draft.</p>';
    }
    return `<div class="desk-v1-al-actions">${NS.button('copy', `copy:${key}`, `Copy draft ${item.draft.number}`, { data: { key }, primary: true, disabled: !!st.busy })}${NS.button('download', `download:${key}`, 'Download as a file', { data: { key }, disabled: !!st.busy })}</div>`;
  }

  function itemHTML(st, surface, item) {
    const key = NS.itemKey(surface.surface_id, item.artifact_id);
    const writable = item.status !== 'not_applicable' && (surface.product_level || st.data.artifacts.some((a) => a.id === item.artifact_id));
    const open = writable && st.open === key && item.entry_id;
    const label = open ? 'Close the draft' : item.draft ? 'Open the draft' : 'Write the listing';
    const fallback = writable ? st.fallback[key] : undefined;
    return `<div class="desk-v1-al-item" data-item="${e(key)}">
      ${artifactLine(st, surface, item)}
      <dl class="desk-v1-al-statuses">
        <div><dt>Applies</dt><dd data-status="${e(item.status)}">${e(NS.word('status', item.status))}</dd></div>
        <div><dt>Preparation</dt><dd data-preparation="${e(item.preparation || '')}">${item.entry_id ? e(item.preparation ? NS.word('preparation', item.preparation) : 'None') : 'Not started'}</dd></div>
        <div><dt>Your report</dt><dd data-outcome="${e(item.outcome)}">${e(NS.word('outcome', item.outcome))}</dd></div>
      </dl>
      <p class="desk-v1-al-dim" data-reason>${e(item.reason)}</p>
      ${requirementsHTML(st, key, item)}
      ${copyHTML(st, key, item)}
      ${NS.noteHTML(st, key)}
      ${fallback === undefined ? '' : `<textarea class="desk-v1-al-fallback" readonly rows="10" data-fid="fallback:${e(key)}" aria-label="Text to copy">${e(fallback)}</textarea>`}
      ${writable ? `<div class="desk-v1-al-actions">${NS.button('open', `open:${key}`, label, { data: { key }, disabled: !!st.busy })}</div>` : ''}
      ${open ? NS.editorHTML(st, { surface, item, key }) : ''}
      ${!writable && item.draft ? keptDraftHTML(st, key, item.draft) : ''}
      ${item.entry_id ? NS.reportHTML(st, { surface, item, key }) : ''}
    </div>`;
  }

  function stepsHTML(st, surface) {
    const read = surface.sources.map((s) => s.read_on).sort().pop() || '';
    const body = `<ol class="desk-v1-al-steps">${surface.steps.map((s) => `<li>${e(s)}</li>`).join('')}</ol>
      <div class="desk-v1-al-dim">Official pages:</div>
      <ul class="desk-v1-al-list">${surface.sources.map((s) => `<li>${NS.linkHTML(s.url)}</li>`).join('')}</ul>`;
    return `<div class="desk-v1-al-dim" data-checked="${e(read)}">Instructions last checked: ${e(read)}</div>
      ${NS.detailsHTML(st, `steps:${surface.surface_id}`, 'How to submit it yourself', body)}`;
  }

  // A listing that does not apply and was never started is named in one short list.
  NS.shownItems = (surface) => surface.items.filter((i) => i.status !== 'not_applicable' || i.entry_id);

  NS.surfaceHTML = function (st, surface, extra = '') {
    return `<section class="desk-v1-al-card" data-surface="${e(surface.surface_id)}" aria-label="${e(surface.title)}">
      <h3 tabindex="-1" data-fid="surface:${e(surface.surface_id)}">${e(surface.title)}</h3>
      ${extra}
      ${stepsHTML(st, surface)}
      ${NS.shownItems(surface).map((item) => itemHTML(st, surface, item)).join('')}
    </section>`;
  };

  function listingsHTML(st) {
    const listings = st.data.surfaces.filter((s) => s.group === 'listing');
    const shown = listings.filter((s) => NS.shownItems(s).length);
    const not = listings.filter((s) => !NS.shownItems(s).length);
    const notBody = `<ul class="desk-v1-al-list">${not.map((s) => `<li data-surface-not="${e(s.surface_id)}"><strong>${e(s.title)}</strong>: ${e((s.items[0] || {}).reason || '')}</li>`).join('')}</ul>`;
    return `<h2 class="desk-v1-al-h">Listings</h2>
      ${shown.map((s) => NS.surfaceHTML(st, s)).join('')}
      ${not.length ? NS.detailsHTML(st, 'not-applicable', `Does not apply (${not.length})`, notBody) : ''}`;
  }

  function docsHTML(st) {
    const cards = st.data.docs_cards.map((card) => {
      const about = `<p>${e(card.summary)}</p><p class="desk-v1-al-evidence" data-docs-label>${e(card.label)}</p>`;
      const surface = st.data.surfaces.find((s) => s.surface_id === card.surface_id);
      if (surface && surface.group === 'documentation') return NS.surfaceHTML(st, surface, about);
      return `<section class="desk-v1-al-card" data-docs-card="${e(card.card_id)}" aria-label="${e(card.title)}">
        <h3>${e(card.title)}</h3>${about}
        <div class="desk-v1-al-actions">${NS.button('jump', `jump:${card.card_id}`, `Go to the ${card.title} listing`, { data: { to: `surface:${card.surface_id}` } })}</div>
      </section>`;
    }).join('');
    return `<h2 class="desk-v1-al-h">Documentation</h2>${cards}`;
  }

  NS.pageHTML = function (st) {
    const d = st.data;
    if (!d) {
      return st.loadError
        ? `<div class="desk-v1-al-msg" data-tone="error" role="alert">Could not load agent listings: ${e(st.loadError)}</div>${NS.button('retry', 'retry', 'Try again')}`
        : '<div class="desk-v1-al-dim" role="status">Loading agent listings…</div>';
    }
    const head = `<header class="desk-v1-al-head">
      <h2 class="desk-v1-al-h">Agent listings</h2>
      <p>A checklist for directories and documentation that AI tools read. You submit everything yourself: nothing here is posted, sent or installed.</p>
      <p class="desk-v1-al-dim">${e(d.listings_note)}</p>
      <p class="desk-v1-al-dim">${e(d.checked_scope)}</p>
      ${d.exists ? `<p data-readiness>${e(NS.readinessLine(d))}</p>` : ''}
    </header>`;
    const conflict = st.conflict ? `<div class="desk-v1-al-msg" data-tone="warn" role="alert" data-conflict>
      The checklist changed since you loaded it. What you typed is still here.
      <div class="desk-v1-al-actions">${NS.button('load-new', 'load-new', 'Load the new version', { primary: true })}</div></div>` : '';
    const failed = st.loadError ? `<div class="desk-v1-al-msg" data-tone="error" role="alert">Could not reload: ${e(st.loadError)}</div>` : '';
    const archived = d.checklist && d.checklist.archived
      ? '<div class="desk-v1-al-msg" data-tone="warn" role="status">This checklist is archived. It cannot be changed or copied.</div>' : '';
    if (!d.exists) {
      return `${head}${conflict}${failed}<section class="desk-v1-al-card">
        <p>No checklist for this campaign yet.</p>
        <div class="desk-v1-al-actions">${NS.button('start', 'start', 'Start the checklist', { primary: true, disabled: !!st.busy })}</div>
        ${NS.noteHTML(st, 'page')}</section>`;
    }
    return `${head}${conflict}${failed}${archived}${NS.noteHTML(st, 'page')}${factsHTML(st)}${listingsHTML(st)}${docsHTML(st)}`;
  };
})();
