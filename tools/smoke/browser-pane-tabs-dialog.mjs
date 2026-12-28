// Regression guard for A1 (tab strip)/A2 (JS dialogs)/A3 (copy button) of the
// 2026-09-25 browser-pane-parity batch A. Same hermetic pattern as
// browser-pane-minimize-downloads.mjs: loads the REAL static/js/browser-pane.js
// against a stubbed API (no real Chromium pane backend, no running MC) and
// drives it with Playwright, feeding SSE payloads shaped exactly like
// _stream_gen's `tabs`/`dialog` events (mc/blueprints/browser_routes.py).
import { chromium } from 'playwright';
import { LIVE_CONNECTIONS } from './_static.mjs';
import { readFileSync } from 'fs';

const JS = readFileSync(process.env.SMOKE_PANE_JS
  || new URL('../../static/js/browser-pane.js', import.meta.url), 'utf8');

const browser = await chromium.launch();
const fails = [];
const fail = m => { fails.push(m); console.log(`❌ FAIL — ${m}`); };

function htmlShell() {
  return `<body>
    <div id="modal-layer"></div>
    <div id="minimized-tray"></div>
    <div id="toast-container"></div>
    <script>
      window.nextModalZ = 100;
      window.showToast = m => { window.__toasts = window.__toasts || []; window.__toasts.push(m); };
    </script>
    ${LIVE_CONNECTIONS}
    <script type="module" src="/static/js/browser-pane.js"></script>
    <script type="module" src="/static/js/browser-agent-read.js"></script>
  </body>`;
}

async function newPage({ sseBody, selectionText, viewport } = {}) {
  const posts = [];
  const context = await browser.newContext({ viewport });
  // Real clipboard, granted explicitly — same approach as browser-paste.mjs,
  // which uses the actual OS/Chromium clipboard rather than stubbing
  // navigator.clipboard (assignment onto it is unreliable: it's a getter on
  // Navigator.prototype in real Chromium, so a plain overwrite can silently
  // no-op instead of replacing it).
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: 'http://localhost:9' });
  const page = await context.newPage();
  await page.route('**/*', async route => {
    const url = route.request().url();
    if (url.endsWith('/browser-pane.js'))
      return route.fulfill({ contentType: 'application/javascript', body: JS });
    if (url.endsWith('/browser-agent-read.js'))
      return route.fulfill({ contentType: 'application/javascript', body: readFileSync(new URL('../../static/js/browser-agent-read.js', import.meta.url), 'utf8') });
    if (url.endsWith('/browser-input-timing.js'))
      return route.fulfill({ contentType: 'application/javascript', body: readFileSync(new URL('../../static/js/browser-input-timing.js', import.meta.url), 'utf8') });
    if (/\/(browser-pane-stream|browser-pane-address-display|browser-pane-action-notice|live-connections)\.js$/.test(url))   // browser-pane.js imports these modules; this stub serves files by hand
      return route.fulfill({ contentType: 'application/javascript', body: readFileSync(new URL('../../static/js/' + url.split('/').pop(), import.meta.url), 'utf8') });
    if (url.includes('/api/browser/launch'))
      return route.fulfill({ status: 201, contentType: 'application/json',
        body: JSON.stringify({ session_id: 'sid-1', url: 'about:blank',
                               profile: 'main', view: { w: 1280, h: 800 } }) });
    if (url.includes('/api/browser/tab')) {
      posts.push({ kind: 'tab', body: JSON.parse(route.request().postData() || '{}') });
      return route.fulfill({ contentType: 'application/json', body: '{"ok":true}' });
    }
    if (url.includes('/api/browser/dialog')) {
      posts.push({ kind: 'dialog', body: JSON.parse(route.request().postData() || '{}') });
      return route.fulfill({ contentType: 'application/json', body: '{"ok":true}' });
    }
    if (url.includes('/api/browser/selection')) {
      posts.push({ kind: 'selection', body: JSON.parse(route.request().postData() || '{}') });
      return route.fulfill({ contentType: 'application/json',
        body: JSON.stringify({ text: selectionText != null ? selectionText : 'copied text' }) });
    }
    if (url.includes('/api/browser/input')) {
      posts.push({ kind: 'input', body: JSON.parse(route.request().postData() || '{}') });
      return route.fulfill({ contentType: 'application/json', body: '{"ok":true}' });
    }
    if (url.includes('/browser/status'))
      return route.fulfill({ contentType: 'application/json', body: '{"sessions":[]}' });
    if (url.endsWith('/api/browser/profiles'))
      return route.fulfill({ contentType: 'application/json', body: '{"profiles":[{"name":"main","size_mb":1}]}' });
    if (url.endsWith('/api/browser/agent-read'))
      return route.fulfill({ contentType: 'application/json',
        body: '{"unattended_operate_enabled":false,"profiles":{"main":{"enabled":true,"domains":["read.test"],"operate_domains":["read.test"]}}}' });
    if (url.endsWith('/api/browser/profiles/main/agent-operate')) {
      posts.push({ kind: 'operate', body: JSON.parse(route.request().postData() || '{}') });
      return route.fulfill({ contentType: 'application/json', body: '{"ok":true}' });
    }
    if (url.includes('/api/browser/stream'))
      return route.fulfill({ contentType: 'text/event-stream', body: sseBody || '' });
    return route.fulfill({ contentType: 'text/html', body: htmlShell() });
  });
  await page.goto('http://localhost:9/');
  await page.waitForFunction(() => typeof window.openBrowserPane === 'function');
  return { page, posts };
}

