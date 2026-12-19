// ── "Restart needed" chip ──────────────────────────────────────────────────
//
// The server runs the Python it loaded at boot. When the checkout has newer
// server-side commits (mc/stale_code.py), /api/system/status says so and this
// chip appears beside the system-status pill, so a merge is not read as live.
// Informational only: it restarts nothing.

function renderRunningCodeChip(status) {
  const pill = document.getElementById('sys-status-pill');
  if (!pill) return;
  let chip = document.getElementById('running-code-chip');
  const rc = status && status.running_code;
  if (!rc || !rc.stale) {
    if (chip) chip.remove();
    return;
  }
  if (!chip) {
    chip = document.createElement('button');
    chip.type = 'button';
    chip.id = 'running-code-chip';
    chip.style.cssText = 'border:1px solid var(--amber-text);color:var(--amber-text);'
      + 'background:transparent;border-radius:999px;padding:3px 9px;font-size:11px;'
      + 'font-weight:600;white-space:nowrap;cursor:pointer;';
    chip.addEventListener('click', () => alert(chip.title));
    pill.parentNode.insertBefore(chip, pill);
  }
  chip.textContent = 'Restart needed';
  chip.title = rc.message || 'The running server is older than its checkout.';
}

window.renderRunningCodeChip = renderRunningCodeChip;
