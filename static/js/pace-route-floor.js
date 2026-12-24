// Floor line for a chat that pace routing moved to another agent (MC-1071).
// The server writes the sentence (mc/pace_route_record.py); a figure with no
// reroute has no `pace_route` and gets no markup.
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));

export function paceRouteFloorHTML(figure) {
  const line = figure?.pace_route?.line;
  return line ? `<div class="fl-pace">${escape(line)}</div>` : '';
}
