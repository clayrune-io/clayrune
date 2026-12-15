const RECIPIENT = 'hello@clayrune.io';
const SENDER = 'feedback@clayrune.io';
const MAX_MESSAGE_BYTES = 8 * 1024;
const MAX_REQUEST_BYTES = 64 * 1024;
const EMAIL = /^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$/i;

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type',
  'Cache-Control': 'no-store',
};

function result(status, error) {
  return Response.json(error ? { ok: false, error } : { ok: true }, { status, headers: CORS });
}

async function readJson(body) {
  const bytes = new Uint8Array(MAX_REQUEST_BYTES);
  const reader = body.getReader();
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (size + value.byteLength > bytes.length) {
        await reader.cancel();
        return { tooLarge: true };
      }
      bytes.set(value, size);
      size += value.byteLength;
    }
    return { payload: JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes.subarray(0, size))) };
  } finally {
    reader.releaseLock();
  }
}

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== '/v1/feedback') return result(404, 'not_found');
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: CORS });
    if (request.method !== 'POST') return result(405, 'method_not_allowed');
    const contentType = request.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase();
    if (contentType !== 'application/json' || !request.body) return result(415, 'json_required');
    if (Number(request.headers.get('Content-Length')) > MAX_REQUEST_BYTES) return result(413, 'request_too_large');

    let data;
    try {
      data = await readJson(request.body);
    } catch {
      return result(400, 'invalid_json');
    }
    if (data.tooLarge) return result(413, 'request_too_large');
    const { payload } = data;
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return result(400, 'invalid_payload');
    const { message, reply_to: replyTo = '', website = '' } = payload;
    if (typeof website !== 'string') return result(400, 'invalid_payload');
    if (website) return result(200);
    if (typeof message !== 'string' || !message.trim()) return result(400, 'message_required');
    if (new TextEncoder().encode(message).byteLength > MAX_MESSAGE_BYTES) return result(413, 'message_too_large');
    if (typeof replyTo !== 'string' || replyTo.length > 254 || replyTo.trim() !== replyTo || (replyTo && !EMAIL.test(replyTo))) {
      return result(400, 'invalid_reply_to');
    }

    // Cloudflare supplies the client IP. Caller-controlled forwarding headers are ignored.
    const ip = request.headers.get('CF-Connecting-IP');
    if (!ip) return result(400, 'client_address_required');
    try {
      const { success } = await env.FEEDBACK_RATE_LIMIT.limit({ key: ip });
      if (!success) return result(429, 'rate_limited');

      await env.FEEDBACK_EMAIL.send({
        from: SENDER,
        to: RECIPIENT,
        subject: 'Clayrune feedback',
        text: message,
        ...(replyTo ? { replyTo } : {}),
      });
      return result(200);
    } catch {
      // Provider errors can contain user data. Return only a fixed error code.
      return result(503, 'delivery_unavailable');
    }
  },
};