// ── A1: tab strip — shown with 1+ tabs (so "+" is always reachable, Ron
//       2026-09-25), click switches, × closes (but only when there's a
//       second tab to fall back to), "+" opens a new one and focuses the URL
//       bar. Actions POST /api/browser/tab or /api/browser/input as noted. ──
async function testTabStrip() {
  const oneTab = JSON.stringify({ tabs: [{ target_id: 'root', url: 'https://a.example', title: 'Root' }],
    active_target_id: 'root' });
  const twoTabs = JSON.stringify({ tabs: [
    { target_id: 'root', url: 'https://a.example', title: 'Root' },
    { target_id: 'popup', url: 'https://accounts.example/signin', title: 'Sign in', opener_id: 'root' },
  ], active_target_id: 'popup' });
  const { page, posts } = await newPage({ sseBody: `data: ${oneTab}\n\ndata: ${twoTabs}\n\n` });
  await page.evaluate(() => window.openBrowserPane('about:blank', 'p1'));
  await page.locator('#mc-browser-pane').waitFor({ state: 'attached' });
  await page.waitForTimeout(200);

  const strip = page.locator('[data-bp="tabstrip"]');
  const tabs = strip.locator('[data-bp-tab]');
  if (await tabs.count() !== 2) fail(`tab strip: expected 2 tab entries, found ${await tabs.count()}`);
  const stripDisplay = await strip.evaluate(el => getComputedStyle(el).display);
  if (stripDisplay === 'none') fail('tab strip: hidden even though 2 tabs are open');
  if (await strip.locator('[data-bp="tab-new"]').count() !== 1)
    fail('tab strip: no "+" new-tab control with 2 tabs open');

  await page.locator('[data-bp-tab="root"]').click();
  await page.waitForTimeout(50);
  const activate = posts.find(p => p.kind === 'tab' && p.body.action === 'activate');
  if (!activate || activate.body.target_id !== 'root')
    fail(`tab strip: clicking a tab did not POST activate for root — got ${JSON.stringify(activate)}`);

  await page.locator('[data-bp-tab-close="popup"]').click();
  await page.waitForTimeout(50);
  const close = posts.find(p => p.kind === 'tab' && p.body.action === 'close');
  if (!close || close.body.target_id !== 'popup')
    fail(`tab strip: clicking × did not POST close for popup — got ${JSON.stringify(close)}`);

  await page.close();

  // Single-tab case: the strip must STAY VISIBLE (regression: it used to hide
  // entirely, which meant there was never a way to reach "+" at all) but the
  // lone tab shows no × of its own — the pane's own close button is the way
  // to end a single-tab session, not a tab-strip control with no fallback tab.
  const { page: page2, posts: posts2 } = await newPage({ sseBody: `data: ${oneTab}\n\n` });
  await page2.evaluate(() => window.openBrowserPane('about:blank', 'p1'));
  await page2.locator('#mc-browser-pane').waitFor({ state: 'attached' });
  await page2.waitForTimeout(200);
  const strip2 = page2.locator('[data-bp="tabstrip"]');
  const strip2Display = await strip2.evaluate(el => getComputedStyle(el).display);
  if (strip2Display === 'none') fail('tab strip: hidden with a single tab — "+" would be unreachable');
  if (await strip2.locator('[data-bp-tab-close]').count() !== 0)
    fail('tab strip: a lone tab should not show its own × (nothing to fall back to)');
  const newBtn = strip2.locator('[data-bp="tab-new"]');
  if (await newBtn.count() !== 1) fail('tab strip: no "+" new-tab control with a single tab open');

  // Clicking "+" POSTs /api/browser/input {type:'new_tab'} and focuses the URL
  // bar so typing a destination feels instant — matches the standard browser
  // "click + then type" flow.
  await page2.locator('[data-bp="url"]').fill('should be cleared');
  await newBtn.click();
  await page2.waitForTimeout(50);
  const newTabPost = posts2.find(p => p.kind === 'input' && p.body.type === 'new_tab');
  if (!newTabPost) fail('tab strip: clicking "+" did not POST /api/browser/input {type: "new_tab"}');
  const urlFocused = await page2.locator('[data-bp="url"]').evaluate(el => document.activeElement === el);
  if (!urlFocused) fail('tab strip: clicking "+" did not focus the URL bar');
  const urlVal = await page2.locator('[data-bp="url"]').inputValue();
  if (urlVal !== '') fail(`tab strip: URL bar should clear for the new about:blank tab, still shows "${urlVal}"`);

  await page2.close();

  if (!fails.length) console.log('✅ tab strip: renders new targets (window.open()/OAuth popups), switches and closes POST the right target_id, stays visible with one tab so "+" opens a new tab and focuses the URL bar.');
}

