import { accounts } from './desk-v1-composer-accounts.js';
import { persistCampaign } from './desk-v1-composer-campaign.js';
import { persistDate } from './desk-v1-composer-date.js';
import { rememberProject } from './desk-v1-composer-project.js';
import { saveOwn } from './desk-v1-composer-version-text.js';

const store = () => window.DeskV1Store;
const channels = () => window.DeskV1ComposerChannels;
const base = (id) => '/api/desk/pieces/' + encodeURIComponent(id);

function check(result) { if (!result.ok) throw new Error(result.error); return result.result; }

const RELEASED = ['approved', 'scheduled'];

export async function removeDestination(draft, channel, repaint) {
  const syncSelection = () => {
    const remains = channels().versions(draft.fam).some(version => version.channelId === channel.id);
    if (remains) draft.selected.add(channel.id); else draft.selected.delete(channel.id);
    repaint();
  };
  await window.deskV1QueuePiece(draft.id, () => channels().syncAccounts([channel], { ...draft, repaint: syncSelection }));
}

// The server withdraws the approval of every version whose text this save changed;
// demo mode has no server, so the same happens here. True when one went back.
function adoptSaved(fam, saved) {
  const before = fam.versions.filter((v) => RELEASED.includes(v.state)).map((v) => v.id);
  if (saved?.versions) Object.assign(fam, saved);
  else for (const v of fam.versions) {
    if (!before.includes(v.id) || v.body) continue;
    v.state = 'needs_review'; v.approved = null; delete v.manual;
  }
  return fam.versions.some((v) => before.includes(v.id) && v.state === 'needs_review');
}

export async function persist(d, explicit) {
  const postEdit = window.DeskV1PostTextEdit;
  d.returned = false;
  d.fam = store().state().families.find((f) => f.id === d.id) || null;
  if (!d.fam) {
    if (postEdit.needsSave(d)) throw new Error('This post is no longer available.');
    if (!d.text.trim() && !d.mediaPending) return;
    const fam = { id: d.id, campaignId: d.campaignId, projectId: d.projectId, kind: 'post', title: '', body: d.text, assets: [], versions: [] };
    if (!store().live()) fam.title = fam.defaultTitle = window.DeskV1PieceNames.next(store().state().families, d.campaignId, 'post', d.projectId);
    const result = check(await store().write({
      label: 'Created a post draft',
      apply: () => { store().state().families.push(fam); },
      unapply: () => {
        const families = store().state().families;
        const i = families.indexOf(fam);
        if (i >= 0) families.splice(i, 1);
      },
      request: () => store().api('POST', '/api/desk/pieces', { id: fam.id, campaign_id: fam.campaignId, project_id: fam.projectId, kind: 'post', body: fam.body }),
      undoRequest: () => window.deskV1QueuePiece(fam.id, () => store().api('DELETE', base(fam.id))),
    }));
    if (result) Object.assign(fam, result);
    d.fam = fam;
    d.saved = fam.body;
    rememberProject(d.projectId);
  } else {
    await persistCampaign(d);
  }
  if (!d.own && d.text !== d.saved && (explicit || !postEdit.needsSave(d))) {
    const text = d.text, prev = d.fam.body;
    const result = check(await store().write({
      label: 'Saved post draft',
      apply: () => { d.fam.body = text; },
      unapply: () => { d.fam.body = prev; },
      request: () => store().api('PATCH', base(d.id), { body: text }),
      undoRequest: () => window.deskV1QueuePiece(d.id, () => store().api('PATCH', base(d.id), { body: prev })),
    }));
    d.saved = result?.body ?? text;
    d.returned = adoptSaved(d.fam, result);
    d.fam.body = d.saved;
  }
  if (explicit && !d.own) postEdit.saved(d);
  await channels().syncAccounts(accounts(d), d);
  if (d.own) {
    await saveOwn(d, explicit);
    if (explicit) postEdit.saved(d);
  }
  await persistDate(d);
  if (d.slot && explicit) {
    const campaign = store().state().campaigns.find((item) => item.id === d.slot.campaignId);
    const when = new Date(d.slot.at).getTime();
    const version = channels().versions(d.fam).find((item) => d.selected.has(item.channelId) &&
      (!d.slot.account || item.channelId === d.slot.account) && new Date(item.publishAt).getTime() === when);
    if (!campaign || !version) throw new Error('Select an account and time for this slot');
    check(await window.DeskV1Slots.fill(campaign, d.slot.id, d.fam, version));
    d.slot = null;
  }
  d.newDate = false;
}

export async function submit(d) {
  const selected = channels().versions(d.fam).filter((v) => d.selected.has(v.channelId) && !channels().sent(v));
  if (!selected.length) throw new Error('Choose at least one account.');
  for (const v of selected.filter((v) => v.state !== 'needs_review')) {
    const previous = { state: v.state, approved: v.approved };
    const withdraws = ['approved', 'scheduled'].includes(previous.state);
    const request = (state) => store().api('PATCH', base(d.id) + '/versions/' + encodeURIComponent(v.id), { state });
    check(await store().write({
      label: 'Sent post to review',
      apply: () => { v.state = 'needs_review'; v.approved = null; },
      unapply: () => Object.assign(v, previous),
      request: () => request('needs_review'),
      undoRequest: withdraws ? undefined : () => window.deskV1QueuePiece(d.id, () => request(previous.state)),
      irreversible: withdraws,
    }));
  }
  const previous = d.fam.draft?.status || null;
  check(await store().write({
    label: 'Sent post to review',
    apply: () => { d.fam.draft = { status: 'in_review' }; },
    unapply: () => { d.fam.draft = previous ? { status: previous } : undefined; },
    request: () => store().api('PATCH', base(d.id), { draft_status: 'in_review' }),
    undoRequest: () => window.deskV1QueuePiece(d.id, () => store().api('PATCH', base(d.id), { draft_status: previous })),
  }));
  return selected[0];
}
