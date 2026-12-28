// Regression guard for two Android bugs in the browser pane (Ron, 2026-10-01):
//
//  1. TYPING: on a soft keyboard (Gboard) letters never reached the page; only
//     tapping an autocomplete suggestion inserted text. Gboard reports keydown
//     keyCode 229 / key 'Unidentified' and moves text through composition or
//     beforeinput/input, so the pane now mirrors the hidden input's VALUE
//     (as a diff) instead of forwarding keydowns.
//  2. KEYBOARD RESIZE / LONG-PRESS PASTE: the keyboard opening shrank the pane
//     (mobile.js --mc-app-vh), rescaled the frame and moved the long-press
//     target out from under the finger. The pane is now frozen while focus is
//     inside it, finger-down no longer opens the keyboard, and a long-press
//     opens the pane's own Paste/Copy menu (+ a paste sheet when the clipboard
//     API is unavailable).
//  3. REVIEW FOLLOW-UPS (Fenn, 2026-10-02): a tap must queue BEHIND pending
//     keyboard edits (else the tail of a word lands in the next field), end the
//     old field's composition (else its autocorrect replays into the new one),
//     and still dismiss the dashboard's own outside-click menus.
//  4. REAL mobile.js (Ron, 2026-10-02): its document-level touchend "tap on
//     ordinary content = done typing" handler blurred the pane's typing input
//     the instant the pane focused it on touchend (8b163675 moved focus there),
//     so the keyboard never opened. The stub below cannot catch that, so one
//     test loads the REAL static/js/mobile.js (SMOKE_MOBILE_JS overrides it).
//  5. TAP AIM ON A ZOOMED-OUT PAGE (Ron, 2026-10-02, real phone, Google): the
//     keyboard opened and NO keystroke reached the page. A page with no
//     viewport meta is laid out 980px wide under mobile emulation and drawn at
//     412/980, but Input.dispatchMouseEvent reads x/y as LAYOUT px, so the tap
//     on the search box landed ~2.4x too close to the origin, the box never got
//     focus and insertText had nowhere to go. testRealBackendTapOnZoomedOutPage
//     runs this against the REAL blueprint + real Chromium (the harness).
//  6. BACK TO CHAT (Ron, 2026-10-02): the mobile header's top-left arrow stopped
//     the browser session (same glyph as the browser Back). It now hides the
//     pane and keeps the session; "Close browser" in the menu ends it.
//
// Hermetic, like browser-pane-ime-shortcuts.mjs (all but #5): the REAL static/js/browser-pane.js
// against a stubbed API in real Chromium with an Android UA, touch and the
// soft-keyboard sequences driven through CDP (Input.imeSetComposition /
// insertText are real composition + beforeinput + input events). Set
// SMOKE_PANE_JS to run it against another copy of the file (e.g. master's, to
// prove it goes red without the fix).
import { chromium } from 'playwright';
import { LIVE_CONNECTIONS } from './_static.mjs';
import { readFileSync, mkdtempSync, rmSync } from 'fs';
import { spawn } from 'child_process';
import { tmpdir } from 'os';
import { join } from 'path';
import net from 'net';
import { registerBrowserSmokeProcess } from './browser-smoke-processes.mjs';

const JS = readFileSync(process.env.SMOKE_PANE_JS
  || new URL('../../static/js/browser-pane.js', import.meta.url), 'utf8');
const MOBILE_JS = readFileSync(process.env.SMOKE_MOBILE_JS
  || new URL('../../static/js/mobile.js', import.meta.url), 'utf8');
const ANDROID_UA = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36';
await registerBrowserSmokeProcess(process.pid, 'Browser typing smoke', 'node tools/smoke/browser-pane-mobile-typing.mjs');

const browserServer = await chromium.launchServer();
await registerBrowserSmokeProcess(browserServer.process().pid, 'Browser typing smoke viewer', 'Playwright Chromium (isolated typing smoke)');
const browser = await chromium.connect(browserServer.wsEndpoint());
const fails = [];
const fail = m => { fails.push(m); console.log(`❌ FAIL — ${m}`); };
const ok = m => console.log(`✅ ${m}`);

