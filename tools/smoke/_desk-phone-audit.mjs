// Shared by desk-v1-phone-pass.mjs: one measurement of what a 390 px screen shows.
//
// `audit(page)` looks at the topmost sheet, menu, dialog or window (else the Desk
// page itself) and returns the problems a person on a phone would hit: a box
// that scrolls sideways, a control past the screen edge or covered by something
// else, a page wider than the screen.
export const PHONE_UA = 'Mozilla/5.0 (Linux; Android 14; SM-F956B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Mobile Safari/537.36';

const IN_PAGE = () => {
  const W = window.innerWidth, H = window.innerHeight;
  const out = { sideways: [], offscreen: [], covered: [], page: [document.documentElement.scrollWidth, document.body.scrollWidth, W], audited: '' };
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0';
  };
  const name = (el) => `${el.tagName.toLowerCase()}${[...el.classList].slice(0, 2).map((c) => '.' + c).join('')} "${(el.textContent || el.value || el.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 28)}"`;
  const overlays = [...document.querySelectorAll('.desk-v1-rules-confirm-overlay, dialog[open], .desk-v1-post-actions-menu, .desk-v1-cal-detail, .desk-v1-cal-preview, .desk-v1-cal-tray-picker, .desk-v1-camp-cardmenu, .modal-window:not([data-modal-id="__desk"])')].filter(shown);
  const roots = overlays.length ? [overlays[overlays.length - 1]] : [document.querySelector('[data-modal-id="__desk"]')].filter(Boolean);
  out.audited = roots.map(name).join(' ');
  const seen = new Set();
  for (const root of roots) {
    for (const el of root.querySelectorAll('*')) {
      if (seen.has(el) || !shown(el)) continue;
      seen.add(el);
      const cs = getComputedStyle(el);
      if ((cs.overflowX === 'auto' || cs.overflowX === 'scroll') && el.scrollWidth > el.clientWidth + 1) out.sideways.push(`scroller ${name(el)} ${el.scrollWidth}>${el.clientWidth}`);
      const r = el.getBoundingClientRect();
      let clipped = false;
      for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) {
        if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(a).overflowX)) {
          const ar = a.getBoundingClientRect();
          if (r.left >= ar.right - 1 || r.right <= ar.left + 1) { clipped = true; break; }
        }
      }
      if (!clipped && (r.right > W + 1 || r.left < -1) && el.matches('button, a, input, select, textarea, label, h1, h2, h3, p, li, span')) out.offscreen.push(`${name(el)} L${Math.round(r.left)} R${Math.round(r.right)}`);
    }
    for (const el of root.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea, [role=button]')) {
      if (!shown(el) || el.disabled) continue;
      let hidden = false;
      for (let a = el; a; a = a.parentElement) if (a.hidden) { hidden = true; break; }
      const details = el.closest('details');
      if (hidden || (details && !details.open && !el.closest('summary'))) continue;
      el.scrollIntoView({ block: 'center', inline: 'nearest' });
      const r = el.getBoundingClientRect();
      if (r.right > W + 1 || r.left < -1 || r.bottom > H + 1 || r.top < -1) { out.covered.push(`outside the screen ${name(el)} T${Math.round(r.top)} B${Math.round(r.bottom)}`); continue; }
      const top = document.elementFromPoint(Math.min(Math.max(r.left + r.width / 2, 1), W - 1), Math.min(Math.max(r.top + r.height / 2, 1), H - 1));
      // A toast is meant to pass over what is under it.
      if (top && top !== el && !el.contains(top) && !top.contains(el) && !top.closest('.toast')) out.covered.push(`covered ${name(el)} by ${name(top)}`);
    }
  }
  return out;
};

// An empty list means the screen is fine.
export async function audit(page) {
  const a = await page.evaluate(IN_PAGE);
  const problems = [...a.sideways, ...a.offscreen, ...a.covered];
  if (a.page[0] > a.page[2] + 1 || a.page[1] > a.page[2] + 1) problems.push(`the page is ${Math.max(a.page[0], a.page[1])} wide on a ${a.page[2]} screen`);
  return { problems, audited: a.audited };
}

// What the Desk shows right now, for a Back check.
export const deskState = (page) => page.evaluate(() => ({
  open: !!document.querySelector('[data-modal-id="__desk"]'),
  depth: window.deskV1Depth?.(),
  windows: document.querySelectorAll('.modal-window').length,
  layers: document.querySelectorAll('[data-cal-detail], [data-cal-preview], [data-cal-tray-picker], .dc-tray[data-sheet], dialog[open], .desk-v1-rules-confirm-overlay, .desk-v1-post-actions-menu, [data-campaign-sheet]').length,
}));
