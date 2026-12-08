import { ensureSubject } from './desk-v1-composer-subject.js';

const prompts = {
  text: 'Write the text for this post.',
  'text limit': 'Shorten the text for this post to fit the selected account limits.',
  time: 'Suggest one time of day for this post. Leave the date for me to choose.',
  image: 'Suggest a picture prompt for this post’s Media slot.',
  video: 'Suggest a short video prompt for this post’s Media slot.',
};
const proposals = new WeakMap();
const editors = new WeakMap();

export function ask(button, draft, field, paint) {
  const subject = draft.fam;
  window.DeskV1AgentBar.openDraft(button, {
    projectId: subject?.projectId || draft.projectId,
    title: subject?.title || 'New post',
    place: { surface: 'composer', campaign_id: subject ? subject.campaignId : draft.campaignId, piece_id: draft.id },
    prompt: prompts[field],
    prepare: async () => {
      const post = await ensureSubject(draft);
      paint();
      return { surface: 'composer', campaign_id: post.campaignId, piece_id: post.id };
    },
  });
}

export function register(root, draft, apply) {
  editors.set(root, { draft, apply });
}

export function receive(state, response, place) {
  const proposal = response.edit;
  const turn = response.turns.at(-1);
  if (!place.piece_id || !['time', 'image_prompt', 'video_prompt'].includes(proposal?.field)
    || typeof proposal.value !== 'string' || turn?.role !== 'agent' || turn.place?.piece_id !== place.piece_id) return;
  let records = proposals.get(state);
  if (!records) proposals.set(state, records = new Map());
  records.set(turn.id, { ...proposal, id: place.piece_id });
  if (records.size > 100) records.delete(records.keys().next().value);
}

export function appendTurn(message, state, turn) {
  const proposal = proposals.get(state)?.get(turn.id);
  if (!proposal) return;
  const button = document.createElement('button');
  button.type = 'button';
  button.dataset.postFillProposal = proposal.field;
  button.textContent = proposal.field === 'time' ? `Use ${proposal.value}` : 'Use prompt in Media';
  button.onclick = () => {
    const root = document.querySelector(`[data-composer-family="${CSS.escape(proposal.id)}"]`);
    if (editors.get(root)?.apply(proposal)) return;
    window.DeskV1Kit.toast('Open this post’s composer to use the suggestion.');
  };
  message.append(' ', button);
}