async function newPage({ android = true, firstPostDelayMs = 0, editDelayMs = 0, realMobileJs = false, timing = false, timingUploadFails = false } = {}) {
  const posts = [];
  const timingPosts = [];
  const context = await browser.newContext(android
    ? { userAgent: ANDROID_UA, viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2.6 }
    : { viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  let n = 0;
  await page.route('**/*', async route => {
    const url = route.request().url();
    if (url.endsWith('/browser-pane.js'))
      return route.fulfill({ contentType: 'application/javascript', body: JS });
    if (url.endsWith('/browser-input-timing.js'))
      return route.fulfill({ contentType: 'application/javascript', body: readFileSync(new URL('../../static/js/browser-input-timing.js', import.meta.url), 'utf8') });
    if (/\/(browser-pane-stream|browser-pane-address-display|browser-pane-action-notice|live-connections)\.js$/.test(url))   // browser-pane.js imports these modules; this stub serves files by hand
      return route.fulfill({ contentType: 'application/javascript', body: readFileSync(new URL('../../static/js/' + url.split('/').pop(), import.meta.url), 'utf8') });
    if (url.endsWith('/static/js/mobile.js'))
      return route.fulfill({ contentType: 'application/javascript', body: MOBILE_JS });
    if (url.includes('/api/browser/launch'))
      return route.fulfill({ status: 201, contentType: 'application/json',
        body: JSON.stringify({ session_id: 'sid-1', url: 'about:blank',
                               profile: 'main', view: { w: 412, h: 700 } }) });
    if (url.includes('/api/browser/input-timing')) {
      timingPosts.push(JSON.parse(route.request().postData() || '{}'));
      return route.fulfill({ status: timingUploadFails ? 503 : 200, contentType: 'application/json', body: '{"ok":true}' });
    }
    if (url.includes('/api/browser/input')) {
      const body = JSON.parse(route.request().postData() || '{}');
      posts.push(body);
      if (body.type === 'edit' && n++ === 0 && firstPostDelayMs) await new Promise(r => setTimeout(r, firstPostDelayMs));
      if (body.type === 'edit' && editDelayMs) await new Promise(r => setTimeout(r, editDelayMs));   // a slow link
      return route.fulfill({ contentType: 'application/json', body: '{"ok":true}' });
    }
    if (url.includes('/browser/status'))
      return route.fulfill({ contentType: 'application/json', body: '{"sessions":[]}' });
    if (url.includes('/api/browser/profiles'))
      return route.fulfill({ contentType: 'application/json', body: '{"profiles":[]}' });
    if (url.includes('/api/browser/stream'))
      return route.fulfill({ contentType: 'text/event-stream', body: ': ping\n\n' });
    return route.fulfill({ contentType: 'text/html', body:
      `<head><meta name="viewport" content="width=device-width,initial-scale=1"></head>
       <body style="margin:0"><div id="modal-layer"></div><div id="minimized-tray"></div><div id="toast-container"></div>
       <script>
         window.nextModalZ=100; window.showToast=m=>window.__toast=m;
         // Stand-in for mobile.js: it shrinks --mc-app-vh by the soft keyboard's
         // height whenever a text field is focused. Reproduced here (not loaded)
         // because the pane's reaction to that variable is what is under test.
         document.documentElement.style.setProperty('--mc-app-vh','915px');
         if (!${realMobileJs}) {
           addEventListener('focusin', e => { if (/INPUT|TEXTAREA/.test(e.target.tagName)) document.documentElement.style.setProperty('--mc-app-vh','560px'); });
           addEventListener('focusout', () => setTimeout(() => {
             if (!/INPUT|TEXTAREA/.test((document.activeElement||{}).tagName||'')) document.documentElement.style.setProperty('--mc-app-vh','915px'); }, 0));
         }
       </script>
       ${realMobileJs ? '<script type="module" src="/static/js/mobile.js"></script>' : ''}
       ${LIVE_CONNECTIONS}
       <script type="module" src="/static/js/browser-pane.js"></script></body>` });
  });
  await page.goto('http://localhost:9/' + (timing ? '?bp_input_timing=1' : ''));
  await page.waitForFunction(() => typeof window.openBrowserPane === 'function');
  await page.evaluate(() => window.openBrowserPane('about:blank', 'p1'));
  await page.locator('#mc-browser-pane [data-bp="ime-shadow"]').waitFor({ state: 'attached' });
  await page.waitForTimeout(400);                   // the pane's own 100ms focus + viewport debounce
  const cdp = await context.newCDPSession(page);
  return { page, posts, timingPosts, cdp, context };
}

// What the remote page's focused field would contain after these POSTs.
function remoteText(posts) {
  let s = [];
  for (const p of posts) {
    if (p.type === 'edit') { s = s.slice(0, Math.max(0, s.length - (p.delete || 0))); s.push(...Array.from(p.text || '')); }
    else if (p.type === 'text') s.push(...Array.from(p.text));
    else if (p.type === 'key' && p.key === 'Backspace') s.pop();
    else if (p.type === 'key' && p.key === 'Enter') s.push('\n');
    else if (p.type === 'ime') s.push('<IME:' + p.phase + '>');
  }
  return s.join('');
}
const shadow = page => page.locator('#mc-browser-pane [data-bp="ime-shadow"]');
const settle = page => page.waitForTimeout(150);

// Gboard hands each keystroke over as keydown 229/'Unidentified'. This listener
// is registered AFTER the pane's own, so it sees whether the pane cancelled it.
async function watchKeydowns(page) {
  await page.evaluate(() => {
    window.__kd = [];
    document.querySelector('#mc-browser-pane [data-bp="ime-shadow"]')
      .addEventListener('keydown', e => window.__kd.push({ key: e.key, kc: e.keyCode, prevented: e.defaultPrevented }));
  });
}
const gboardKeydown = page => page.evaluate(() =>
  document.querySelector('#mc-browser-pane [data-bp="ime-shadow"]').dispatchEvent(
    new KeyboardEvent('keydown', { key: 'Unidentified', keyCode: 229, bubbles: true, cancelable: true })));
const compose = (cdp, text) => cdp.send('Input.imeSetComposition', { text, selectionStart: text.length, selectionEnd: text.length });
const commit = (cdp, text) => cdp.send('Input.insertText', { text });
const gboardDelete = page => page.evaluate(() => {
  const el = document.querySelector('#mc-browser-pane [data-bp="ime-shadow"]');
  el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Unidentified', keyCode: 229, bubbles: true, cancelable: true }));
  document.execCommand('delete');
});

// The real pane/collector, real soft-keyboard events, deliberately slow input
// acknowledgement and newly decoded images. This measures instrumentation;
// it does not claim to measure Ron's tunnel or correlate page pixels to text.
async function testInputTiming() {
  const off = await newPage();
  await shadow(off.page).focus();
  await commit(off.cdp, 'off');
  await off.page.waitForTimeout(1200);
  if (off.timingPosts.length) fail('input timing must produce no uploads by default');
  else ok('input timing: default off produces no telemetry');
  await off.context.close();

  const { page, posts, timingPosts, cdp, context } = await newPage({ timing: true, editDelayMs: 800 });
  await shadow(page).focus();
  for (const text of ['secret-a', 'b', 'c']) await commit(cdp, text);
  await page.waitForTimeout(1800);
  // Decode a fresh image after both input responses have arrived.
  await page.evaluate(() => {
    document.querySelector('[data-bp="screen"]').src = 'data:image/svg+xml,' +
      encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="412" height="700"><rect width="412" height="700" fill="red"/></svg>');
  });
  await page.waitForTimeout(1200);
  const samples = timingPosts.flatMap(b => b.samples);
  const edits = posts.filter(p => p.type === 'edit');
  const merged = samples.filter(s => s.request_id === samples.at(-1)?.request_id);
  if (samples.length < 3 || merged.length !== 2 || edits.length !== 2)
    fail(`input timing lost merged input events: ${samples.length} samples, ${merged.length} merged, ${edits.length} edits`);
  else ok('input timing: three soft-keyboard events survive a two-request queue merge');
  if (!samples.every(s => s.outcome === 1 && s.t_key <= s.t_sent && s.t_sent <= s.t_ack && s.t_ack < s.t_frame))
    fail('input timing timestamps must follow event, send, ack, decoded visible frame');
  else ok('input timing: all four stages measured in phone document clock');
  if (!samples.some(s => s.t_sent - s.t_key >= 600) || !samples.some(s => s.t_ack - s.t_sent >= 700))
    fail('input timing did not expose delayed queue and input round trip');
  else ok('input timing: simulated 800ms input delay exposes queue wait and request time');
  if (JSON.stringify(timingPosts).includes('secret-a') || samples.some(s => Object.values(s).some(v => v !== null && typeof v !== 'number')))
    fail('input timing leaked text or a nonnumeric sample field');
  else ok('input timing: numeric samples + UA only, no typed contents');
  if (posts.some(p => Object.keys(p).some(k => k.startsWith('t_') || k.includes('timing'))))
    fail('input timing mutated the input wire payload');
  else ok('input timing: input payload unchanged');
  await context.close();

  const failure = await newPage({ timing: true, timingUploadFails: true });
  await shadow(failure.page).focus();
  await commit(failure.cdp, 'still-types');
  await settle(failure.page);
  // No new decoded image: after ten seconds the no-frame sample is uploaded.
  await failure.page.waitForTimeout(11000);
  await commit(failure.cdp, '-more');
  await settle(failure.page);
  if (!failure.timingPosts.length || remoteText(failure.posts) !== 'still-types-more')
    fail('telemetry failure stalled typing or missing-frame diagnostics');
  else ok('input timing: missing frame is explicit and failed upload never stalls typing');
  await failure.context.close();
}

// ── 1. typing ───────────────────────────────────────────────────────────────
async function testTyping() {
  const { page, posts, cdp, context } = await newPage();
  await shadow(page).focus();
  await watchKeydowns(page);

  // An email typed with no space: Gboard keeps the whole word composing, so
  // nothing ever commits. It must still reach the page, letter by letter.
  const email = 'ron@x.com';
  for (let i = 1; i <= email.length; i++) { await gboardKeydown(page); await compose(cdp, email.slice(0, i)); }
  await settle(page);
  const got = remoteText(posts);
  if (got !== email) fail(`typing: composing "${email}" char by char reached the page as ${JSON.stringify(got)} (posts ${JSON.stringify(posts)})`);
  else ok(`typing: "${email}" typed with no space (still composing) reaches the page exactly`);

  const kd = await page.evaluate(() => window.__kd);
  if (!kd.length || kd.some(k => k.prevented)) fail(`typing: keydown 229 must be left alone, but the pane prevented ${JSON.stringify(kd.filter(k => k.prevented))}`);
  else ok('typing: keydown keyCode 229 / "Unidentified" is not preventDefault-ed');
  if (posts.some(p => p.type === 'ime' || p.type === 'text')) fail(`typing: touch typing must not also forward ime/text posts (double-send): ${JSON.stringify(posts)}`);

  // The user keeps typing past the word and Gboard commits it (compositionend).
  await commit(cdp, email);                                    // commit == same text
  await settle(page);
  if (remoteText(posts) !== email) fail(`typing: committing the composition doubled/changed it → ${JSON.stringify(remoteText(posts))}`);
  else ok('typing: compositionend commit does not double the text');

  // Backspace, Gboard style (keydown 229 + deleteContentBackward on the field).
  await gboardDelete(page); await settle(page);
  if (remoteText(posts) !== 'ron@x.co') fail(`typing: Backspace must delete exactly one char, page has ${JSON.stringify(remoteText(posts))}`);
  else ok('typing: Backspace deletes one char');

  // A real Backspace key (keydown 8) while the field holds text: one delete, not two.
  await page.keyboard.press('Backspace'); await settle(page);
  if (remoteText(posts) !== 'ron@x.c') fail(`typing: real Backspace keydown with text in the field deleted wrong → ${JSON.stringify(remoteText(posts))}`);
  else ok('typing: a real Backspace keydown deletes once (no double with the input event)');
  await context.close();
}

async function testSuggestionAndAutocorrect() {
  const { page, posts, cdp, context } = await newPage();
  await shadow(page).focus();
  // Tapping a suggestion replaces the composing "ro" with "ron " — must not double.
  await gboardKeydown(page); await compose(cdp, 'r');
  await gboardKeydown(page); await compose(cdp, 'ro');
  await commit(cdp, 'ron ');
  await settle(page);
  if (remoteText(posts) !== 'ron ') fail(`suggestion: "ro" + pick "ron " must be exactly "ron ", page has ${JSON.stringify(remoteText(posts))}`);
  else ok('suggestion: picking an autocomplete suggestion commits once, no doubling');

  // Autocorrect: composing "teh" is replaced by "the".
  await gboardKeydown(page); await compose(cdp, 'teh');
  await compose(cdp, 'the');
  await settle(page);
  if (remoteText(posts) !== 'ron the') fail(`autocorrect: "teh"→"the" should leave "ron the", page has ${JSON.stringify(remoteText(posts))}`);
  else ok('autocorrect: a replaced composing word is Backspaced and retyped');
  await context.close();
}

async function testEmojiAndEmptyBackspaceAndEnter() {
  const { page, posts, cdp, context } = await newPage();
  await shadow(page).focus();
  await commit(cdp, 'a😀'); await settle(page);
  await gboardDelete(page); await settle(page);
  if (remoteText(posts) !== 'a') fail(`emoji: one Backspace must remove the whole emoji, page has ${JSON.stringify(remoteText(posts))}`);
  else ok('emoji: an astral char is one Backspace, not two');

  // Empty field: Gboard's Backspace changes no value → beforeinput only.
  posts.length = 0;
  await page.evaluate(() => { const el = document.querySelector('#mc-browser-pane [data-bp="ime-shadow"]'); el.value = ''; });
  await page.evaluate(() => document.querySelector('#mc-browser-pane [data-bp="ime-shadow"]')
    .dispatchEvent(new InputEvent('beforeinput', { inputType: 'deleteContentBackward', bubbles: true, cancelable: true })));
  await settle(page);
  if (!posts.some(p => p.type === 'key' && p.key === 'Backspace')) fail(`empty Backspace: expected a Backspace key POST, got ${JSON.stringify(posts)}`);
  else ok('Backspace on an empty field still reaches the page (as a key)');

  posts.length = 0;
  await page.keyboard.press('Enter'); await settle(page);
  if (!posts.some(p => p.type === 'key' && p.key === 'Enter')) fail(`Enter must forward as a key, got ${JSON.stringify(posts)}`);
  else ok('Enter forwards as a key');
  await context.close();
}

async function testOrdering() {
  // First POST is slow. Without ordering the second overtakes it ("rno").
  const { page, posts, cdp, context } = await newPage({ firstPostDelayMs: 250 });
  await shadow(page).focus();
  await commit(cdp, 'r'); await commit(cdp, 'o'); await commit(cdp, 'n');
  await page.waitForTimeout(100);
  const early = posts.filter(p => p.type === 'edit').length;
  await page.waitForTimeout(900);
  if (remoteText(posts) !== 'ron') fail(`ordering: slow first request let later ones overtake it → ${JSON.stringify(remoteText(posts))}`);
  else if (early !== 1) fail(`ordering: expected later keystrokes to wait for the slow one (1 in flight), saw ${early}`);
  else ok('ordering: keystrokes are POSTed one at a time, in order, even when one is slow');
  await context.close();
}

async function testDesktopUnchanged() {
  const { page, posts, context } = await newPage({ android: false });
  await shadow(page).focus();
  await page.keyboard.type('hi'); await settle(page);
  if (remoteText(posts) !== 'hi' || posts.some(p => p.type === 'edit')) fail(`desktop: plain keys must still forward as text, got ${JSON.stringify(posts)}`);
  else ok('desktop: keydown-per-char forwarding is unchanged');
  posts.length = 0;
  await page.evaluate(() => {
    const el = document.querySelector('#mc-browser-pane [data-bp="ime-shadow"]');
    el.dispatchEvent(new CompositionEvent('compositionupdate', { data: 'n' }));
    el.dispatchEvent(new CompositionEvent('compositionend', { data: '你好' }));
  });
  await settle(page);
  if (!posts.some(p => p.type === 'ime' && p.phase === 'update') || !posts.some(p => p.type === 'ime' && p.phase === 'end' && p.text === '你好'))
    fail(`desktop: CJK composition must still forward as {type:ime}, got ${JSON.stringify(posts)}`);
  else ok('desktop: CJK IME composition still forwards as ime update/end');
  await context.close();
}

// ── 2. keyboard resize + long-press paste ───────────────────────────────────
const paneBox = page => page.evaluate(() => {
  const w = document.querySelector('#mc-browser-pane'), i = w.querySelector('[data-bp="screen"]');
  const r = x => { const b = x.getBoundingClientRect(); return [b.left, b.top, b.width, b.height].map(Math.round).join(','); };
  return { pane: r(w), img: r(i) };
});
const touchAt = async (cdp, type, x, y) => cdp.send('Input.dispatchTouchEvent',
  { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] });

async function testKeyboardDoesNotResizeFrame() {
  const { page, posts, cdp, context } = await newPage();
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  await page.waitForTimeout(300);
  const before = await paneBox(page);
  const viewportPosts = () => posts.filter(p => p.type === 'viewport').length;
  const vp0 = viewportPosts();

  // Keyboard opens: a text field takes focus → the app shrinks --mc-app-vh.
  await shadow(page).focus();
  await page.waitForTimeout(500);
  const after = await paneBox(page);
  if (JSON.stringify(before) !== JSON.stringify(after))
    fail(`keyboard: the pane/frame moved when the keyboard opened: ${JSON.stringify(before)} → ${JSON.stringify(after)}`);
  else ok(`keyboard: opening the keyboard leaves the pane and frame where they were (${after.img})`);
  if (viewportPosts() !== vp0) fail('keyboard: opening the keyboard re-fit the remote page (a viewport POST was sent) — it would rescale');
  else ok('keyboard: no viewport re-fit is sent when the keyboard opens');

  // Keyboard closes and focus leaves → the pane tracks the app height again.
  await page.evaluate(() => document.activeElement.blur());
  await page.waitForTimeout(300);
  const h = await page.evaluate(() => document.querySelector('#mc-browser-pane').style.height);
  if (!/--mc-app-vh/.test(h)) fail(`keyboard: pane never thawed after focus left it (height=${h})`);
  else ok('keyboard: pane returns to tracking the app height once focus leaves it');
  await context.close();
}

async function testTapAndLongPress() {
  const { page, posts, cdp, context } = await newPage();
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  const r = await page.evaluate(() => { const b = document.querySelector('#mc-browser-pane [data-bp="screen"]').getBoundingClientRect(); return { x: b.left + b.width / 2, y: b.top + b.height / 2 }; });
  const mouse = () => posts.filter(p => p.type === 'mouse');

  // A tap: exactly one press + one release (no synthesized-mouse double click), keyboard focus.
  await page.touchscreen.tap(r.x, r.y);
  await page.waitForTimeout(300);
  const m = mouse();
  if (m.filter(p => p.action === 'mousePressed').length !== 1) fail(`tap: expected ONE mousePressed, got ${m.filter(p => p.action === 'mousePressed').length} (${JSON.stringify(m)})`);
  else ok('tap: one click reaches the page (no double press from the synthesized mouse events)');
  if (!(await page.evaluate(() => document.activeElement && document.activeElement.dataset.bp === 'ime-shadow'))) fail('tap: the typing input did not take focus');
  else ok('tap: focus moves to the typing input (keyboard opens)');

  // Long-press: finger down must NOT focus anything (that raised the keyboard and shifted the target).
  await page.evaluate(() => document.activeElement.blur());
  posts.length = 0;
  const before = await paneBox(page);
  await touchAt(cdp, 'touchStart', r.x, r.y);
  await page.waitForTimeout(150);
  const focusedDown = await page.evaluate(() => (document.activeElement || {}).tagName);
  if (focusedDown === 'INPUT' || focusedDown === 'TEXTAREA') fail(`long-press: finger-down focused a text field (${focusedDown}) — the keyboard would open mid-press`);
  else ok('long-press: finger-down does not open the keyboard');
  await page.waitForTimeout(650);
  const menuShown = await page.locator('#mc-browser-pane [data-bp="lp-menu"]').isVisible();
  if (!menuShown) fail('long-press: held 800ms but no Paste/Copy menu appeared');
  else ok('long-press: Paste/Copy menu appears at the finger');
  await touchAt(cdp, 'touchEnd');
  await page.waitForTimeout(250);
  const after = await paneBox(page);
  if (JSON.stringify(before) !== JSON.stringify(after)) fail(`long-press: the screen moved during the press: ${JSON.stringify(before)} → ${JSON.stringify(after)}`);
  else ok('long-press: nothing moved under the finger');
  if (mouse().filter(p => p.action === 'mousePressed').length !== 1) fail(`long-press: should click once to focus the field, got ${JSON.stringify(mouse())}`);
  if (mouse().some(p => p.button === 'right')) fail('long-press: must not be forwarded as a right-click');
  if (!(await page.locator('#mc-browser-pane [data-bp="lp-menu"]').isVisible())) fail('long-press: menu vanished on finger-up');

  // Paste → clipboard API available (secure context): text goes to the page.
  await page.evaluate(() => { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { readText: async () => 'hunter2' } }); });
  posts.length = 0;
  await page.locator('#mc-browser-pane [data-bp="lp-paste"]').tap();
  await settle(page);
  if (remoteText(posts) !== 'hunter2') fail(`long-press paste: expected "hunter2" to reach the page, got ${JSON.stringify(posts)}`);
  else ok('long-press → Paste: clipboard text reaches the page');

  // Paste → clipboard API unavailable (plain http / denied): the paste sheet opens.
  await page.evaluate(() => { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { readText: async () => { throw new Error('denied'); } } }); });
  await touchAt(cdp, 'touchStart', r.x, r.y); await page.waitForTimeout(800); await touchAt(cdp, 'touchEnd');
  posts.length = 0;
  await page.locator('#mc-browser-pane [data-bp="lp-paste"]').tap();
  await page.waitForTimeout(200);
  const sheet = page.locator('#mc-browser-pane [data-bp="paste-sheet"]');
  if (!(await sheet.isVisible())) fail('paste fallback: no paste sheet when the clipboard API is unavailable');
  else {
    const box = await sheet.boundingBox();
    if (box.y > 120) fail(`paste fallback: sheet is at y=${box.y}, below the top (the keyboard would cover it)`);
    await page.locator('#mc-browser-pane [data-bp="paste-text"]').fill('pasted by hand');
    await page.locator('#mc-browser-pane [data-bp="paste-send"]').tap();
    await settle(page);
    if (remoteText(posts) !== 'pasted by hand') fail(`paste fallback: Send should type the text into the page, got ${JSON.stringify(posts)}`);
    else ok('paste fallback: a long-pressable text box + Send types into the page when readText() is unavailable');
  }
  await context.close();
}

