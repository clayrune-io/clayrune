// MC-1151 P4b: the draft editor of Agent listings: typed fields, evidence, the check's
// findings and the exact preview. HTML only; events are desk-v1-agent-channel.js.
(function () {
  const NS = window.DeskV1AgentChannel = window.DeskV1AgentChannel || {};
  const e = (v) => NS.esc(v);

  const fieldLabel = (name) => {
    const words = String(name).replace(/_/g, ' ').replace(/\burl\b/i, 'URL');
    return words.charAt(0).toUpperCase() + words.slice(1);
  };
  const RESULT = { pass: 'Passed the check', refuse: 'Refused', unreviewed: 'Held: the check could not clear it' };

  function evidenceHTML(st, found, field) {
    const { key } = found;
    const slot = `${key}:${field.name}`;
    const cited = new Set(NS.cited(st, found, field.name));
    const records = st.data.evidence.filter((ev) => ev.field_bindings.includes(field.name));
    const form = st.forms.evidence[slot] || {};
    const rows = records.map((ev) => `<li>
      <label class="desk-v1-al-cite"><input type="checkbox" data-cite data-key="${e(key)}" data-name="${e(field.name)}" value="${e(ev.id)}" data-fid="ev:${e(slot)}:${e(ev.id)}"${cited.has(ev.id) ? ' checked' : ''}>
        <span class="desk-v1-al-excerpt">${e(ev.excerpt)}</span></label>
      <div class="desk-v1-al-dim">${NS.linkHTML(ev.source_url)}${ev.source_kind === 'owner_provided' ? '' : ' Read from a page: the check cannot accept this.'}</div>
    </li>`).join('');
    const add = `<label class="desk-v1-al-label">The exact words, from your own public page
        <textarea rows="3" maxlength="4000" data-form="evidence" data-key="${e(key)}" data-slot="${e(slot)}" data-name="excerpt" data-fid="evx:${e(slot)}">${e(form.excerpt || '')}</textarea></label>
      <label class="desk-v1-al-label">Page where a person can read them (https://)
        <input type="text" inputmode="url" data-form="evidence" data-key="${e(key)}" data-slot="${e(slot)}" data-name="source_url" data-fid="evu:${e(slot)}" value="${e(form.source_url || '')}"></label>
      <div class="desk-v1-al-actions">${NS.button('add-evidence', `evsave:${slot}`, 'Save evidence', { data: { key, name: field.name }, disabled: !!st.busy })}</div>`;
    return `<div class="desk-v1-al-evidencebox">
      <div class="desk-v1-al-dim">Evidence for this field</div>
      ${records.length ? `<ul class="desk-v1-al-list">${rows}</ul>` : '<div class="desk-v1-al-dim">None saved yet.</div>'}
      ${NS.detailsHTML(st, `add:${slot}`, 'Add evidence', add)}
    </div>`;
  }

  // Whether the address is recorded is the server's word (`item.addresses`), and it
  // holds only for the text and the ticks it was given on. After a change the
  // line says to prepare the draft; this file never matches addresses itself.
  function addressHTML(st, found, field, value) {
    const known = found.item.addresses[field.name];
    const ticked = [...NS.cited(st, found, field.name)].sort().join();
    const draft = found.item.draft;
    const sameTicks = ticked === [...((draft && draft.field_evidence[field.name]) || [])].sort().join();
    const current = !!known && value === known.value && sameTicks;
    const judged = !known ? '' : known.recorded
      ? '<div class="desk-v1-al-dim">Recorded as your address.</div>'
      : `<div class="desk-v1-al-msg" data-tone="warn">Not recorded as your address, so the check holds it.</div>
        <div class="desk-v1-al-actions">${NS.button('my-address', `mine:${found.key}:${field.name}`, 'This is my address', { data: { key: found.key, name: field.name }, disabled: !!st.busy })}</div>`;
    return `<div data-address="${e(field.name)}">
      <div data-judged="${e(known ? known.value : '')}" data-same-ticks="${sameTicks}" data-state="${known && known.recorded ? 'recorded' : 'unrecorded'}"${current ? '' : ' hidden'}>${judged}</div>
      <div class="desk-v1-al-dim" data-changed${!current && value ? '' : ' hidden'}>Prepare the draft to check this address.</div>
    </div>`;
  }

  function fieldHTML(st, found, field, value) {
    const id = `al-${NS.domId(found.key)}-${field.name}`;
    const limit = field.max_chars ? `, at most ${field.max_chars} characters` : '';
    const attrs = `id="${e(id)}" data-form="draft" data-key="${e(found.key)}" data-name="${e(field.name)}" data-fid="f:${e(found.key)}:${e(field.name)}"`;
    const control = field.kind === 'claim'
      ? `<textarea rows="3" ${attrs}>${e(value)}</textarea>`
      : `<input type="text" ${field.kind === 'url' ? 'inputmode="url"' : ''} ${attrs} value="${e(value)}">`;
    return `<div class="desk-v1-al-field" data-field="${e(field.name)}">
      <label class="desk-v1-al-label" for="${e(id)}">${e(fieldLabel(field.name))} <span class="desk-v1-al-dim">(${field.required ? 'required' : 'optional'}${e(limit)})</span></label>
      ${control}
      ${field.kind === 'url' ? addressHTML(st, found, field, value) : evidenceHTML(st, found, field)}
    </div>`;
  }

  // Where a finding points: a field, one of its excerpts, or the whole preview.
  function target(st, found, finding) {
    const { key, surface, item } = found;
    if (surface.fields.some((f) => f.name === finding.field)) {
      return { to: `f:${key}:${finding.field}`, label: fieldLabel(finding.field), text: item.draft.fields[finding.field] };
    }
    for (const [name, ids] of Object.entries(item.draft.field_evidence)) {
      const id = ids.find((x) => finding.field === `evidence_${x.toLowerCase().replace(/[^a-z0-9]/g, '').slice(-32)}`);
      if (!id) continue;
      const record = st.data.evidence.find((ev) => ev.id === id);
      // An address field lists no excerpts: point at the field itself.
      if (surface.fields.some((f) => f.name === name && f.kind === 'url')) {
        return { to: `f:${key}:${name}`, label: fieldLabel(name), text: record && record.excerpt };
      }
      return { to: `ev:${key}:${name}:${id}`, label: `Evidence for ${fieldLabel(name).toLowerCase()}`, text: record && record.excerpt };
    }
    return { to: `preview:${key}`, label: 'The whole text', text: item.draft.rendered_text };
  }

  // The server counts characters, not UTF-16 units.
  function quoted(text, span) {
    const chars = Array.from(String(text || ''));
    if (span[0] <= 0 && span[1] >= chars.length && chars.length > 120) return '';   // all of it: nothing to point at
    const part = chars.slice(span[0], span[1]).join('');
    return part.length > 120 ? `${part.slice(0, 120)}…` : part;
  }

  function checkHTML(st, found) {
    const { key, item } = found;
    const draft = item.draft;
    const lint = draft.lint;
    const again = NS.button('recheck', `recheck:${key}`, 'Check again', { data: { key }, disabled: !!st.busy });
    if (!lint) return `<p tabindex="-1" data-fid="result:${e(key)}">Draft ${e(draft.number)} has not been checked in its current form.</p><div class="desk-v1-al-actions">${again}</div>`;
    const seen = new Set();   // two findings that read the same are shown once
    const findings = lint.result === 'pass' ? '' : `<ul class="desk-v1-al-findings">${lint.findings.map((f, i) => {
      const t = target(st, found, f);
      // A span counts in the text the finding names; for any other name it would quote the wrong words.
      const part = t.to !== `preview:${key}` || f.field === 'rendered_text' ? quoted(t.text, f.span) : '';
      const line = `${t.label}: ${st.data.rule_labels[f.rule_id] || 'Held by the check.'} (${f.rule_id})`;
      if (seen.has(`${line}|${part}`)) return '';
      seen.add(`${line}|${part}`);
      return `<li data-finding="${e(f.field)}">
        ${NS.button('jump', `finding:${key}:${i}`, line, { data: { to: t.to } })}
        ${part ? `<div class="desk-v1-al-quote">${e(part)}</div>` : ''}
      </li>`;
    }).join('')}</ul>`;
    return `<p class="desk-v1-al-result" data-result="${e(lint.result)}" tabindex="-1" data-fid="result:${e(key)}">Draft ${e(draft.number)}: ${e(RESULT[lint.result] || lint.result)}</p>
      ${lint.current ? '' : '<p class="desk-v1-al-msg" data-tone="warn" role="status">This result is from older rules. Check it again.</p>'}
      ${draft.address_changed ? '<p class="desk-v1-al-msg" data-tone="warn" role="status">An address in this draft is not one you have recorded now, so it cannot be copied.</p>' : ''}
      ${findings}
      <div class="desk-v1-al-actions">${again}</div>`;
  }

  NS.editorHTML = function (st, found) {
    const { key, surface, item } = found;
    const values = NS.values(st, found);
    const draft = item.draft;
    const first = surface.fields[0].name;
    return `<div class="desk-v1-al-editor" data-editor="${e(key)}">
      ${surface.fields.map((f) => fieldHTML(st, found, f, values[f.name])).join('')}
      <div class="desk-v1-al-actions">${NS.button('prepare', `prepare:${key}`, 'Prepare and check the draft', { data: { key }, primary: true, disabled: !!st.busy })}</div>
      ${draft ? `<p class="desk-v1-al-msg" data-tone="warn" data-unsaved="${e(key)}"${NS.dirty(st, found) ? '' : ' hidden'}>You changed the text or evidence since draft ${e(draft.number)}. The result and preview below are for draft ${e(draft.number)}.</p>
        ${checkHTML(st, found)}
        <div class="desk-v1-al-dim">Exact text of draft ${e(draft.number)}</div>
        <pre class="desk-v1-al-preview" tabindex="0" data-fid="preview:${e(key)}" aria-label="Exact preview">${e(draft.rendered_text)}</pre>
        <div class="desk-v1-al-actions">${NS.button('jump', `back-fields:${key}`, 'Back to the fields', { data: { to: `f:${key}:${first}` } })}</div>` : ''}
    </div>`;
  };
})();
