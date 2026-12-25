#!/usr/bin/env node
/**
 * Desk v1 — "how posts get out" on Connections (MC-1301, docs/desk_v1/FIRE_AND_FORGET_PLAN.md unit 1;
 * static/js/desk-v1-posting-route.js), against a fake server with `desk_v1_live` ON, at 1440 and 390 wide.
 * The server's answers are fixed here (tests/test_desk_posting_route.py pins how they are decided); this pins
 * what the screen does with them: the tile's line, "Not finished" instead of Ready, the card's section, and
 * that each button opens the step that already exists. Connect's Result is in desk-v1-connect-summary-step.mjs.
 *
 * Screenshots: _scratch/posting_route/{tiles,card}_{1440,390}.png.
 *
 * RUN   cd tools/smoke && node desk-v1-posting-route.mjs
 */
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { execFileSync } from 'node:child_process';
import { chromium } from 'playwright';
import { makeServer, newPage } from './connection-language-fixture.mjs';

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const SHOTS = resolve(REPO_ROOT, '_scratch', 'posting_route');
mkdirSync(SHOTS, { recursive: true });

let bad = 0;
const check = (cond, msg, extra = '') => { if (cond) console.log('  ✓ ' + msg); else { console.error('  ✗ ' + msg + (extra ? ' — ' + extra : '')); bad++; } };

const X_TYPES = JSON.parse(execFileSync(process.env.MC_PYTHON || 'python', ['-c', `
import json, sys
sys.path.insert(0, ${JSON.stringify(REPO_ROOT)})
from mc.desk_connect import registry, resolve, type_view
got = resolve.resolve('x.com', own_hosts=('mc.smoke.test',))
svc = got.pop('service') or registry.lookup(got['host'])
print(json.dumps({**got, **type_view.project_service(svc['id'] if svc else None)}))
`], { encoding: 'utf8' }));

const BLOCK = {
  media: { code: 'media_permission', text: 'Pictures and video are not allowed yet, so a post that has them would not go out. Turn them on.', fix: 'permissions' },
  vault: { code: 'vault_locked', text: 'The Vault is locked, so the saved sign-in cannot be used. Unlock it.', fix: 'unlock' },
  secrets: { code: 'attended_only', text: 'The saved sign-in may only be used while you are here, so scheduled posts would wait. Allow it to be used without you.', fix: 'secrets' },
  hand: { code: 'not_available', text: 'LinkedIn has not approved automatic posting for this page yet. Switch it to posting by hand.', fix: 'post_by_hand' },
  nofix: { code: 'check_failed', text: 'Clayrune could not check this account.', fix: null },
};
const POSTING = {
  'ch-x-clayrune': { mode: 'automatic', blockers: [BLOCK.media] },
  'ch-x-ron': { mode: 'automatic', blockers: [BLOCK.vault, BLOCK.secrets] },
  'ch-li-page': { mode: 'post_it', blockers: [BLOCK.hand] },
  'ch-yt-clayrune': { mode: 'read_only', blockers: [] },
  'ch-reddit': { mode: 'post_it', blockers: [] },
  'ch-discord-community': { mode: 'post_it', blockers: [BLOCK.nofix] },
};

function server() {
  const srv = makeServer();
  for (const a of srv.accounts) {
    a.posting = POSTING[a.id];
    if (a.id === 'ch-li-page') Object.assign(a, { account_kind: 'organization', capability: 'direct', publish: { ready: false, reason: 'LinkedIn app review pending (w_organization_social)' } });
  }
  srv.production = true;
  srv.handle = async ({ path, J }) => { if (path !== '/api/desk/connect/types') return false; await J(X_TYPES); return true; };
  return srv;
}

const text = (page, sel) => page.$eval(sel, (e) => e.textContent.replace(/\s+/g, ' ').trim());
const noteOf = (page, id) => text(page, `[data-conn-tile="${id}"] [data-conn-tile-note]`);
const statusOf = (page, id) => text(page, `[data-conn-tile="${id}"] [data-conn-tile-status]`);
// One step in the page: the panel repaints as its data arrives, which detaches an element a locator is still holding.
const scrollTo = (page, sel) => page.$eval(sel, (e) => e.scrollIntoView({ block: 'nearest' }));
const overflow = (page) => page.evaluate(() => { const p = document.querySelector('[data-connections]'); return [document.documentElement.scrollWidth - window.innerWidth, p.scrollWidth - p.clientWidth]; });