// Real mobile.js loaded: a tap on the frame must leave the typing input focused.
async function testTapKeepsKeyboardWithRealMobileJs() {
  const { page, context } = await newPage({ realMobileJs: true });
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  const p = await framePoint(page);
  for (const n of [1, 2]) {
    await page.touchscreen.tap(p.x, p.y);
    await page.waitForTimeout(400);
    const a = await page.evaluate(() => (document.activeElement || {}).dataset && document.activeElement.dataset.bp);
    if (a !== 'ime-shadow') fail(`real mobile.js: tap #${n} left focus on ${JSON.stringify(a)}, not the typing input — mobile.js blurred it and the keyboard never opens`);
    else ok(`real mobile.js: tap #${n} on the frame keeps the typing input focused (keyboard stays open)`);
  }
  // A tap on ordinary dashboard content must still dismiss the keyboard (what that handler exists for).
  await page.evaluate(() => { const d = document.createElement('div'); d.style.cssText = 'position:fixed;left:0;top:0;width:40px;height:40px;z-index:1'; document.body.appendChild(d); });
  await page.touchscreen.tap(20, 20);
  await page.waitForTimeout(300);
  const b = await page.evaluate(() => (document.activeElement || {}).tagName);
  if (b === 'INPUT' || b === 'TEXTAREA') fail('real mobile.js: a tap outside the pane no longer dismisses the keyboard');
  else ok('real mobile.js: a tap outside the pane still dismisses the keyboard');
  await context.close();
}

