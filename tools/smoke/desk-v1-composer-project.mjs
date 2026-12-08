import assert from 'node:assert/strict';
import { eachViewport } from './_desk-c11.mjs';

await eachViewport(async ({ width, page, editor, pieces, headerNew, save, project, campaign, close, openDesk }) => {
  await headerNew();
  assert.equal(await editor.locator('[data-composer-project-change]').textContent(), 'Choose a project');
  assert.match(await editor.locator('[data-composer-guidance]').textContent(), /Choose a project to save or submit/);
  await editor.locator('[data-composer-channel="a0"]').click();
  await editor.locator('[data-composer-text]').fill('Project-owned draft.');
  assert(await editor.locator('[data-composer-review]').isDisabled());
  assert(await editor.locator('[data-composer-save]').isDisabled());
  await project('p0');
  await campaign('c1');
  assert.match(await editor.locator('[data-composer-project-line] > span').textContent(), /For: Project 1/);
  assert.match(await editor.locator('[data-composer-campaign-note]').textContent(), /match this campaign/);
  await project('p0');
  assert.match(await editor.locator('[data-composer-campaign]').textContent(), /No campaign/);
  assert.match(await editor.locator('[data-composer-campaign-note]').textContent(), /reset to No campaign/);
  await save();
  assert.equal(pieces[0].projectId, 'p0');
  assert.equal(await editor.locator('[data-composer-project-change]').isVisible(), false);
  await close();
  await openDesk();
  await headerNew();
  assert.match(await editor.locator('[data-composer-project-line] > span').textContent(), /Clayrune/);
  await close();
  await page.locator('[data-bar-project]').selectOption('p1');
  await headerNew();
  assert.match(await editor.locator('[data-composer-project-line] > span').textContent(), /Project 1/);
  console.log(`PASS C11 project ${width}: missing ownership, campaign follows project, immutable save, remembered selection priority`);
});

await eachViewport(async ({ width, editor, headerNew }) => {
  await headerNew();
  assert.match(await editor.locator('[data-composer-project-line] > span').textContent(), /Clayrune/);
  console.log(`PASS C11 project ${width}: one project selected automatically`);
}, { oneProject: true });