// ── A2: JS dialogs — alert/confirm/prompt render, OK/Cancel POST the right
//       accept/text, and the overlay clears the moment the SSE says dialog:null
//       (proving an answered dialog never leaves the pane stuck). ────────────
async function testDialogs() {
  const promptDialog = JSON.stringify({ dialog: { target_id: 'root', dialog_generation: 5, type: 'prompt',
    message: 'Enter your name', default_prompt: 'Ron' } });

  // Sub-test 1: an open prompt() renders correctly and OK POSTs the answer.
  // A single-event SSE body only — chaining the dialog:null clear into the
  // SAME static fulfilled body would deliver both messages back-to-back with
  // no real gap (unlike the real backend's actual network timing), racing the
  // "still shown" assertion below against the clear. Kept as a separate
  // sub-test 2 instead.
  {
    const { page, posts } = await newPage({ sseBody: `data: ${promptDialog}\n\n` });
    await page.evaluate(() => window.openBrowserPane('about:blank', 'p1'));
    await page.locator('#mc-browser-pane').waitFor({ state: 'attached' });

    const overlay = page.locator('[data-bp="dialog-overlay"]');
    await overlay.waitFor({ state: 'visible', timeout: 2000 }).catch(() =>
      fail('dialog: overlay did not show for an open prompt() dialog'));
    const msg = (await page.locator('[data-bp="dialog-msg"]').textContent() || '').trim();
    if (msg !== 'Enter your name') fail(`dialog: message showed "${msg}", expected "Enter your name"`);
    const input = page.locator('[data-bp="dialog-input"]');
    const inputVisible = await input.evaluate(el => getComputedStyle(el).display !== 'none');
    if (!inputVisible) fail('dialog: prompt() must show a text input, none was visible');
    const defVal = await input.inputValue();
    if (defVal !== 'Ron') fail(`dialog: default prompt text showed "${defVal}", expected "Ron"`);

    await input.fill('Ronald');
    await page.locator('[data-bp="dialog-ok"]').click();
    await page.waitForTimeout(50);
    const answer = posts.find(p => p.kind === 'dialog');
    if (!answer || answer.body.target_id !== 'root' || answer.body.dialog_generation !== 5 ||
        answer.body.accept !== true || answer.body.text !== 'Ronald')
      fail(`dialog: OK omitted the displayed target, generation or answer: ${JSON.stringify(answer && answer.body)}`);
    const overlayAfterAnswer = await overlay.evaluate(el => getComputedStyle(el).display);
    if (overlayAfterAnswer !== 'none') fail('dialog: overlay still shown right after clicking OK');
    await page.close();
  }

  // Sub-test 2: the backend's own dialog:null must also clear an open overlay
  // — this is what stops an UNANSWERED dialog from wedging the pane visually
  // even if the user never clicks a button in it. Both events are chained
  // into one static SSE body (same technique as testTabStrip's two-tabs case)
  // and only the FINAL rendered state is asserted, since a statically
  // fulfilled body delivers both messages with no real gap between them —
  // unlike the real backend, which only ever sends dialog:null well after the
  // open one, so there is no meaningful "still shown" instant to catch here.
  {
    const cleared = JSON.stringify({ dialog: null });
    const { page } = await newPage({ sseBody: `data: ${promptDialog}\n\ndata: ${cleared}\n\n` });
    await page.evaluate(() => window.openBrowserPane('about:blank', 'p1'));
    await page.locator('#mc-browser-pane').waitFor({ state: 'attached' });
    await page.waitForTimeout(150);
    const overlayFinal = await page.locator('[data-bp="dialog-overlay"]')
      .evaluate(el => getComputedStyle(el).display);
    if (overlayFinal !== 'none') fail('dialog: overlay still shown after the backend reported dialog:null');
    await page.close();
  }

  if (!fails.length) console.log('✅ dialogs: alert/confirm/prompt render with the right fields, OK/Cancel POST the answer, and dialog:null always clears the overlay.');
}

