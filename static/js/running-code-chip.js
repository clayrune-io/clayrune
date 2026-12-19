// ── "Restart needed" chip ──────────────────────────────────────────────────
//
// The server runs the Python it loaded at boot. When the checkout has newer
// server-side commits (mc/stale_code.py), /api/system/status says so and this
// chip appears, so a merge is not read as live. It sits beside the
// system-status pill on desktop and in the app bar on a phone, where the
// header is hidden. Informational only: it restarts nothing.

function paintChip(id, parent, before, rc) {
  let chip = document.getElementById(id);
  if (!rc || !rc.stale || !parent) {
    if (chip) chip.remove();
    return;
  }
  if (!chip) {
    chip = document.createElement('button');
    chip.type = 'button';
    chip.id = id;
    chip.style.cssText = 'border:1px solid var(--amber-text);color:var(--amber-text);'
      + 'background:transparent;border-radius:999px;padding:3px 9px;font-size:11px;'
      + 'font-weight:600;white-space:nowrap;cursor:pointer;';
    chip.addEventListener('click', () => alert(chip.title));
    parent.insertBefore(chip, before);
  }
  chip.textContent = 'Restart needed';
  chip.title = rc.message || 'The running server is older than its checkout.';
}

function renderRunningCodeChip(status) {
  const rc = status && status.running_code;
  const pill = document.getElementById('sys-status-pill');
  paintChip('running-code-chip', pill && pill.parentNode, pill, rc);
  paintChip('running-code-chip-mobile', document.getElementById('mobile-app-bar'), null, rc);
}

window.renderRunningCodeChip = renderRunningCodeChip;
