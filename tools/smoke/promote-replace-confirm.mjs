// ML33: promoting a proposal onto another skill's name asks before replacing it.
//
// Real index.html, real skills-panel.js and promote-replace-confirm.js. The
// passcode prompt (window.humanProofFetch) and window.confirm are stand-ins so
// the run needs no server and types no passcode; what is checked is what the
// panel SENDS and what it asks the person.
//
//   node tools/smoke/promote-replace-confirm.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const assets = loadStaticJsCss(root);
const DIR = 'C:\\data\\skills\\_proposed\\global\\2026-06-05T00-00-00-aaaa-good-idea';
const ITEM = { directory: DIR, scope: 'cross-project', kind: 'skill', name: 'good-idea', title: 'Good idea' };
const EXPLORATION = { directory: DIR + '-x', scope: 'cross-project', kind: 'exploration', name: 'why-it-broke', title: 'Why it broke' };
const CONFLICT = {
  ok: false, conflict: 'existing_skill',
  existing: { name: 'good-idea', scope: 'global', project_id: null, description: 'A skill a person wrote by hand' },
  error: 'A global skill named "good-idea" already exists and did not come from this proposal. Nothing was installed. Confirm to replace it.',
};

const browser = await chromium.launch();
const page = await browser.newPage();
const pageErrors = [];
page.on('pageerror', e => pageErrors.push(String(e)));
await page.addInitScript(() => localStorage.setItem('walkthrough_done', '1'));
await page.route('**/*', route => {
  const path = new URL(route.request().url()).pathname;
  if (path === '/') return route.fulfill({ contentType: 'text/html', body: readFileSync(resolve(root, 'static/index.html'), 'utf8') });
  if (assets[path]) return route.fulfill({ contentType: assets[path][0], body: assets[path][1] });
  if (path === '/api/projects') return route.fulfill({ json: [] });
  if (path === '/api/config') return route.fulfill({ json: {} });
  if (path === '/api/distiller/_proposed') return route.fulfill({ json: [ITEM, EXPLORATION] });
  if (path === '/api/distiller/loop-health') return route.fulfill({ json: { alerts: [] } });
  if (path.startsWith('/api/skills')) return route.fulfill({ json: [] });
  return route.abort();
});

let checks = 0;
const pass = (msg) => { console.log('PASS ' + msg); checks++; };

// One click on a queue button, with scripted answers from the server and from
// the person. Returns every send, every confirm text and every toast.
async function run(buttonText, answers, sayYes) {
  return page.evaluate(async ({ buttonText, answers, sayYes }) => {
    const log = { sends: [], confirms: [], toasts: [] };
    const queue = answers.slice();
    window.humanProofFetch = async (url, init, opts) => {
      log.sends.push({ url, body: JSON.parse(init.body), title: opts.title, description: opts.description });
      return queue.shift();
    };
    window.confirm = (text) => { log.confirms.push(text); return sayYes; };
    const realToast = window.showToast;
    window.showToast = (t) => { log.toasts.push(String(t)); };
    try {
      let host = document.getElementById('as-queue');
      if (!host) { host = document.createElement('div'); host.id = 'as-queue'; document.body.append(host); }
      // Explorations sit behind a disclosure; open every row for the click.
      await window.loadDistillerQueue();
      for (const t of host.querySelectorAll('[onclick*="_distillerExplorationsOpen"]')) t.click();
      await new Promise(r => setTimeout(r, 150));
      const btn = [...host.querySelectorAll('button')].find(b => b.textContent.replace(/\s+/g, ' ').trim().includes(buttonText));
      if (!btn) throw new Error('no button: ' + buttonText + ' in ' + host.textContent.slice(0, 300));
      btn.click();
      await new Promise(r => setTimeout(r, 300));
    } finally { window.showToast = realToast; }
    return log;
  }, { buttonText, answers, sayYes });
}

