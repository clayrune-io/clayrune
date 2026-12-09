#!/usr/bin/env node
/**
 * The "Tell <agent> what to change" box and the one Desk conversation. Live, no
 * screen has that box any more; on the review screen, the one place it reached an
 * agent, a person asks the Desk agent and the instruction waits for their press.
 * A fake server stands in for /api/desk/* (the server half is pinned by
 * tests/test_desk_agent_place_review.py).
 *
 *   1. No box          -> review, post, project and video screens: one agent field.
 *   2. Request changes -> opens the Desk agent window.
 *   3. Question        -> POSTs {place: version}; no button, nothing revised.
 *   4. Change          -> nothing is sent until the press; one revise with the note.
 *   5. Left            -> from another screen the press sends nothing.
 *   6. No campaign     -> a post with no campaign is sent from the post surface.
 *
 * RUN   cd tools/smoke && node desk-v1-agent-review.mjs
 */
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import { agentFields, agentWindow, boot, root, reloadDesk } from './_desk-one-agent.mjs';

const shots = resolve(root, '_scratch/agent-review');
mkdirSync(shots, { recursive: true });
const NOTE = 'Open with the restore point, and cut the second sentence.';

async function run(browser, width) {
  const revises = [];
  const routes = (request, path, json, srv) => {
    const m = path.match(/^\/api\/desk\/pieces\/([^/]+)\/versions\/([^/]+)\/revise$/);
    if (m) {
      // mc/desk_revise_turn.py: the server marks the named reply sent, and answers a repeat with the first result.
      const body = request.postDataJSON();
      const turn = srv.thread.find((row) => row.id === body.desk_turn?.turn_id);
      if (turn?.outcome?.status === 'sent') return json({ ok: true, session_id: turn.outcome.session_id, repeat: true }, 202);
      // mc/desk_revise_launch.py: a send that may have started a writer is refused until a person presses Send again.
      if (turn?.outcome?.status === 'launching' && !body.desk_turn.again) {
        return json({ error: 'the first send could not be confirmed', code: 'unconfirmed' }, 409);
      }
      if (srv.unconfirmedNext) {
        srv.unconfirmedNext = false;
        turn.outcome = { kind: 'revise', status: 'launching', launch_id: 'l-1' };
        return json({ error: 'the first send could not be confirmed', code: 'unconfirmed' }, 409);
      }
      revises.push({ piece: m[1], version: m[2], body });
      if (turn?.outcome) turn.outcome = { kind: 'revise', status: 'sent', session_id: 's-1' };
      return json({ session_id: 's-1' }, 202);
    }
    if (path === '/api/desk/pieces') return json(srv.workspace.pieces || []);
    return undefined;
  };
  const { context, page, srv } = await boot(browser, { viewport: { width, height: 900 }, routes });
  try {
    const agent = agentWindow(page, srv);
    const action = agent.win.locator('[data-place-action]');
    const target = await page.evaluate(() => {
      for (const family of window.DeskV1Store.state().families) {
        const version = family.campaignId && family.versions.find((v) => v.state === 'needs_review');
        if (version) return { campaignId: family.campaignId, familyId: family.id, versionId: version.id, projectId: 'clayrune' };
      }
      return null;
    });
    assert.ok(target, 'the fixtures hold a post waiting for review');
    const go = async (route, params) => {
      await agent.close();
      await page.evaluate(([r, p]) => window.deskV1Nav(r, p), [route, params]);
    };

    // 1. One agent field on each screen that had the box.
    for (const [route, params, ready] of [
      ['project', { projectId: target.projectId }, '.desk-v1-project-posy'],
      ['piece', target, '.desk-v1-piece'],
      ['video', { campaignId: target.campaignId }, '#desk-v1-body > *'],
      ['review', target, '.desk-v1-review'],
    ]) {
      await go(route, params);
      await page.locator(ready).first().waitFor({ state: 'attached' });
      assert.equal(await page.locator('.desk-v1-posy-box').count(), 0, `${route}: no box of its own`);
      assert.equal(await agentFields(page), 1, `${route}: one agent field`);
    }

    // 2. Request changes opens the window.
    await page.locator('[data-act-request]').click();
    await agent.win.waitFor();

    // 3. A question changes nothing.
    srv.reply = () => ({ reply: 'It reads well.' });
    const asked = await agent.send('does it read well?');
    assert.deepEqual([asked.place.surface, asked.place.revise, asked.place.piece_id, asked.place.campaign_id],
      ['campaign', target.versionId, target.familyId, target.campaignId]);
    assert.equal(asked.context, undefined);
    assert.equal(await action.count(), 0);

    // 4. A change waits for the press.
    const revise = (versionId) => () => {
      const out = { version_id: versionId, note: NOTE };
      return { reply: 'I can ask for that.', turn: { revise: out, outcome: { kind: 'revise', status: 'proposed' } }, fields: { revise: out } };
    };
    srv.reply = revise(target.versionId);
    await agent.send('start with the restore point');
    await action.waitFor();
    assert.equal(revises.length, 0, 'nothing is sent before the press');
    await page.screenshot({ path: resolve(shots, `offered_${width}.png`) });
    await action.click();
    await agent.win.locator('[data-place-note]').last().filter({ hasText: 'Sent.' }).waitFor();
    const reply = { agent_ref: 'global:dave', turn_id: srv.thread.findLast((row) => row.revise).id };
    assert.deepEqual(revises, [{ piece: target.familyId, version: target.versionId, body: { note: NOTE, desk_turn: reply } }]);
    assert.equal(await action.count(), 0);
    // The server, not the page, says it was sent: the same reply sent again launches nothing.
    const again = await page.evaluate(([url, body]) => window.DeskV1Store.api('POST', url, body),
      [`/api/desk/pieces/${target.familyId}/versions/${target.versionId}/revise`, { note: NOTE, desk_turn: reply }]);
    assert.equal(again.repeat, true);
    assert.equal(revises.length, 1, 'a repeat send for the same reply is answered, not sent');

    // 4b. A send that cannot be confirmed is not sent again by a plain press: the reply says so
    // and offers Send again, and that press names itself.
    srv.reply = revise(target.versionId);
    srv.unconfirmedNext = true;
    await agent.send('once more, start with the restore point');
    await action.click();
    const unsure = agent.win.locator('[data-place-note="error"]').filter({ hasText: 'could not be confirmed' });
    await unsure.waitFor();
    assert.equal(await action.textContent(), 'Send again');
    assert.equal(revises.length, 1, 'the unconfirmed send launched nothing more');
    await page.screenshot({ path: resolve(shots, `unconfirmed_${width}.png`) });
    await action.click();
    await agent.win.locator('[data-place-note]').last().filter({ hasText: 'Sent.' }).waitFor();
    const second = { agent_ref: 'global:dave', turn_id: srv.thread.findLast((row) => row.revise).id };
    assert.deepEqual(revises.at(-1).body, { note: NOTE, desk_turn: { ...second, again: true } });
    assert.equal(revises.length, 2);
    revises.length = 1;   // the rest of this run counts the first send only
    await page.evaluate(() => document.querySelectorAll('#toast-container .toast').forEach((t) => t.remove()));   // the refusal's toast sits over the bar at 390

    // 5. From another screen the press sends nothing.
    await agent.send('and again');
    await action.waitFor();
    await go('project', { projectId: target.projectId });
    await agent.open();
    await action.click();
    await agent.win.locator('[data-place-note="error"]').filter({ hasText: 'Open that version' }).waitFor();
    assert.equal(revises.length, 1);

    // 6. A post with no campaign.
    const alone = await page.evaluate((from) => {
      const families = window.DeskV1Store.state().families;
      const copy = structuredClone(families.find((f) => f.id === from.familyId));
      Object.assign(copy, { id: 'p-alone', campaignId: null, projectId: from.projectId });
      copy.versions = [{ ...copy.versions.find((v) => v.id === from.versionId), id: 'v-alone' }];
      families.push(copy);
      return { versionId: 'v-alone', projectId: from.projectId };
    }, target);
    await go('review', alone);
    await page.locator('.desk-v1-review').waitFor();
    srv.reply = () => ({ reply: 'Noted.' });
    const lone = await agent.send('is this one fine?');
    assert.deepEqual([lone.place.surface, lone.place.revise, lone.place.piece_id, lone.place.campaign_id],
      ['piece', 'v-alone', 'p-alone', null]);

    // 7. After a reload a sent instruction stays sent; the one never sent is still offered.
    await agent.close();
    await reloadDesk(page);
    await agent.open();
    await agent.win.locator('[data-place-note]').filter({ hasText: 'Sent.' }).first().waitFor();
    assert.equal(await agent.win.locator('[data-place-note]').filter({ hasText: 'Sent.' }).count(), 2);   // 4 and 4b
    assert.equal(await action.count(), 1);
    assert.equal(revises.length, 1);

    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    assert.deepEqual(srv.errors.filter((m) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(m)), []);
    console.log(`PASS ${width}: no box, Request changes, question, waits for the press, left the screen, no campaign`);
  } finally {
    await context.close();
  }
}

const browser = await chromium.launch();
try { await run(browser, 1440); await run(browser, 390); }
finally { await browser.close(); }