async function openCard(page, id) {
  await page.click(`[data-conn-tile="${id}"]`);
  await page.waitForSelector(`[data-conn-account="${id}"] [data-posting]`, { timeout: 4000 });
  return `[data-conn-account="${id}"] [data-posting]`;
}

async function run(browser, width, height) {
  console.log(`\n== ${width}px ==`);
  const open = () => newPage(browser, { srv: server(), width, height, wizard: true });

  {
    const { ctx, page, pageErrors } = await open();
    check(await noteOf(page, 'ch-x-clayrune') === BLOCK.media.text, 'tile: the one thing left is said on the tile', await noteOf(page, 'ch-x-clayrune'));
    check(await statusOf(page, 'ch-x-clayrune') === 'Not finished', 'tile: signed in but blocked is "Not finished", not "Ready"', await statusOf(page, 'ch-x-clayrune'));
    check(/\(\+1 more\)$/.test(await noteOf(page, 'ch-x-ron')), 'tile: two things left are counted', await noteOf(page, 'ch-x-ron'));
    check(await noteOf(page, 'ch-yt-clayrune') === 'Clayrune only reads this account', 'tile: read only', await noteOf(page, 'ch-yt-clayrune'));
    check(await noteOf(page, 'ch-reddit') === 'You press Post it when it is time', 'tile: Post it', await noteOf(page, 'ch-reddit'));
    const [doc, pane] = await overflow(page);
    check(doc <= 0 && pane <= 0, 'tiles: no horizontal scroll', `page +${doc}, pane +${pane}`);
    await scrollTo(page, '[data-conn-tile="ch-x-clayrune"]');
    await page.screenshot({ path: resolve(SHOTS, `tiles_${width}.png`) });

    const card = await openCard(page, 'ch-x-clayrune');
    check(await text(page, `${card} [data-posting-fix]`) === 'Open Permissions', 'card: the blocker carries its button');
    check(!(await page.$(`${card} [data-posting-ready]`)), 'card: no "Ready." with a blocker left');
    await scrollTo(page, card);
    await page.screenshot({ path: resolve(SHOTS, `card_${width}.png`) });
    await page.click(`${card} [data-posting-fix="permissions"]`);
    await page.waitForSelector('[data-cfw][data-cfw-step="permissions"]', { timeout: 5000 }).catch(() => {});
    const step = await page.evaluate(() => window.DeskV1ConnectWizard.state().step);
    check(step === 'permissions', '"Open Permissions" opens the existing Permissions step for this account', 'step ' + step);
    check(pageErrors.length === 0, 'no page errors', pageErrors.join(' | '));
    await ctx.close();
  }

  {
    const { ctx, page, pageErrors } = await open();
    await page.evaluate(() => {
      window.__opened = [];
      window.openVaultUnlock = () => window.__opened.push('unlock');
      window.openSecretsVault = () => window.__opened.push('secrets');
      window.humanProofFetch = async (url, opts) => { window.__opened.push(url + ' ' + opts.body); return null; };
    });
    const card = await openCard(page, 'ch-x-ron');
    check((await page.$$(`${card} [data-posting-blocker]`)).length === 2, 'card: every blocker is listed');
    await page.click(`${card} [data-posting-fix="unlock"]`);
    await page.click(`${card} [data-posting-fix="secrets"]`);
    check(JSON.stringify(await page.evaluate(() => window.__opened)) === '["unlock","secrets"]', '"Unlock" and "Open Secrets" open the existing prompts');
    await page.evaluate(() => { window.__opened.length = 0; });
    await page.click('[data-conn-tile="ch-li-page"]');
    await page.click('[data-conn-account="ch-li-page"] [data-posting-fix="post_by_hand"]');
    const sent = await page.evaluate(() => window.__opened);
    check(sent.length === 1 && /ch-li-page \{"capability":"manual"\}/.test(sent[0]), '"Post by hand" asks the existing passcode-gated change', JSON.stringify(sent));
    const nofix = await openCard(page, 'ch-discord-community');
    check(!(await page.$(`${nofix} [data-posting-fix]`)), 'card: a blocker no step clears has no button');
    check(pageErrors.length === 0, 'no page errors', pageErrors.join(' | '));
    await ctx.close();
  }
}

const browser = await chromium.launch();
try {
  await run(browser, 1440, 900);
  await run(browser, 390, 844);
} finally { await browser.close(); }
console.log(bad ? `\n${bad} check(s) FAILED` : '\nAll checks passed');
process.exit(bad ? 1 : 0);
