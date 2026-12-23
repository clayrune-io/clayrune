// Usage report: OpenAI's daily Codex token count beside what Clayrune recorded
// (dac7c0e5). Data: the `vendor_days` part of GET /api/system/usage/background
// (mc/vendor_usage_days.py). usage-background.js places the HTML.
const millions = (n) => n == null ? '' : Math.abs(n) >= 1e6 ? (n / 1e6).toFixed(1) + 'M'
  : Math.abs(n) >= 1e3 ? (n / 1e3).toFixed(1) + 'k' : String(n);
const dayName = (day) => new Date(day + 'T00:00:00Z').toLocaleDateString([], { month: 'short', day: 'numeric', timeZone: 'UTC' });
const when = (iso) => new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });

function noteFor(d, label) {
  const notes = [];
  if (d.state === 'gap') notes.push(esc(label));
  if (d.state === 'more_recorded') notes.push('Clayrune recorded more than OpenAI counted');
  if (d.without_tokens) notes.push(`${Number(d.without_tokens).toLocaleString()} Clayrune run(s) have no token figure`);
  if (d.provisional) notes.push('Today, still counting');
  return notes.join('. ');
}

function rowHTML(d, label) {
  const note = noteFor(d, label);
  const none = '<span class="uvd-none">no figure</span>';
  return `<tbody class="uvd-day" data-state="${esc(d.state)}">
    <tr><td>${esc(dayName(d.day))}</td><td>${d.vendor == null ? none : millions(d.vendor)}</td><td>${millions(d.clayrune)}</td>
      <td>${d.difference == null ? '' : (d.difference > 0 ? '+' : '') + millions(d.difference)}</td></tr>
    ${note ? `<tr class="uvd-note"><td colspan="4">${note}</td></tr>` : ''}
  </tbody>`;
}

function html(v) {
  if (!v) return '';
  const head = '<div class="ssp-section-head">Codex tokens: OpenAI\'s count and Clayrune\'s</div>';
  if (!v.read_at) {
    return `${head}<div class="ssp-empty">${v.error
      ? `OpenAI's daily totals could not be read. ${esc(v.error)}`
      : "OpenAI's daily totals have not been read yet."}</div>`;
  }
  const failed = v.error
    ? `<div class="ssp-hint-line">The last read failed. ${esc(v.error)} These figures are from ${esc(when(v.read_at))}.</div>` : '';
  return `${head}${failed}
    <table class="uvd-table">
      <thead><tr><th>Day (UTC)</th><th>OpenAI</th><th>Clayrune</th><th>Difference</th></tr></thead>
      ${v.days.map(d => rowHTML(d, v.label)).join('')}
    </table>
    <div class="ssp-hint-line">OpenAI counts your whole account: other apps, devices and cloud tasks too. Clayrune counts its chats and background calls, each once, with cached input. Differences under 10% or 5M are normal. Read ${esc(when(v.read_at))}, at most once an hour.</div>`;
}

window.UsageVendorDays = { html };