// A server that rejects the input POST (e.g. one that predates the `edit` kind
// answers 400) must not fail silently while the keyboard sits open.
async function testRejectedInputIsVisible() {
  const { page, context } = await newPage();
  await page.route('**/api/browser/input', route => route.fulfill({ status: 400, contentType: 'application/json', body: '{"error":"bad input payload"}' }));
  await page.evaluate(() => { window.__toast = null; });
  await shadow(page).focus();
  await commit(await context.newCDPSession(page), 'hello');
  await page.waitForTimeout(900);
  const t = await page.evaluate(() => window.__toast);
  if (!t || !/HTTP 400/.test(t)) fail(`rejected input: expected a toast naming the HTTP status, got ${JSON.stringify(t)}`);
  else ok('rejected input: a 400 from the server surfaces as a toast instead of vanishing');
  await context.close();
}

async function testMenuPaste() {
  const { page, posts, context } = await newPage();
  await page.locator('#mc-browser-pane [data-bp="menu"]').tap();
  const item = page.locator('#mc-browser-pane [data-bp="mm-paste"]');
  if (!(await item.isVisible())) { fail('menu: "Paste clipboard" is not visible after opening the ⋮ menu'); await context.close(); return; }
  const b = await item.boundingBox();
  const vp = page.viewportSize();
  if (b.x < 0 || b.y < 0 || b.x + b.width > vp.width || b.y + b.height > vp.height) fail(`menu: Paste clipboard is clipped (${JSON.stringify(b)} in ${vp.width}x${vp.height})`);
  else ok(`menu: ⋮ → "Paste clipboard" is on screen on a phone (${Math.round(b.width)}x${Math.round(b.height)})`);
  await page.evaluate(() => { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { readText: async () => 'from clipboard' } }); });
  await item.tap(); await settle(page);
  if (remoteText(posts) !== 'from clipboard') fail(`menu paste: got ${JSON.stringify(posts)}`);
  else ok('menu: Paste clipboard types the clipboard into the page');

  await page.evaluate(() => { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined }); });
  await page.locator('#mc-browser-pane [data-bp="menu"]').tap();
  await page.locator('#mc-browser-pane [data-bp="mm-paste"]').tap();
  await page.waitForTimeout(200);
  if (!(await page.locator('#mc-browser-pane [data-bp="paste-sheet"]').isVisible())) fail('menu paste: no clipboard API → expected the paste sheet (not window.prompt)');
  else ok('menu: with no clipboard API the paste sheet opens (not a window.prompt)');
  await context.close();
}

