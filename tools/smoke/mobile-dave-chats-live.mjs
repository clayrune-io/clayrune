#!/usr/bin/env node
// Live-DOM regression for Ron, 2026-09-28 (phone): "why do I now see only one
// Dave conversation?" Boots the REAL :5199 dashboard at a phone viewport
// (390x844) against LIVE conversations/agent-log data (no mocked API), serves
// this checkout's JavaScript via page.route, and counts actual Dave rows
// rendered in the real DOM for the Chats tab.
//
// Requires a live Mission Control server on :5199.
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { loadStaticJsCss } from './_static.mjs';

const assets = loadStaticJsCss(fileURLToPath(new URL('../..', import.meta.url)));

async function countMobileDaveChats() {
  const browser = await chromium.launch();
  try {
    const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const page = await ctx.newPage();
    await page.route('**/static/js/**', route => {
      const asset = assets[new URL(route.request().url()).pathname];
      return asset ? route.fulfill({ contentType: asset[0], body: asset[1] }) : route.continue();
    });
    await page.goto('http://localhost:5199/', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => typeof window.openProjectModal === 'function' &&
      allProjects.some(p => p.id === 'mission_control'));
    await page.evaluate(() => window.openProjectModal('mission_control'));
    await page.waitForFunction(() => window._railSourceStatus?.('mission_control', 'conv') === 'ok' &&
      window._railSourceStatus?.('mission_control', 'log') === 'ok');
    await page.evaluate(() => window.setRailMode('mission_control', 'chats'));
    await page.waitForSelector('.conv-list-scroll .conv-row');
    const rows = await page.evaluate(() =>
      Array.from(document.querySelectorAll('.conv-row:not(.channel-row)'))
        .map(n => (n.querySelector('.conv-sub')?.textContent || '').trim()));
    return rows.filter(sub => sub.startsWith('Dave')).length;
  } finally {
    await browser.close();
  }
}

// Ground truth: how many Dave sessions actually exist right now, per the live
// agent log (the source the fix merges in). Manual-trigger only — the
// schedule-trigger head is filtered by design (noise regex), on both sides,
// unless a human joined it.
const agentLogRaw = await (await fetch('http://localhost:5199/api/project/mission_control/agent/log')).json();
const agentLog = Array.isArray(agentLogRaw) ? agentLogRaw : (agentLogRaw.entries || []);
const liveDaveManualCount = new Set(
  agentLog
    // 613bf5c6 (2026-10-01): a scheduled thread a human typed into (`human_joined`)
    // is their chat now and stays in Chats, so it counts here too.
    .filter(e => e.character && e.character.agent_name === 'Dave' && (e.trigger_type !== 'schedule' || e.human_joined))
    .map(e => e.mc_session_id || e.session_id)
).size;
assert.ok(liveDaveManualCount >= 2, `expected >=2 live manual Dave sessions to make this test meaningful, found ${liveDaveManualCount}`);

const fixedCount = await countMobileDaveChats();

console.log(`live manual Dave sessions: ${liveDaveManualCount}, mobile Chats tab: ${fixedCount}`);

assert.equal(fixedCount, liveDaveManualCount, `mobile Chats tab should show all ${liveDaveManualCount} live manual Dave rows — got ${fixedCount}`);

console.log('PASS mobile Chats tab live DOM: shows all live manual Dave rows');
