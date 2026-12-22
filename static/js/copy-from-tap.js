// Put text on this device's clipboard from inside a tap.

// The pre-clipboard-API way; the only one a plain-http page has.
export function copyBySelection(text) {
  const box = document.createElement('textarea');
  box.value = text;
  box.readOnly = true;
  box.style.cssText = 'position:fixed;left:-9999px;top:0;font-size:16px';
  document.body.appendChild(box);
  box.focus();
  box.select();
  box.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (e) {}
  box.remove();
  return ok;
}

// Call it straight from the click handler: iOS accepts no later moment.
export function copyTextFromTap(text) {
  if (!navigator.clipboard) return Promise.resolve(copyBySelection(text));
  return navigator.clipboard.writeText(text).then(() => true, () => copyBySelection(text));
}
