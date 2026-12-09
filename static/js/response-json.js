// Read a fetch Response as JSON, or say in plain words why it is not JSON.
//
// Over the remote tunnel, a Clayrune that is restarting or unreachable is
// answered by Cloudflare with a short text page ("error code: 502"). Calling
// r.json() on that showed Ron a raw parser message (2026-12-08, Vault > Browser
// accounts > Check now). This turns it into a sentence that says what happened.

const GATEWAY = new Set([502, 503, 504, 520, 521, 522, 523, 524, 530]);

export function nonJsonMessage(status) {
  if (GATEWAY.has(status)) {
    return `Clayrune did not answer (HTTP ${status}). It may be restarting, or the connection dropped. Try again in a minute.`;
  }
  return `The server sent a reply Clayrune could not read (HTTP ${status || 'no status'}). Try again.`;
}

// Resolves to the parsed body. Throws an Error with a readable message when the
// body is not JSON; err.status carries the HTTP status.
export async function readJson(response) {
  const text = await response.text();
  try {
    return JSON.parse(text);
  } catch (_) {
    const err = new Error(nonJsonMessage(response.status));
    err.status = response.status;
    throw err;
  }
}