// ── 3. review follow-ups ────────────────────────────────────────────────────
const framePoint = (page, dy = 0) => page.evaluate(dy => {
  const b = document.querySelector('#mc-browser-pane [data-bp="screen"]').getBoundingClientRect();
  return { x: b.left + b.width / 2, y: b.top + b.height / 2 + dy };
}, dy);

async function testTapQueuesBehindTyping() {
  // Every edit takes 250ms to be answered (a slow tunnel). Type a word, then tap
  // the next field at once: the click must reach the server AFTER the last edit.
  const { page, posts, cdp, context } = await newPage({ editDelayMs: 250 });
  await shadow(page).focus();
  const a = await framePoint(page, -100), b = await framePoint(page, 100);
  await page.touchscreen.tap(a.x, a.y);                 // field A
  await page.waitForTimeout(900);                       // let that tap's own POSTs drain
  posts.length = 0;
  for (const w of ['r', 'ro', 'ron', 'ronl', 'ronle']) await compose(cdp, w);   // 5 edits, ~1.25s to drain
  await page.touchscreen.tap(b.x, b.y);                 // field B, mid-queue
  await page.waitForTimeout(150);
  if (posts.some(p => p.type === 'mouse'))
    fail(`tap ordering: the tap's click reached the server while edits were still queued: ${JSON.stringify(posts.map(p => p.type + ':' + (p.action || '')))}`);
  else ok('tap ordering: the click is held back while earlier edits are still draining');
  // Continuous input is NOT held back: a scroll goes out immediately.
  await touchAt(cdp, 'touchStart', a.x, a.y);
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: a.x, y: a.y - 40 }] });
  await touchAt(cdp, 'touchEnd');
  await page.waitForTimeout(100);
  if (!posts.some(p => p.type === 'wheel')) fail('tap ordering: wheel was queued behind typing (it must stay fire-and-forget)');
  else ok('tap ordering: wheel/scroll still goes out immediately, not queued behind typing');
  await page.waitForTimeout(2200);
  const seq = posts.filter(p => p.type === 'edit' || (p.type === 'mouse' && p.action !== 'mouseMoved')).map(p => p.type === 'edit' ? 'E' : p.action[5].toUpperCase());
  const firstMouse = seq.findIndex(x => x === 'P' || x === 'R'), lastEdit = seq.lastIndexOf('E');
  if (firstMouse < 0) fail(`tap ordering: the click never arrived (${seq.join('')})`);
  else if (firstMouse < lastEdit) fail(`tap ordering: a click overtook queued edits -> ${seq.join('')}`);
  else ok(`tap ordering: all edits land before the tap's press/release (${seq.join('')})`);
  await context.close();
}

