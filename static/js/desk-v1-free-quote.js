// The free price check of a storyboard, asked again once when the connection to
// Clayrune drops before the answer (a phone on the move). Asking twice costs
// nothing and starts nothing. A server's own answer, a refusal included, has a
// `status` and is never repeated. Never use this for a render: that spends.
const URL = '/api/desk/engines/render/estimate';
const WAIT_MS = 1200;

export async function freeQuote(api, body) {
  try { return await api('POST', URL, body); } catch (e) { if (e && e.status) throw e; }
  await new Promise((done) => setTimeout(done, WAIT_MS));
  try { return await api('POST', URL, body); } catch (e) {
    if (e && e.status) throw e;
    // The raw text here is the app's plumbing ("Failed to construct 'Response'…").
    throw new Error('The connection to Clayrune dropped while the price was being worked out. Nothing was sent or charged. Press Price again.');
  }
}
