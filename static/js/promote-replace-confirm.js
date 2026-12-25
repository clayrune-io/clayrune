// Promote, with a confirm before another skill is replaced (ML33).
//
// POST /api/distiller/promote answers 409 when a skill of the same name is
// already installed and did not come from this proposal. Nothing has been
// installed at that point. This asks the person, naming the skill, and on yes
// sends the same request again with `replace_existing: true` and the name the
// confirm showed (`replace_name`): the server replaces only that name, so a
// reframe that picks a different name the second time asks again instead of
// replacing a skill nobody was shown.
//
// Both sends go through humanProofFetch, so the passcode is typed for each.
// Returns what humanProofFetch returns: null when the person backs out (of the
// passcode or of the confirm), otherwise { ok, status, body } of the last send.

const PROMOTE_URL = '/api/distiller/promote';

export function replaceConfirmText(existing) {
  const ex = existing || {};
  const where = ex.scope === 'global' ? 'global' : 'project';
  const what = ex.description ? '\n\nIt says: ' + String(ex.description).slice(0, 200) : '';
  return 'A ' + where + ' skill named "' + ex.name + '" is already installed, '
    + 'and it did not come from this proposal.' + what
    + '\n\nReplace it? The skill that is there now will be overwritten.';
}

export async function promoteWithReplaceConfirm(payload, proofOpts) {
  const send = (body, opts) => window.humanProofFetch(API_BASE + PROMOTE_URL, {
    method: 'POST',
    body: JSON.stringify(body),
  }, opts);
  const first = await send(payload, proofOpts);
  const existing = first && first.status === 409 && first.body
    && first.body.conflict === 'existing_skill' && first.body.existing;
  if (!existing || !existing.name) return first;
  if (!window.confirm(replaceConfirmText(existing))) return null;
  return send(
    Object.assign({}, payload, { replace_existing: true, replace_name: existing.name }),
    {
      title: 'Replace skill',
      description: 'Re-enter your dashboard passcode to replace the skill "'
        + existing.name + '".',
    });
}

window.promoteWithReplaceConfirm = promoteWithReplaceConfirm;   // interop: skills-panel.js promote + reframe
