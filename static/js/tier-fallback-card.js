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

export function showTierFallback(container, offer, retry, wait) {
  if (!container || !offer) return false;
  const sessionId = container.id.slice('agent-output-'.length);
  clearTierFallback(sessionId);
  const card = document.createElement('div');
  card.className = 'guardian-banner tier-fallback-card';
  const prompt = document.createElement('span');
  prompt.setAttribute('role', 'status');
  prompt.textContent = offer.prompt;
  card.append(prompt);

  function addButton(label, action) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn-fresh';
    button.textContent = label;
    button.addEventListener('click', async () => {
      const buttons = [...card.querySelectorAll('button')];
      buttons.forEach(item => { item.disabled = true; });
      try {
        await action();
      } catch (error) {
        showToast(error.message, 4000);
      } finally {
        buttons.forEach(item => { item.disabled = false; });
      }
    });
    card.append(button);
  }

  addButton(`Continue on ${offer.model} this time`, () => {
    clearTierFallback(sessionId);
    return retry({ provider: offer.provider, model: offer.model, tier_fallback_once: true });
  });
  addButton('Always fall back', async () => {
    if (!await enableAutomatic()) return;
    clearTierFallback(sessionId);
    await retry({});
  });
  addButton('Wait for reset', () => {
    clearTierFallback(sessionId);
    wait();
  });
  container.append(card);
  offers.set(sessionId, card);
  return true;
}
