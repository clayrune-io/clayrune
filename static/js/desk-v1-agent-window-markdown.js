// Agent replies in the Desk chat window render their markdown (bold, bullets,
// headings, code, file links) with the same shared renderer every other agent
// chat uses (rich-text.js via markdown-document.js). The renderer escapes the
// text first, so a reply cannot inject markup. The person's own messages stay
// plain text, and so does a card (those are written by their own modules).

// The bar's one-line preview of a reply: the same words with the markdown marks off.
export function plainLine(text) {
  return String(text ?? '')
    .replace(/```\w*/g, '')
    .replace(/^\s*(?:#{1,6}|>|[-*+]|\d+\.)\s+/gm, '')
    .replace(/!?\[([^\]\n]+)\]\([^)\n]*\)/g, '$1')
    .replace(/(\*\*|__|`)(?=\S)([^\n]*?\S)\1/g, '$2')
    .replace(/\s+/g, ' ').trim();
}

// Call after the turn's text has been appended to `message`.
export function renderAgentText(message, turn) {
  if (turn.role !== 'agent' || typeof window.renderMarkdownDocument !== 'function') return;
  const node = [...message.childNodes].find((child) => child.nodeType === Node.TEXT_NODE && child.data.trim());
  if (!node) return;
  const text = node.data.trim();
  const body = document.createElement('span');
  body.className = 'desk-v1-agent-window-md';
  // A one-line reply stays on the speaker's line; a longer one starts under the name.
  body.classList.toggle('is-block', /\n/.test(text));
  body.innerHTML = window.renderMarkdownDocument(text);
  node.replaceWith(' ', body);
}