async function testTapEndsComposition() {
  const { page, posts, cdp, context } = await newPage();
  const a = await framePoint(page, -100), b = await framePoint(page, 100);
  await page.touchscreen.tap(a.x, a.y);                 // field A takes the keyboard
  await page.waitForTimeout(200);
  await compose(cdp, 'teh');                            // Gboard: word still composing (no space)
  await settle(page);
  await page.touchscreen.tap(b.x, b.y);                 // field B
  await page.waitForTimeout(250);
  const val = await shadow(page).inputValue();
  if (val !== '') fail(`composition: tapping another field left the old word in the shadow input (${JSON.stringify(val)})`);
  else ok('composition: tapping another field empties the shadow even while Gboard was composing');
  const focused = await page.evaluate(() => (document.activeElement || {}).dataset?.bp);
  if (focused !== 'ime-shadow') fail(`composition: typing input lost focus after the tap (${focused}) -- the keyboard would close`);
  else ok('composition: the typing input is still focused after the tap (keyboard stays up)');
  posts.length = 0;
  await compose(cdp, 'the ');                          // would be Gboard autocorrecting the OLD composition
  await settle(page);
  const edits = posts.filter(p => p.type === 'edit');
  if (edits.some(p => p.delete > 0)) fail(`composition: old field's autocorrect replayed into the new field as Backspaces -> ${JSON.stringify(edits)}`);
  else if (remoteText(edits) !== 'the ') fail(`composition: new field should receive exactly "the ", got ${JSON.stringify(remoteText(edits))}`);
  else ok('composition: the new field gets a clean word, no stale Backspaces from the old one');
  await context.close();
}

async function testTapDismissesHostMenu() {
  const { page, posts, context } = await newPage();
  await page.evaluate(() => {
    window.__hostMouse = [];
    for (const t of ['mousedown', 'mouseup', 'click']) document.addEventListener(t, () => window.__hostMouse.push(t), true);
  });
  await page.locator('#mc-browser-pane [data-bp="menu"]').tap();
  const menu = page.locator('#mc-browser-pane [data-bp="mobmenu"]');
  if (!(await menu.isVisible())) { fail('menu dismiss: the menu button did not open the menu'); await context.close(); return; }
  const p = await framePoint(page);
  posts.length = 0;
  await page.evaluate(() => { window.__hostMouse.length = 0; });
  await page.touchscreen.tap(p.x, p.y);
  await page.waitForTimeout(250);
  if (await menu.isVisible()) fail('menu dismiss: tapping the page frame left the overflow menu open (touchend cancel swallowed the host mousedown)');
  else ok('menu dismiss: tapping the frame closes the overflow menu again');
  const hm = await page.evaluate(() => window.__hostMouse.join(','));
  if (hm !== 'mousedown,mouseup,click') fail(`menu dismiss: host document should see one mousedown/mouseup/click for a tap, saw ${hm}`);
  else ok('menu dismiss: host document-level listeners see the tap (mousedown, mouseup, click)');
  const m = posts.filter(x => x.type === 'mouse');
  if (m.filter(x => x.action === 'mousePressed').length !== 1 || m.filter(x => x.action === 'mouseReleased').length !== 1)
    fail(`menu dismiss: the replay must not double-send the click to the page: ${JSON.stringify(m)}`);
  else ok('menu dismiss: the page still gets exactly one press + one release');
  await context.close();
}

