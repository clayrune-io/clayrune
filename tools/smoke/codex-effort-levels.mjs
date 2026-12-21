#!/usr/bin/env node
// The effort pickers offer Codex the levels its chosen model lists, at desktop
// and phone size: Settings > Providers, and the agent editor.
import assert from 'node:assert/strict';
import {readFileSync, mkdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {dirname, resolve} from 'node:path';
import {chromium} from 'playwright';
import {loadStaticJsCss} from './_static.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const STATIC = loadStaticJsCss(ROOT);
const SHOTS = resolve(ROOT, '_scratch/codex-effort-levels');
mkdirSync(SHOTS, {recursive: true});
const BASE = ['low', 'medium', 'high'], ALL = [...BASE, 'xhigh', 'max'];
const registry = [
  {name:'claude', display_name:'Claude Code', models:[{id:'claude-a',label:'Claude A'}], efforts:ALL, model_efforts:{}, tiers:{}},
  {name:'codex', display_name:'Codex CLI', models:[{id:'gpt-all',label:'GPT all'},{id:'gpt-mid',label:'GPT mid'},{id:'gpt-none',label:'GPT none'}],
    efforts:BASE, model_efforts:{'gpt-all':ALL, 'gpt-mid':[...BASE,'xhigh']}, tiers:{best:'gpt-all'}},
];
const browser = await chromium.launch();
try {
  for (const width of [1440, 390]) {
    const saved = {codex:{model:'gpt-none', effort:'high'}};
    const puts = [], errors = [];
    const page = await (await browser.newContext({viewport:{width, height:1000}})).newPage();
    page.on('pageerror', e => errors.push(e.message));
    await page.addInitScript(() => { localStorage.setItem('walkthrough_done','1');
      sessionStorage.setItem('mc.providerCardsOpen.v1', JSON.stringify({codex:true})); });
    const config = {setup_completed:true, default_provider:'codex', provider_defaults:saved};
    await page.route('**/*', route => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname;
      const json = data => route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(data)});
      if (path === '/') return route.fulfill({status:200,contentType:'text/html',body:readFileSync(resolve(ROOT,'static/index.html'),'utf8')});
      if (STATIC[path]) return route.fulfill({status:200,contentType:STATIC[path][0],body:STATIC[path][1]});
      if (path === '/api/projects') return json([{id:'p', name:'P', emoji:'', status:'active', tags:[], provider:'', provider_overrides:{}}]);
      if (path === '/api/agent/providers') return json({default:'codex', providers:registry.map(p => ({...p,installed:true,auth_status:'ok',capabilities:{},default:p.name === 'codex'}))});
      if (path === '/api/characters/global/example') return json({name:'example',body:'x',engine:{provider:'codex',model:'gpt-all',effort:'max'}});
      if (path === '/api/engine/preferences') return json({default_provider:'codex', project_provider:'', providers:registry.map(p => {
        const defaults = saved[p.name] || {};
        return {...p, defaults, overrides:{}, effective:{provider:p.name, model:defaults.model || '', requested_model:defaults.model || '', model_source:'global', effort:defaults.effort || ''}};
      })});
      if (path === '/api/config') {
        if (req.method() !== 'PUT') return json(config);
        const body = req.postDataJSON(); puts.push(body.provider_defaults);
        Object.assign(saved.codex, body.provider_defaults?.codex);
        if (body.provider_defaults?.codex?.effort) saved.codex.effort_picked = body.provider_defaults.codex.effort;
        return json({ok:true});
      }
      if (path === '/api/local-auth/status') return json({configured:true});
      if (path === '/api/avatars') return json({figures:[]});
      return route.abort();
    });
    const offered = sel => page.locator(sel + ' option').evaluateAll(os => os.map(o => o.value).filter(Boolean));
    await page.goto('http://mc.smoke.test/',{waitUntil:'domcontentloaded'});
    await page.waitForFunction(() => typeof window.openSettings === 'function' && typeof allProjects !== 'undefined' && allProjects.length);
    await page.evaluate(async () => { await window.openSettings(); window.drillSettings('providers');
      const i = [...document.querySelector('[data-cat="providers"]').children].filter(e => e.classList.contains('settings-section'))
        .findIndex(e => e.querySelector('.settings-section-title')?.textContent.trim() === 'Connections');
      window.drillSettingsSub(i); });
    const model = '#engine-pref-global-codex-model', effort = '#engine-pref-global-codex-effort';
    await page.waitForSelector(effort);
    assert.deepEqual(await offered(effort), BASE, 'a model without a list: low, medium, high');
    for (const [pick, want] of [['gpt-mid',[...BASE,'xhigh']], ['gpt-all',ALL], ['tier:best',ALL], ['',BASE], ['gpt-all',ALL]]) {
      await page.locator(model).selectOption(pick);
      await page.waitForFunction(([s, n]) => [...document.querySelectorAll(s + " option")].filter(o => o.value).length === n, [effort, want.length], {timeout:5000}).catch(() => {});
      assert.deepEqual(await offered(effort), want, `levels after choosing ${pick || 'the default'}`);
    }
    await page.locator(effort).selectOption('max');
    assert.equal(await page.locator('.prov-row[data-provider="codex"]').getByText('was not chosen for this provider').count(), 0);
    await page.locator('#vendor-draft-save').click();
    await page.waitForSelector('[data-modal-id^="__human-proof-"]');
    await page.evaluate(() => { const id = document.querySelector('[data-modal-id^="__human-proof-"]').dataset.modalId;
      document.getElementById('hp-passcode-' + id).value = 'x'; window._hpSubmit(id); });
    await page.waitForFunction(() => document.querySelector('#vendor-draft-bar')?.hidden);
    assert.deepEqual(puts, [{codex:{model:'gpt-all', effort:'max'}}]);
    await page.waitForFunction(s => document.querySelector(s)?.value === 'max', effort);
    await page.locator(effort).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(SHOTS,`settings-${width}.png`)});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    await page.evaluate(() => window.closeModalById('__settings'));

    await page.evaluate(() => window.openPersonaEditor('p','global','example'));
    await page.waitForSelector('#pe-effort');
    assert.deepEqual(await offered('#pe-effort'), ALL);
    assert.equal(await page.locator('#pe-effort').inputValue(), 'max');
    await page.locator('#pe-provider').selectOption('claude');
    await page.locator('#pe-effort').selectOption('max');
    await page.locator('#pe-provider').selectOption('codex');
    assert.equal(await page.locator('#pe-effort').inputValue(), '', "Claude's max is not carried over to Codex");
    assert.deepEqual(await offered('#pe-effort'), BASE);
    await page.locator('#pe-model').selectOption('gpt-mid');
    assert.deepEqual(await offered('#pe-effort'), [...BASE,'xhigh']);
    await page.screenshot({path:resolve(SHOTS,`agent-${width}.png`)});
    assert.deepEqual(errors.filter(e => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e)), []);
    console.log(`PASS ${width}px: levels follow the model in Settings and in the agent editor`);
  }
} finally { await browser.close(); }
