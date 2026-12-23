// "Codex is out of allowance. Continue on Claude?" The server names the vendor
// (engine_offer, mc/chat_engine_switch.py) when a whole vendor is out and no
// lower tier of it is free. Shares its frame and one-card-per-chat rule with
// the tier card.
import { showOfferCard, showTierFallback } from './tier-fallback-card.js';

/** The card a refused message gets, or false when the refusal has no offer. */
export function showLimitOffer(container, data, { retryTier, retryEngine, wait }) {
  if (showTierFallback(container, data.tier_fallback, retryTier, wait)) return true;
  const offer = data.engine_offer;
  if (!container || !offer) return false;
  return showOfferCard(container, offer.prompt, [
    { label: `Continue on ${offer.label}`, action: () => retryEngine(offer) },
    { label: 'Wait for reset', action: wait },
  ]);
}

/** /agent/send: this chat moves, and the refused message runs there once. */
export function engineSendOverride(offer) {
  return { switch_engine: {
    provider: offer.provider, model: offer.model || '',
    request_id: crypto.randomUUID?.() || `${Date.now()}-${Math.random()}`,
  } };
}

/** /agent/dispatch: nothing ran yet, so the new chat simply starts there. A
 *  resumed history needs its turns handed over instead. */
export function engineDispatchOverride(offer, body) {
  return { provider: offer.provider, model: offer.model || '',
    ...(body.resume_conversation_id ? { cross_provider_handoff: true } : {}) };
}