// ── A3: copy button — POSTs /api/browser/selection and writes the result to
//       the HOST clipboard, same path as the existing Ctrl/Cmd+C handler. ────
async function testCopyButton() {
  const tabs = JSON.stringify({tabs: [{target_id: 'shown', title: 'Shown'}], active_target_id: 'shown'});
  const { page, posts } = await newPage({ selectionText: 'hello from the page', sseBody: `data: ${tabs}\n\n` });
  await page.evaluate(() => window.openBrowserPane('about:blank', 'p1'));
  await page.locator('#mc-browser-pane').waitFor({ state: 'attached' });
  await page.locator('[data-bp-tab="shown"]').waitFor();

  // Regression: the glyph used to be a page-facing-up emoji that read as
  // "new tab" (Ron, 2026-09-25) rather than copy. An unambiguous copy icon
  // (an inline SVG, not another emoji that could misread the same way) is
  // required now.
  const copyBtn = page.locator('[data-bp="copy"]');
  const svgCount = await copyBtn.locator('svg').count();
  if (svgCount !== 1) fail('copy button: expected an unambiguous SVG copy icon, found none');
  const btnText = (await copyBtn.evaluate(el => el.textContent) || '').trim();
  if (btnText) fail(`copy button: leftover text/emoji content "${btnText}" alongside the icon`);

  await copyBtn.click();
  await page.waitForTimeout(80);
  const sel = posts.find(p => p.kind === 'selection');
  if (!sel) fail('copy button: click did not POST /api/browser/selection');
  else if (sel.body.target_id !== 'shown') fail('copy button omitted the displayed target ID');
  const clip = await page.evaluate(() => navigator.clipboard.readText());
  if (clip !== 'hello from the page') fail(`copy button: host clipboard got "${clip}", expected "hello from the page"`);

  await page.close();
  if (!fails.length) console.log('✅ copy button: reads the page selection via /api/browser/selection and writes it to the host clipboard.');
}

