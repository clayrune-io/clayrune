import { enableAutomatic } from './tier-fallback-settings.js';

const offers = new Map();

export function clearTierFallback(sessionId) {
  offers.get(sessionId)?.remove();
  offers.delete(sessionId);
}

export function restoreTierFallback(sessionId, container) {
  const card = offers.get(sessionId);
  if (card && card.parentElement !== container) container.append(card);
}

// The card goes on the first click, so the second click of a double click lands
// on the chat under it and selects a word, and a chat with selected text is not
// redrawn (chat-selection.js): the header would keep naming the old model.
function swallowSecondClick() {
  document.addEventListener('mousedown', event => {
    if (event.detail > 1) event.preventDefault();
  }, { once: true, capture: true });
}

/** One card per chat: a prompt and buttons. Each button removes the card before
 *  it acts, unless `keep` (the action may still be called off). */
export function showOfferCard(container, text, buttons) {
  const sessionId = container.id.slice('agent-output-'.length);
  clearTierFallback(sessionId);
  const card = document.createElement('div');
  card.className = 'guardian-banner tier-fallback-card';
  const prompt = document.createElement('span');
  prompt.setAttribute('role', 'status');
  prompt.textContent = text;
  card.append(prompt);
  for (const { label, action, keep } of buttons) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn-fresh';
    button.textContent = label;
    button.addEventListener('click', async () => {
      swallowSecondClick();
      const all = [...card.querySelectorAll('button')];
      all.forEach(item => { item.disabled = true; });
      try {
        if (!keep) clearTierFallback(sessionId);
        await action();
      } catch (error) {
        showToast(error.message, 4000);
      } finally {
        all.forEach(item => { item.disabled = false; });
      }
    });
    card.append(button);
  }
  container.append(card);
  offers.set(sessionId, card);
  return true;
}

export function showTierFallback(container, offer, retry, wait) {
  if (!container || !offer) return false;
  const sessionId = container.id.slice('agent-output-'.length);
  return showOfferCard(container, offer.prompt, [
    { label: `Continue on ${offer.model} this time`,
      action: () => retry({ provider: offer.provider, model: offer.model, tier_fallback_once: true }) },
    { label: 'Always fall back', keep: true,
      action: async () => {
        if (!await enableAutomatic()) return;
        clearTierFallback(sessionId);
        await retry({});
      } },
    { label: 'Wait for reset', action: wait },
  ]);
}
