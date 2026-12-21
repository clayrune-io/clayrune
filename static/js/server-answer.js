// A button that acts on the server says it worked only after the server said so.
//
// askServer never throws. `error` is empty on success; otherwise it is a sentence
// a person can read: no answer in time, no connection, or the server's own words.
export async function askServer(path, { method = 'POST', body, timeoutMs = 8000 } = {}) {
  try {
    const res = await window.fetchFailFast(API_BASE + path, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    }, timeoutMs);
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data, error: res.ok ? '' : (data.error || `the server answered ${res.status}`) };
  } catch (e) {
    return { ok: false, status: 0, data: {}, error: e.name === 'AbortError'
      ? `the server did not answer within ${Math.round(timeoutMs / 1000)} seconds`
      : 'no connection to the server' };
  }
}

// `text` says what did not happen. The notice stays until it is answered.
export function sayNotThrough(key, text, retry) {
  return showActionToast(esc(text), [
    { label: 'Try again', primary: true, onclick: retry },
    { label: 'Dismiss' },
  ], { key: 'not-through:' + key });
}

window.askServer = askServer;
window.sayNotThrough = sayNotThrough;