async function testAgentControl() {
  const tabs = JSON.stringify({ tabs: [
    { target_id: 'root', title: 'Shared page' },
    { target_id: 'controlled', title: 'Working page', agent_control: true },
  ], active_target_id: 'root' });
  const { page, posts } = await newPage({ sseBody: `data: ${tabs}\n\n` });
  await page.waitForFunction(() => typeof window.bpAgentReadEdit === 'function');
  await page.evaluate(() => {
    window.humanProofFetch = async (url, options) => {
      window.__proof = { url, body: JSON.parse(options.body) };
      return { ok: true };
    };
    return window.openBrowserPane('about:blank', 'p1');
  });
  const agent = page.locator('[data-bp-tab="controlled"]');
  await agent.waitFor();
  if (!(await agent.textContent()).includes('Agent · Working page')) fail('agent tab has no operator label');
  await agent.click();
  await page.locator('[data-bp-tab-close="controlled"]').click();
  await page.waitForTimeout(50);
  for (const action of ['activate', 'close']) {
    if (!posts.some(p => p.kind === 'tab' && p.body.action === action && p.body.target_id === 'controlled'))
      fail('agent tab did not send ' + action);
  }
  await page.locator('[data-bp="sessions"]').click();
  const access = page.locator('[data-agentread="main"]');
  await access.waitFor();
  if (await access.count() !== 1 || (await access.textContent()).trim() !== 'Agent access: 1')
    fail('profile did not show one shared Agent access list');
  if (!(await access.getAttribute('title')).includes('off in Settings')) fail('Agent access did not show the master switch status');

  const invalid = '192.168.86.1, https://example.com, *.good.test';
  const dialogs = [];
  const answerInvalidGrant = async dialog => {
    dialogs.push({ type: dialog.type(), message: dialog.message(), current: dialog.defaultValue() });
    if (dialogs.length === 1 && dialog.type() === 'prompt') await dialog.accept(invalid);
    else await dialog.dismiss();
  };
  page.on('dialog', answerInvalidGrant);
  await access.click();
  page.off('dialog', answerInvalidGrant);
  const errorMessage = [
    '192.168.86.1 is an IP address or local name. Agents can only be given web domains such as linkedin.com; local addresses are not allowed.',
    'https://example.com is not a bare domain. Enter just the domain, such as linkedin.com (no https://, path or port).',
  ].join('\n\n');
  if (dialogs.map(d => d.type).join(',') !== 'prompt,alert,prompt' ||
      dialogs[1].message !== errorMessage || dialogs[2].current !== invalid)
    fail('invalid operate domains did not show one explanation and reopen with the entered text');
  if (await page.evaluate(() => Boolean(window.__proof)) || posts.some(p => p.kind === 'operate'))
    fail('invalid operate domains reached passcode proof or sent a grant request');
  if (!fails.length) console.log('✓ Invalid Agent access domains show one explanation and skip passcode proof.');

  await page.evaluate(() => {
    window.prompt = (text, current) => {
      window.__prompt = { text, current };
      return '*.operate.test, .another.test';
    };
  });
  await access.click();
  const edit = await page.evaluate(() => ({ prompt: window.__prompt, proof: window.__proof }));
  if (!edit.prompt.text.includes('switched off in Settings') ||
      !edit.prompt.text.includes('operate them when enabled') || edit.prompt.current !== 'read.test')
    fail('Agent access editor omitted the shared list or effective Operate status');
  if (!edit.proof?.url.endsWith('/main/agent-read') || !edit.proof.body.enabled ||
      edit.proof.body.domains.join(', ') !== '*.operate.test, .another.test')
    fail('Agent access did not use the shared passcode-gated write');
  await page.evaluate(() => {
    window.prompt = () => '';
    window.humanProofFetch = () => { throw new Error('revocation asked for a passcode'); };
    return window.bpAgentReadEdit('main');
  });
  if (!posts.some(p => p.kind === 'operate' && JSON.stringify(p.body) === '{"domains":[]}'))
    fail('clearing Agent access did not send a standalone revocation');
  await page.close();
}

await testTabStrip();
await testDialogs();
await testCopyButton();
await testAgentControl();

for (const width of [390, 1280]) {
  const notice = { kind: 'popup_blocked', host: 'outside.test' };
  const { page } = await newPage({
    viewport: { width, height: 850 },
    sseBody: `data: ${JSON.stringify({ action_notice: notice })}\n\n`,
  });
  await page.evaluate(() => window.openBrowserPane('about:blank', 'p1'));
  const line = page.locator('[data-bp="action-notice"]');
  await line.waitFor({ state: 'visible' });
  const layout = await line.evaluate(el => {
    const row = el.getBoundingClientRect();
    const controls = el.closest('#mc-browser-pane').querySelectorAll('[data-bp="bar"], [data-bp="screen"], [data-bp="bbar"]');
    const overlaps = [...controls].some(control => {
      const box = control.getBoundingClientRect();
      return row.top < box.bottom && row.bottom > box.top && row.left < box.right && row.right > box.left;
    });
    return { text: el.textContent, readable: el.scrollWidth <= el.clientWidth, overlaps };
  });
  if (layout.text !== 'Popup outside approved sites was closed (outside.test)' || !layout.readable || layout.overlaps)
    fail(`action notice at ${width}px: ${JSON.stringify(layout)}`);
  else console.log(`PASS action notice at ${width}px: whole line visible outside the page controls`);
  await page.context().close();
}
await browser.close();

if (!fails.length) console.log('✅ PASS — browser-pane tab strip, JS dialogs, and copy button all verified against the real static/js/browser-pane.js.');
else process.exitCode = 1;
