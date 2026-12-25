// MC-1151 P4b: what the person did with a listing, outside Clayrune. Their report only:
// nothing here submits, and nothing checks the directory.
(function () {
  const NS = window.DeskV1AgentChannel = window.DeskV1AgentChannel || {};
  const e = (v) => NS.esc(v);
  const day = (iso) => String(iso || '').slice(0, 10);
  const OUTCOMES = ['submitted', 'listed', 'rejected', 'withdrawn'];

  function historyHTML(item) {
    if (!item.outcome_history.length) return '';
    const replaced = new Set(item.outcome_history.map((x) => x.supersedes).filter(Boolean));
    const number = new Map(item.passed_drafts.map((d) => [d.id, d.number]));
    return `<ul class="desk-v1-al-list" data-history>${item.outcome_history.map((x) => `<li>
      ${e(day(x.created_at))}: ${e(NS.word('outcome', x.outcome))}${number.has(x.revision_id) ? `, draft ${e(number.get(x.revision_id))}` : ''}${replaced.has(x.id) ? ' (replaced by a later report)' : ''}
      ${x.listing_url ? `<div>${NS.linkHTML(x.listing_url)}</div>` : ''}
      ${x.reason ? `<div class="desk-v1-al-dim">${e(x.reason)}</div>` : ''}
    </li>`).join('')}</ul>`;
  }

  function formHTML(st, found) {
    const { key, item } = found;
    if (!item.passed_drafts.length) return '<p class="desk-v1-al-dim">You can record a result once a draft has passed the check.</p>';
    const form = st.forms.outcome[key] || {};
    const select = (name, label, options) => `<label class="desk-v1-al-label">${e(label)}
      <select data-form="outcome" data-key="${e(key)}" data-name="${name}" data-fid="o:${e(key)}:${name}">${options.map(([v, text]) =>
        `<option value="${e(v)}"${(form[name] || '') === v ? ' selected' : ''}>${e(text)}</option>`).join('')}</select></label>`;
    const input = (name, label) => `<label class="desk-v1-al-label">${e(label)}
      <input type="text" data-form="outcome" data-key="${e(key)}" data-name="${name}" data-fid="o:${e(key)}:${name}" value="${e(form[name] || '')}"></label>`;
    return `${select('outcome', 'What happened', [['', 'Choose one'], ...OUTCOMES.map((o) => [o, ({ submitted: 'I submitted it', listed: 'It is listed', rejected: 'It was rejected', withdrawn: 'I withdrew it' })[o]])])}
      ${select('revision_id', 'Which draft you used', item.passed_drafts.map((d, i) => [i ? d.id : '', `Draft ${d.number}, ${day(d.created_at)}`]))}
      ${input('listing_url', 'Public listing address (optional)')}
      ${input('reason', 'Note (optional)')}
      ${item.outcome_history.length ? select('supersedes', 'Replaces an earlier report', [['', 'No'], ...item.outcome_history.map((x) => [x.id, `${day(x.created_at)}: ${NS.word('outcome', x.outcome)}`])]) : ''}
      <div class="desk-v1-al-actions">${NS.button('report', `save-report:${key}`, 'Save my report', { data: { key }, disabled: !!st.busy })}</div>`;
  }

  NS.reportHTML = function (st, found) {
    const body = `${historyHTML(found.item)}
      <p class="desk-v1-al-dim">This records what you say happened. Clayrune does not check it with the directory.</p>
      ${formHTML(st, found)}`;
    return `${NS.detailsHTML(st, `report:${found.key}`, 'Record what you did with it', body)}${NS.noteHTML(st, `report:${found.key}`)}`;
  };
})();