// ── 5. real backend: tap -> focus -> type on a zoomed-out page ──────────────
const freePort = () => new Promise(res => {
  const sv = net.createServer(); sv.listen(0, '127.0.0.1', () => { const p = sv.address().port; sv.close(() => res(p)); });
});
// "Back to chat" (the header's top-left control) is a way OUT of the pane, not a
// way to end the browser: it used to POST /api/browser/stop behind the same
// arrow glyph the bottom bar uses for browser-Back, so Ron's sessions vanished
// shortly after he used them. It must hide the pane and keep the session; only
// the explicit X and menu's "Close browser" stop it.
async function testBackToChatKeepsSession() {
  const { page, context } = await newPage();
  const stops = [];
  page.on('request', r => { if (r.url().includes('/api/browser/stop')) stops.push(r.postData()); });
  const hide = page.locator('#mc-browser-pane [data-bp="hide"]');
  if (await hide.getAttribute('data-bp') === 'close')
    fail('Back to chat is wired as a close control');
  if (!await page.locator('#mc-browser-pane [data-bp="bar"] [data-bp="close"]').isVisible())
    fail('the distinct top-bar Close browser X is missing');
  const glyph = await hide.innerHTML();
  const bottomBack = await page.locator('#mc-browser-pane [data-bp="back"]').innerHTML();
  if (glyph.includes('8592') || glyph.includes('←') || glyph === bottomBack)
    fail('Back to chat still reads as the browser Back arrow');
  await hide.tap();
  await settle(page);
  const hidden = await page.evaluate(() => getComputedStyle(document.getElementById('mc-browser-pane')).display);
  if (hidden !== 'none') fail(`Back to chat did not hide the pane (display ${hidden})`);
  else if (stops.length) fail(`Back to chat stopped the session (${stops.length} stop POSTs)`);
  else if (await page.locator('#minimized-tray .minimized-chip').count() !== 1) fail('no dock chip to reopen the hidden pane');
  else {
    await page.locator('#minimized-tray .minimized-chip').first().tap();
    await settle(page);
    const back = await page.evaluate(() => getComputedStyle(document.getElementById('mc-browser-pane')).display);
    if (back === 'none') fail('the dock chip did not bring the pane back');
    else if (stops.length) fail('reopening the pane stopped the session');
    else ok('Back to chat: hides the pane, keeps the session (no stop), reopens from the dock chip, distinct glyph');
  }
  // Explicit end: the menu's "Close browser".
  await page.locator('#mc-browser-pane [data-bp="menu"]').tap();
  await page.locator('#mc-browser-pane [data-bp="mobmenu"] [data-bp="close"]').tap();
  await settle(page);
  if (stops.length !== 1 || !String(stops[0]).includes('sid-1')) fail(`menu "Close browser" should stop sid-1 exactly once, saw ${JSON.stringify(stops)}`);
  else if (await page.locator('#mc-browser-pane').count()) fail('menu "Close browser" left the pane mounted');
  else ok('menu "Close browser": stops the session and removes the pane');
  await context.close();
}

