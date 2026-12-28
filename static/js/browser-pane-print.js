export async function printPage(sessionId, targetId) {
  if (!sessionId || !targetId) return;
  try {
    const response = await fetch((window.API_BASE || '') + '/api/browser/print', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, target_id: targetId }),
    });
    if (!response.ok) {
      const { message } = await response.json();
      window.showToast?.(message || 'This page could not be printed.');
    }
  } catch {
    window.showToast?.('The print request did not reach the browser pane.');
  }
}