try {
  await page.goto('http://mc.smoke.test', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => typeof window.promoteWithReplaceConfirm === 'function'
    && typeof window.loadDistillerQueue === 'function' && typeof window.showToast === 'function');
  pass('index.html loads promote-replace-confirm.js');

  // 1. The name is free: one send, no question.
  let r = await run('Promote', [{ ok: true, status: 200, body: { ok: true } }], true);
  assert.equal(r.sends.length, 1);
  assert.equal(r.confirms.length, 0);
  assert.deepEqual(r.sends[0].body, { directory: DIR, scope: 'global' });
  assert.ok(r.sends[0].url.endsWith('/api/distiller/promote'));
  assert.ok(r.toasts.some(t => t.includes('Promoted to global')), JSON.stringify(r.toasts));
  pass('a free name promotes with one send and no confirm');

  // 2. 409, the person says yes: confirm names the skill, resend carries the flag and the name.
  r = await run('Promote', [{ ok: false, status: 409, body: CONFLICT }, { ok: true, status: 200, body: { ok: true } }], true);
  assert.equal(r.confirms.length, 1);
  assert.ok(r.confirms[0].includes('"good-idea"'), r.confirms[0]);
  assert.ok(r.confirms[0].includes('global skill'), r.confirms[0]);
  assert.ok(r.confirms[0].includes('A skill a person wrote by hand'), r.confirms[0]);
  assert.ok(!r.confirms[0].includes('\u2014'), 'no em dash in the confirm');
  assert.equal(r.sends.length, 2);
  assert.equal(r.sends[0].body.replace_existing, undefined, 'the first send never carries the flag');
  assert.deepEqual(r.sends[1].body, { directory: DIR, scope: 'global', replace_existing: true, replace_name: 'good-idea' });
  assert.equal(r.sends[1].title, 'Replace skill');
  assert.ok(r.sends[1].description.includes('"good-idea"'));
  assert.ok(r.toasts.some(t => t.includes('Promoted to global')), JSON.stringify(r.toasts));
  pass('a 409 asks, names the skill, and resends with replace_existing + replace_name on yes');

  // 3. 409, the person says no: nothing more is sent, nothing is announced.
  r = await run('Promote', [{ ok: false, status: 409, body: CONFLICT }], false);
  assert.equal(r.confirms.length, 1);
  assert.equal(r.sends.length, 1);
  assert.deepEqual(r.toasts, []);
  pass('saying no sends nothing more and shows no toast');

  // 4. A second 409 (the name moved under a reframe) is shown, not looped on.
  r = await run('Promote', [{ ok: false, status: 409, body: CONFLICT }, { ok: false, status: 409, body: CONFLICT }], true);
  assert.equal(r.sends.length, 2);
  assert.equal(r.confirms.length, 1);
  assert.ok(r.toasts.some(t => t.includes('Nothing was installed')), JSON.stringify(r.toasts));
  pass('a second 409 is reported once, with no second confirm');

  // 5. Any other refusal passes straight through.
  r = await run('Promote', [{ ok: false, status: 422, body: { ok: false, error: 'too thin' } }], true);
  assert.equal(r.confirms.length, 0);
  assert.equal(r.sends.length, 1);
  assert.ok(r.toasts.includes('too thin'), JSON.stringify(r.toasts));
  pass('a refusal that is not a name conflict is not turned into a confirm');

  // 6. Backing out of the passcode prompt.
  r = await run('Promote', [null], true);
  assert.equal(r.confirms.length, 0);
  assert.deepEqual(r.toasts, []);
  pass('closing the passcode prompt does nothing');

  // 7. Reframe uses the same path and keeps reframe: true on the resend.
  r = await run('Reframe', [{ ok: false, status: 409, body: CONFLICT }, { ok: true, status: 200, body: { ok: true } }], true);
  assert.equal(r.confirms.length, 1);
  assert.equal(r.sends.length, 2);
  assert.equal(r.sends[0].body.reframe, true);
  assert.deepEqual(r.sends[1].body, { directory: DIR + '-x', scope: 'global', reframe: true, replace_existing: true, replace_name: 'good-idea' });
  pass('reframe asks the same way and resends with reframe + the name');

  assert.deepEqual(pageErrors, [], 'no page errors');
  console.log(`\n${checks} checks passed`);
} finally {
  await browser.close();
}
