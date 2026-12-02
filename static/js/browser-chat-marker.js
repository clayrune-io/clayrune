// Agent output suggests a destination. Only a trusted click opens the pane.
export function browserChatControlHTML(text, projectId) {
  const url = text.match(/^\s*\[browser:(https?:\/\/[^\]]+|about:[^\]]+)\]\s*$/)?.[1];
  const sessionId = text.match(/^\s*\[browser-attach:([a-fA-F0-9]{6,})\]\s*$/)?.[1];
  if (!url && !sessionId) return '';

  const label = url ? 'Open in browser pane' : 'Attach browser pane';
  return `<button type="button" class="btn-secondary" data-browser-chat-control
    data-project-id="${esc(projectId)}" data-url="${esc(url)}" data-session-id="${esc(sessionId)}">${label}</button>`
    + (url ? `<div dir="ltr">${esc(url)}</div>` : '');
}

document.addEventListener('click', event => {
  if (!event.isTrusted) return;
  const button = event.target.closest('button[data-browser-chat-control]');
  if (!button) return;
  const { url, projectId, sessionId } = button.dataset;
  if (url) window.openBrowserPane?.(url, projectId);
  else window.openBrowserPane?.(null, projectId, sessionId);
});
