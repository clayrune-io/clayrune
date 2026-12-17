// From the composer into Review: straight after Submit for review, and from the
// button that replaces Submit while the post is already waiting there. This only
// opens the screen; approving and publishing stay Review's own gates.
const channels = () => window.DeskV1ComposerChannels;
const PAST_SUBMIT = ['needs_review', 'approved', 'scheduled'];

export function openReview(draft, version) {
  window.deskV1Nav('review', { campaignId: draft.fam.campaignId ?? null,
    projectId: draft.projectId, versionId: version.id });
}

// The version Review should open on, or null while Submit still has work to do:
// something unsaved, a reserved slot unfilled, or an account not yet submitted.
function waiting(draft) {
  if (!draft.fam || draft.fam.archivedAt || draft.slot || draft.failed ||
    draft.status === 'Unsaved changes' || draft.text !== draft.saved) return null;
  const versions = channels().versions(draft.fam);
  const open = [...draft.selected].map((id) => versions.find((version) => version.channelId === id))
    .filter((version) => !version || !channels().sent(version));
  if (open.some((version) => !PAST_SUBMIT.includes(version?.state))) return null;
  return versions.find((version) => draft.selected.has(version.channelId) && version.state === 'needs_review') || null;
}

export function paintOpenReview(root, draft) {
  const submit = root.querySelector('[data-composer-review]');
  let button = root.querySelector('[data-composer-open-review]');
  if (!button) {
    button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn-add';
    button.dataset.composerOpenReview = '';
    button.textContent = 'Open in review';
    button.hidden = true;
    submit.after(button);
  }
  button.disabled = !!(draft.busy || draft.mediaBusy);
  // A submit marks the versions as it goes: do not swap buttons halfway through.
  if (draft.busy) return;
  const version = waiting(draft);
  const unknown = draft.fam?.versions.find((item) => item.state === 'unknown_outcome' && !item.receipt);
  submit.hidden = !!version;
  button.hidden = !(unknown || version);
  button.textContent = unknown ? 'Check send outcome' : 'Open in review';
  button.onclick = () => openReview(draft, unknown || version);
}
