// Quick-reply editing (backlog bd2c43d4): the project's dialog (⋮ menu) and
// the "this project / everywhere" choice for saving a sent message. The global
// set is also a field in Settings, Floor defaults (floor-preferences.js).

import * as _qreData from './quick-replies-data.js';

const _qreOVERLAY = 'quick-replies-overlay';
const _qreMAX_CHARS = 500;   // mc/quick_replies.py MAX_CHARS

const _qreToast = (msg) => { if (typeof showToast === 'function') showToast(msg, 3500); };
const _qreLines = (text) => String(text || '').split(/\r?\n/).map((l) => l.trim()).filter(Boolean);

function _qreNode(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

// ── The project dialog ─────────────────────────────────────────────────────

function _qreCloseDialog() {
  document.getElementById(_qreOVERLAY)?.remove();
}

export async function openQuickRepliesDialog(pid) {
  const data = await _qreData.load(pid, true);
  if (!data) { _qreToast('Could not load quick replies'); return; }
  _qreCloseDialog();
  const project = (typeof allProjects === 'undefined' ? [] : allProjects).find((p) => p.id === pid);

  const overlay = _qreNode('div', 'mc-dialog-overlay visible');
  overlay.id = _qreOVERLAY;
  overlay.addEventListener('click', (e) => { if (e.target === overlay) _qreCloseDialog(); });
  const box = _qreNode('div', 'mc-dialog qr-dialog');
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-label', 'Quick replies');

  const header = _qreNode('div', 'mc-dialog-header');
  const close = _qreNode('button', 'mc-dialog-close', '✕');
  close.type = 'button';
  close.setAttribute('aria-label', 'Close');
  close.addEventListener('click', _qreCloseDialog);
  header.append(_qreNode('span', '', `Quick replies · ${project?.name || pid}`), close);

  const label = _qreNode('label', 'settings-label', "This project's own quick replies");
  label.htmlFor = 'qr-project-list';
  const own = _qreNode('textarea', 'settings-input qr-lines');
  own.id = 'qr-project-list';
  own.rows = 5;
  own.dir = 'auto';
  own.value = data.project.join('\n');

  const globals = _qreNode('fieldset', 'qr-globals');
  globals.appendChild(_qreNode('legend', 'settings-label', 'Global quick replies shown in this project'));
  for (const text of data.global) {
    const row = _qreNode('label', 'qr-global');
    const check = _qreNode('input');
    check.type = 'checkbox';
    check.checked = !data.hidden.includes(text);
    check.value = text;
    const name = _qreNode('span', '', text);
    name.dir = 'auto';
    row.append(check, name);
    globals.appendChild(row);
  }
  if (!data.global.length) globals.appendChild(_qreNode('div', 'settings-hint', 'No global quick replies.'));
  const editGlobal = _qreNode('button', 'btn-browse', 'Edit global quick replies');
  editGlobal.type = 'button';
  editGlobal.addEventListener('click', () => { _qreCloseDialog(); window.openFloorPreferences(); });
  globals.appendChild(editGlobal);

  const error = _qreNode('p', 'qr-error');
  error.setAttribute('role', 'alert');

  const footer = _qreNode('div', 'mc-dialog-footer');
  const cancel = _qreNode('button', 'btn-browse', 'Cancel');
  cancel.type = 'button';
  cancel.addEventListener('click', _qreCloseDialog);
  const save = _qreNode('button', 'btn-add', 'Save');
  save.type = 'button';
  save.addEventListener('click', async () => {
    save.disabled = true;
    try {
      await _qreData.saveProject(pid, {
        project: _qreLines(own.value),
        hidden: [...globals.querySelectorAll('input[type="checkbox"]:not(:checked)')].map((c) => c.value),
      });
      _qreCloseDialog();
      _qreToast('Quick replies saved');
    } catch (e) {
      error.textContent = e.message;
    } finally {
      save.disabled = false;
    }
  });
  footer.append(cancel, save);

  box.append(header,
    _qreNode('div', 'settings-hint', 'One per line. Tap a button above the composer to send it; hold or right-click to edit it first.'),
    label, own, globals, error, footer);
  overlay.appendChild(box);
  document.body.appendChild(overlay);
}

// ── Save a sent message ────────────────────────────────────────────────────

let _qreChooser = null;

function _qreCloseChooser() {
  if (_qreChooser) { _qreChooser.remove(); _qreChooser = null; }
}

async function _qreSaveHere(pid, text) {
  const data = await _qreData.load(pid, true);
  if (!data) throw new Error('Could not load quick replies');
  if (_qreData.visible(data).includes(text)) { _qreToast('Already a quick reply here'); return; }
  // A global reply this project had hidden comes back instead of being copied.
  await _qreData.saveProject(pid, data.global.includes(text)
    ? { hidden: data.hidden.filter((t) => t !== text) }
    : { project: [...data.project, text] });
  _qreToast('Saved for this project');
}

async function _qreSaveEverywhere(pid, text) {
  const data = await _qreData.load(pid, true);
  if (!data) throw new Error('Could not load quick replies');
  if (data.global.includes(text)) { _qreToast('Already a global quick reply'); return; }
  if (await _qreData.saveGlobal([...data.global, text])) _qreToast('Saved for every project');
}

export function openSaveChooser(pid, text, anchor) {
  _qreCloseChooser();
  if (!text) { _qreToast('Nothing to save from this message'); return; }
  if (text.length > _qreMAX_CHARS) {
    _qreToast(`Too long for a quick reply (${_qreMAX_CHARS} characters at most)`);
    return;
  }
  const pop = _qreNode('div', 'qr-menu qr-save');
  pop.setAttribute('role', 'dialog');
  pop.setAttribute('aria-label', 'Save as quick reply');
  pop.appendChild(_qreNode('div', 'qr-save-title', 'Save as quick reply'));
  for (const [name, run] of [['This project', _qreSaveHere], ['Everywhere', _qreSaveEverywhere]]) {
    const b = _qreNode('button', 'qr-save-choice', name);
    b.type = 'button';
    b.addEventListener('click', () => {
      _qreCloseChooser();
      run(pid, text).catch((e) => _qreToast(e.message));
    });
    pop.appendChild(b);
  }
  document.body.appendChild(pop);
  const r = anchor.getBoundingClientRect();
  pop.style.left = `${Math.max(8, Math.min(r.left - pop.offsetWidth / 2, window.innerWidth - pop.offsetWidth - 8))}px`;
  const above = r.top - pop.offsetHeight - 6;
  pop.style.top = `${above > 8 ? above : r.bottom + 6}px`;
  _qreChooser = pop;
}

document.addEventListener('click', (e) => {
  if (_qreChooser && !_qreChooser.contains(e.target)) _qreCloseChooser();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { _qreCloseChooser(); _qreCloseDialog(); }
});

window.openQuickRepliesDialog = openQuickRepliesDialog;
