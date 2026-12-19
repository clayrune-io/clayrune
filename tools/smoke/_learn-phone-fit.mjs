/**
 * What a Learn lesson may not do on a phone, checked while a smoke plays it.
 *
 * watchPhoneFit(page) (before the first goto) samples the page every 100 ms
 * whenever practice is running at 390 px or less, so every step of the lesson is
 * covered, not only the moments a test stops to look. phoneFitProblems(page)
 * returns what stayed wrong for 3 samples in a row (one-frame transitions of a
 * sliding menu or dialog do not count), and the steps that were sampled.
 *
 *   - the practice notice is on screen, on top, and covers neither the step's
 *     outlined target nor a window's or dialog's title and close button
 *   - the lesson card covers neither a dialog's title nor its first row
 *   - the pointing hand is wholly inside the viewport
 */
const HOLD = 3;

function sampler(hold) {
  const run = { steps: {}, found: {}, streak: {}, samples: 0, hands: 0 };
  window.__phoneFit = run;
  const shown = (el) => {
    if (!el || el.hidden) return null;
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && cs.display !== 'none' && cs.visibility !== 'hidden'
      && r.bottom > 0 && r.top < innerHeight ? r : null;
  };
  const meets = (a, b) => !!a && !!b && a.left < b.right - 0.5 && a.right > b.left + 0.5
    && a.top < b.bottom - 0.5 && a.bottom > b.top + 0.5;
  // A rect of `el` is only worth protecting while the user can actually see it:
  // not slid under another window or a sheet.
  const seen = (el) => {
    const r = shown(el);
    if (!r) return null;
    const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (at && (el === at || el.contains(at) || at.closest('.lrn-root'))) return r;
    return null;
  };
  const onTop = (el) => {
    const r = shown(el);
    if (!r) return false;
    const was = el.style.pointerEvents;
    el.style.pointerEvents = 'auto';
    const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    el.style.pointerEvents = was;
    return !!at && el.contains(at) && r.top >= 0 && r.left >= 0 && r.right <= innerWidth + 0.5;
  };
  // The banner and the card are ours: hit-testing for what they cover has to
  // look through them.
  const under = (fn) => {
    const ours = [...document.querySelectorAll('.lrn-bubble')];
    const was = ours.map((n) => n.style.pointerEvents);
    ours.forEach((n) => { n.style.pointerEvents = 'none'; });
    try { return fn(); } finally { ours.forEach((n, i) => { n.style.pointerEvents = was[i]; }); }
  };

  // The hand is read every frame and one frame off screen is a failure: it is
  // drawn per frame, so there is no transition to forgive.
  const where = () => {
    const P = window.LearnPractice, st = window.LearnEngine && window.LearnEngine.state;
    return innerWidth <= 390 && P && P.active && st && st.phase !== 'preparing' ? `${st.lesson} step ${st.step + 1}` : null;
  };
  const watchHand = () => {
    requestAnimationFrame(watchHand);
    const key = where(), el = key && document.getElementById('lrn-hand');
    if (!el || el.hidden || +getComputedStyle(el).opacity <= 0.05) return;
    const r = el.getBoundingClientRect();
    if (r.width < 1) return;
    run.hands++;
    if (r.left < -0.5 || r.top < -0.5 || r.right > innerWidth + 0.5 || r.bottom > innerHeight + 0.5) {
      // One entry per step: the hand moves, so the first place it was cut names it.
      const k = `${key}: the hand is partly off screen`;
      if (!(k in run.found)) run.found[k] = `${Math.round(r.left)},${Math.round(r.top)}..${Math.round(r.right)},${Math.round(r.bottom)}`;
    }
  };
  requestAnimationFrame(watchHand);

  setInterval(() => {
    const P = window.LearnPractice, E = window.LearnEngine;
    const st = E && E.state;
    if (innerWidth > 390 || !P || !P.active || !st || st.phase === 'preparing') return;
    const key = `${st.lesson} step ${st.step + 1}`;
    run.steps[key] = (run.steps[key] || 0) + 1;
    run.samples++;
    const now = {};
    const bad = (what, detail) => { now[`${key} [${st.phase}]: ${what}`] = detail || ''; };
    const box = (r) => (r ? `${Math.round(r.left)},${Math.round(r.top)}..${Math.round(r.right)},${Math.round(r.bottom)}` : '-');

    const banner = document.querySelector('.lrn-banner');
    const card = shown(document.getElementById('lrn-bubble'));
    if (!banner || !onTop(banner)) { const b = banner && banner.getBoundingClientRect(); const at = b && document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2); bad('the practice notice is not visible', b ? box(b) + ' under ' + (at ? at.tagName + '#' + at.id + '.' + at.className : 'nothing') : 'no banner'); }
    const note = shown(banner);
    under(() => {
      // The outline is the target plus 4 px of glow on each side.
      const o = shown(document.getElementById('lrn-outline'));
      const target = o && { left: o.left + 4, top: o.top + 4, right: o.right - 4, bottom: o.bottom - 4 };
      if (meets(note, target)) bad('the notice covers the step’s target', `${box(note)} on ${box(target)}`);

      const dialog = document.querySelector('.mc-dialog-overlay.visible .mc-dialog');
      const heads = dialog
        ? [...dialog.querySelectorAll('.mc-dialog-header > span, .mc-dialog-close')]
        : [...document.querySelectorAll('#modal-layer > .modal-window.focused .modal-close, '
          + '#modal-layer > .modal-window.focused .modal-header .name-edit, '
          + '#modal-layer > .modal-window.focused .mch-title, #modal-layer > .modal-window.focused .mch-close')];
      for (const el of heads) {
        // Hit-test without the notice in the way: it takes no pointer events.
        const r = seen(el);
        if (meets(note, r)) bad('the notice covers a title or close button', `${el.className || el.tagName} ${box(r)}`);
      }
      if (dialog) {
        const first = [...dialog.children].filter((c) => !c.matches('.mc-dialog-header') && shown(c)).slice(0, 2);
        const head = dialog.querySelector('.mc-dialog-header');
        for (const el of [head, ...first]) {
          const r = shown(el);
          if (meets(card, r)) bad('the card covers the dialog’s title or first row', `${box(card)} on ${el.className} ${box(r)}`);
        }
      }
    });
    for (const k of Object.keys(run.streak)) if (!(k in now)) delete run.streak[k];
    for (const [k, detail] of Object.entries(now)) {
      run.streak[k] = (run.streak[k] || 0) + 1;
      if (run.streak[k] >= hold) run.found[k] = detail;
    }
  }, 100);
}

