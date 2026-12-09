#!/usr/bin/env node
/**
 * A NEW campaign and the one Desk conversation. Ron 2026-11-05: he started a campaign,
 * sent a message, got the answer, and the SENT message was back in the box. The box he
 * saw is gone (Unit 17); the same path is held against the Desk agent window: the real
 * "New campaign" sheet, then send, close, reopen and repaint.
 *
 * RUN   cd tools/smoke && node desk-v1-campaign-chat-new.mjs
 */
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { agentWindow, boot } from './_desk-one-agent.mjs';
import { createFromSheet } from './_desk-new-label.mjs';

const browser = await chromium.launch();
try {
  const { context, page, srv } = await boot(browser, {
    routes(request, path, json, server) {
      const campaigns = server.workspace.campaigns;
      const method = request.method();
      if (path === '/api/desk/campaigns' && method === 'POST') {
        const body = request.postDataJSON();
        campaigns.push({ ...body, project_id: body.projectId || null });
        return json(body, 201);
      }
      const one = path.match(/^\/api\/desk\/campaigns\/([^/]+)$/);
      if (one && method === 'PATCH') {
        const row = campaigns.find((c) => c.id === one[1]);
        return row ? json(Object.assign(row, request.postDataJSON())) : json({ error: 'campaign not found' }, 404);
      }
      return undefined;
    },
  });
  const chat = agentWindow(page, srv);
  await page.evaluate(() => window.DeskV1CampaignSheet.open({ projectId: 'clayrune' }));
  const id = await createFromSheet(page);
  await page.evaluate((campaignId) => window.deskV1Nav('campaign', { campaignId, projectId: 'clayrune' }), id);
  await page.waitForSelector(`[data-campaign-drawer="${id}"]`);

  const text = 'I want to start a new campaign. The goal is 30 installs.';
  srv.reply = () => ({ reply: 'Thirty installs in a month is doable. A few questions first.' });
  let release;
  srv.gate = new Promise((done) => { release = done; });
  await chat.open();
  await chat.field.fill(text);
  await chat.field.press('Enter');
  await page.waitForSelector('.desk-v1-agent-window [data-pending]');
  // An input method or dictation committing late, while the send is out.
  await chat.field.evaluate((el, late) => { el.value = late; el.dispatchEvent(new Event('input')); }, text);
  release();
  srv.gate = null;
  await chat.settled();
  assert.equal(srv.posts.length, 1);
  assert.equal(srv.posts[0].place.campaign_id, id);
  const empty = async (step) => assert.equal(await chat.field.inputValue(), '', `the sent message came back after ${step}`);
  await empty('the answer');
  await chat.close();
  await chat.open();
  await empty('closing and reopening the window');
  await page.waitForTimeout(1500);
  await page.evaluate(() => window.deskV1Render());
  await empty('a repaint');
  assert.equal(await page.locator('[data-bar-message]').inputValue(), '');
  assert.deepEqual(srv.oldChat, []);
  assert.deepEqual(srv.errors, []);
  console.log("ok: a new campaign's sent message never returns to the box");
  await context.close();
} finally {
  await browser.close();
}