async function testRealBackendTapOnZoomedOutPage() {
  const REPO = new URL('../../', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
  const tmp = mkdtempSync(join(tmpdir(), 'bp-mobile-typing-'));
  const port = await freePort();
  const harness = spawn(process.env.PYTHON || 'python',
    [join(REPO, 'tools/smoke/browser_pane_harness.py'), String(port), tmp],
    { cwd: REPO, stdio: ['pipe', 'pipe', 'pipe'] });
  await registerBrowserSmokeProcess(harness.pid, 'Browser typing smoke harness', 'python tools/smoke/browser_pane_harness.py (isolated typing)');
  let out = '';
  harness.stderr.on('data', d => { out += d; });
  const pagePort = await new Promise((res, rej) => {
    const t = setTimeout(() => rej(new Error('harness did not start:\n' + out)), 30000);
    harness.stdout.on('data', d => { out += d; const m = /READY \d+ (\d+)/.exec(out); if (m) { clearTimeout(t); res(Number(m[1])); } });
    harness.on('exit', c => rej(new Error(`harness exited ${c}:\n${out}`)));
  });
  const BASE = `http://127.0.0.1:${port}`;
  const context = await browser.newContext({ userAgent: ANDROID_UA, viewport: { width: 412, height: 915 }, hasTouch: true });
  const page = await context.newPage();
  // Honour the existing source override for the real-backend regression too.
  await page.route('**/static/js/browser-pane.js', route => route.fulfill({ contentType: 'application/javascript', body: JS }));
  const inputNumbers = [];
  page.on('request', req => {
    if (!req.url().endsWith('/api/browser/input')) return;
    const data = req.postDataJSON();
    inputNumbers.push({ type: data.type, x: data.x, y: data.y });
  });
  page.on('pageerror', e => fail(`real-backend: page error: ${e.message}`));
  try {
    await page.goto(BASE + '/');
    await page.waitForFunction(() => typeof window.openBrowserPane === 'function');
    await page.evaluate(u => window.openBrowserPane(u, 'smoke'), `http://127.0.0.1:${pagePort}/scale.html`);
    await page.waitForSelector('#mc-browser-pane');
    const getJson = (path, init) => page.evaluate(([p, i]) => fetch(p, i).then(r => r.json()), [path, init]);
    const sid = await (async () => {
      for (let i = 0; i < 100; i++) {
        const st = await getJson('/api/project/smoke/browser/status');
        if (st.sessions && st.sessions[0]) return st.sessions[0].session_id;
        await page.waitForTimeout(100);
      }
      return null;
    })();
    if (!sid) { fail('real-backend: no session launched'); return; }
    // A CDP frame existing on the server does not mean the phone has decoded
    // it. Clicking before the first visible frame uses fallback dimensions.
    await page.waitForFunction(() => {
      const img = document.querySelector('#mc-browser-pane [data-bp="screen"]');
      return img && img.complete && img.naturalWidth > 0 && window._bpStats?.frames > 0;
    });
    // Wait for the zoomed-out premise: frames report a pageScaleFactor < 1.
    // A mobile launch settles in steps (measured on this box: server frame 500x807 -> 412x807 and the
    // decoded picture 428x691 -> 412x807, 1-2.5s after launch, flapping in between until
    // browser_frame_guard re-asserts the override). The server's newest frame is only the tap's
    // coordinate space once that episode has ended AND the phone has decoded a picture of exactly that
    // size, and it stays so for longer than the guard's own GRACE_S + RETRY_S (1.0 + 1.5s): the frame
    // flaps between the two sizes and a guard episode ends the moment a correct frame lands.
    const QUIET_POLLS = 20;   // x150ms = 3s
    let st = null, settled = false, okRun = 0;
    for (let i = 0; i < 200; i++) {
      st = await getJson('/_harness/session/' + sid);
      if (st.page_scale && st.page_scale < 0.6 && st.frame && st.frame[0]) {
        const here = !st.frame_guard_since && st.view && Math.abs(st.frame[0] - st.view[0]) <= 2 && Math.abs(st.frame[1] - st.view[1]) <= 2
          && await page.evaluate(([fw, fh]) => {
            const img = document.querySelector('#mc-browser-pane [data-bp="screen"]');
            return !!img && img.complete && img.naturalWidth === fw && img.naturalHeight === fh;
          }, st.frame);
        okRun = here ? okRun + 1 : 0;
        settled = okRun >= QUIET_POLLS;
        if (settled) break;
      }
      await page.waitForTimeout(150);
    }
    if (!settled && st && st.page_scale && st.page_scale < 0.6) { fail(`real-backend: the pane never decoded a picture of the server's frame size ${st.frame} within 30s`); return; }
    if (!(st && st.page_scale && st.page_scale < 0.6)) { fail(`real-backend: premise lost, the no-meta page is not drawn zoomed out (page_scale=${st && st.page_scale}); the test no longer proves anything`); return; }
    ok(`real-backend: the no-viewport-meta page is drawn zoomed out (pageScaleFactor ${st.page_scale.toFixed(3)})`);
    // The server's newest frame/scale can precede the phone's decoded frame:
    // the first loaded JPEG is often still blank. Wait for the white textarea
    // at its expected picture position, without attaching another CDP client
    // to the remote page (or delaying the tap by an arbitrary timeout).
    await page.waitForFunction(([fw, fh, ps]) => {
      const img = document.querySelector('#mc-browser-pane [data-bp="screen"]');
      if (!img?.complete || !img.naturalWidth || !img.naturalHeight) return false;
      const canvas = document.createElement('canvas');
      canvas.width = img.naturalWidth; canvas.height = img.naturalHeight;
      const ctx = canvas.getContext('2d');
      ctx.drawImage(img, 0, 0);
      const [r, g, b] = ctx.getImageData(
        Math.floor(650 * ps * img.naturalWidth / fw),
        Math.floor(350 * ps * img.naturalHeight / fh), 1, 1).data;
      return r > 220 && g > 220 && b > 220;
    }, [...st.frame, st.page_scale]);
    ok('real-backend: the phone has decoded the field before tapping its picture');
    // Where the textarea (layout centre 650,350) sits in the PICTURE the user sees.
    const [fw, fh] = st.frame;
    const pt = await page.evaluate(([fw, fh, ps]) => {
      const r = document.querySelector('#mc-browser-pane [data-bp="screen"]').getBoundingClientRect();
      const sc = Math.min(r.width / fw, r.height / fh);
      return { x: r.left + (r.width - fw * sc) / 2 + 650 * ps * sc, y: r.top + (r.height - fh * sc) / 2 + 350 * ps * sc };
    }, [fw, fh, st.page_scale]);
    const cdp = await context.newCDPSession(page);
    await page.touchscreen.tap(pt.x, pt.y);
    await page.waitForTimeout(400);
    await commit(cdp, 'hello');
    let text = '';
    for (let i = 0; i < 50 && !text.includes('typed:hello'); i++) {
      await page.waitForTimeout(200);
      const r = await getJson('/api/browser/read', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sid, selector: 'body' }) });
      text = JSON.stringify(r);
    }
    if (!text.includes('typed:hello')) fail(`real-backend: a tap on the page's field (picture ${pt.x.toFixed(0)},${pt.y.toFixed(0)}; server frame ${fw}x${fh}; input coordinates ${JSON.stringify(inputNumbers)}) then typing "hello" never reached it; the tap missed the field. read: ${text.replace(/"warning":"[^"]*",?/, "").slice(0, 500)}`);
    else ok('real-backend: tap on a zoomed-out page focuses its field and soft-keyboard typing arrives in it');
    await getJson('/api/browser/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: sid }) });
  } finally {
    await context.close();
    try { harness.stdin.end(); } catch (e) {}
    setTimeout(() => { try { harness.kill(); } catch (e) {} rmSync(tmp, { recursive: true, force: true }); }, 2000).unref();
  }
}

if (!process.argv.includes('--real-only')) {
await testTyping();
await testSuggestionAndAutocorrect();
await testEmojiAndEmptyBackspaceAndEnter();
await testOrdering();
await testDesktopUnchanged();
await testKeyboardDoesNotResizeFrame();
await testTapAndLongPress();
await testTapKeepsKeyboardWithRealMobileJs();
await testRejectedInputIsVisible();
await testMenuPaste();
await testTapQueuesBehindTyping();
await testTapEndsComposition();
await testTapDismissesHostMenu();
await testBackToChatKeepsSession();
await testInputTiming();
}
await testRealBackendTapOnZoomedOutPage();
await browser.close();
await browserServer.close();

if (!fails.length) console.log('✅ PASS — Android soft-keyboard typing, keyboard-stable frame, long-press paste and paste fallback verified against the real static/js/browser-pane.js.');
else process.exitCode = 1;
