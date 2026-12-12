// Desk v1 — Connections: the "Pictures and video" switch on the Permissions step.
// Pure helpers for desk-v1-connect-permissions-step.js, which owns the screen, the draft and the passcode-gated
// save. The media scope travels in the SAME Desk write as Post (one request, one passcode check), so it has
// exactly the human-only gate Post has: nothing here talks to the server.
//
// The server (mc/desk_connect/permission_policy.py) is the authority: it accepts a `media` scope only on these
// route/kind pairs and only together with a Post scope on the same route. This file mirrors that so the row is
// offered where a save can succeed and never where it would be refused.
export const MEDIA_ROUTES = { 'x-oauth': 'account', 'linkedin-oauth': 'organization' };
export const MEDIA_LABEL = 'Pictures and video';
export const MEDIA_DETAIL = 'Lets automatic posts carry pictures and video. Needs Publish. Without it, such a post is refused and you post it by hand.';
export const MEDIA_NEEDS_POST = 'Turn on Publish first: pictures and video go out only with a post.';

// The offer for a route variant, or null: same shape as the Post offer in the step.
export function mediaOffer(variant, kind, postOffer) {
  if (!postOffer || !variant || MEDIA_ROUTES[variant.route_id] !== kind) return null;
  return { op: 'media', purpose: 'publish', route_id: variant.route_id, via: postOffer.via, caps: ['media'], paid: false };
}

// Pictures and video are meaningful only beside Post: a media scope whose route has no Post scope is dropped,
// which is what the server requires (turning Post off turns media off).
export function dropOrphanMedia(scopes) {
  const posting = new Set(scopes.filter((s) => s.purpose === 'publish' && s.capability === 'post').map((s) => s.route_id));
  return scopes.filter((s) => s.capability !== 'media' || posting.has(s.route_id));
}
