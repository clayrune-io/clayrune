// <option> markup for a "which agent type" <select>, shared by the project
// profile dialog (Default agent type, js/modal-manager.js) and the new-project
// form (Main agent, js/project-form-main-agent.js) so the two pickers can never
// list the roster differently.
//
// `list` is the /api/characters array; `cur` is the currently chosen reference
// ("global:<name>" / "project:<name>") or ''.
export function characterPickerOptions(list, cur) {
  const opts = list.map(c => {
    const val = (c.scope || 'global') + ':' + c.name;
    const eng = (typeof window._engShortLabel === 'function') ? window._engShortLabel(c.engine) : '';
    const who = c.agent_name
      ? esc(c.agent_name) + ' (' + esc(c.display_name || c.name) + ')'
      : esc(c.display_name || c.name);
    return `<option value="${esc(val)}" ${val === cur ? 'selected' : ''}>${who}${
      c.scope === 'global' ? ' (global)' : ''}${eng ? ' · ' + esc(eng) : ''}</option>`;
  }).join('');
  // A default that no longer resolves must stay visible and selected, or
  // reopening the dialog would silently show "None" over a live stale value.
  const known = list.some(c => ((c.scope || 'global') + ':' + c.name) === cur);
  const missing = (cur && !known)
    ? `<option value="${esc(cur)}" selected>${esc(cur)} (missing)</option>` : '';
  return `<option value="" ${cur ? '' : 'selected'}>None</option>${missing}${opts}`;
}