export const watchPhoneFit = (page) => page.addInitScript(sampler, HOLD);

export async function phoneFitProblems(page) {
  const r = await page.evaluate(() => window.__phoneFit);
  return {
    hands: r.hands,
    problems: Object.entries(r.found).map(([k, d]) => (d ? `${k} (${d})` : k)),
    steps: Object.keys(r.steps),
    samples: r.samples,
  };
}

// The one assertion a smoke makes after playing a lesson at phone width. A run
// that sampled nothing proves nothing, so that fails too.
export async function checkPhoneFit(page, check, steps) {
  const r = await phoneFitProblems(page);
  check(r.steps.length >= steps, `390 fit: all ${steps} steps were watched`, `${r.samples} samples over ${JSON.stringify(r.steps)}`);
  check(r.hands > 0, '390 fit: the hand was seen', `${r.hands} frames`);
  check(r.problems.length === 0, '390 fit: notice clear of targets and titles, card clear of dialog heads, hand on screen',
    '\n      ' + r.problems.join('\n      '));
}

// The hand, at rest, has its fingertip on `sel`: kept on screen is no use if it
// no longer points at the thing. A mirrored hand's fingertip is on the far side.
export async function checkHandRests(page, check, sel, label) {
  const ok = await page.waitForFunction((s) => {
    const h = document.getElementById('lrn-hand');
    if (!h || h.hidden || !['rest', 'static'].includes(h.dataset.phase)) return false;
    const hr = h.getBoundingClientRect(), flip = h.dataset.flip || '';
    const fx = 15.4 * hr.width / 44, fy = 5 * hr.height / 53;
    const x = flip.includes('x') ? hr.right - fx : hr.left + fx, y = flip.includes('y') ? hr.bottom - fy : hr.top + fy;
    return [...document.querySelectorAll(s)].some((el) => {
      const r = el.getBoundingClientRect();
      return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
    });
  }, sel, { polling: 'raf', timeout: 9000 }).then(() => true, () => false);
  check(ok, `390 fit: the hand rests with its fingertip on ${label}`);
}
