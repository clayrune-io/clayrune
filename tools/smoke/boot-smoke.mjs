#!/usr/bin/env node
/**
 * Mission Control dashboard — headless boot smoke test.
 *
 * WHY THIS EXISTS
 * ---------------
 * `node --check` proves the SPA's inline <script> blocks *parse*, but it cannot
 * catch a RUNTIME throw during boot. On 2026-06-08 a temporal-dead-zone bug
 * (a `let` referenced by a function called before its declaration) threw a
 * ReferenceError at the top level of the boot script, aborting it before
 * fetchProjects() ran. The dashboard hung on its "Loading..." placeholder with
 * an empty project grid — and it shipped, because the author's open tab kept
 * the old JS (server restart != tab reload), so nobody hit a fresh load.
 *
 * This test loads the REAL static/index.html in headless Chromium and asserts
 * the project grid actually populates. A boot-aborting throw leaves the grid
 * empty, which fails the test loudly.
 *
 * It is hermetic: it fulfills the page + a canned /api/projects via Playwright
 * request interception and ABORTS every other request (CDNs + non-essential
 * API). The SPA is written to degrade on fetch failure (e.g. loadDomains()
 * falls back to a default list), so aborting exercises those real fallbacks
 * rather than guessing response shapes. No running MC server, no data, no net.
 *
 * RUN
 *   cd tools/smoke
 *   npm install
 *   npx playwright install chromium      # one-time, downloads the browser
 *   npm test
 *
 * Exit code 0 = grid rendered; 1 = boot failed / grid empty / harness error.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { chromium } from 'playwright';
import { loadStaticJsCss } from './_static.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..', '..');
const INDEX_HTML = readFileSync(resolve(REPO_ROOT, 'static', 'index.html'), 'utf8');
// The SPA's styles were extracted from the inline <style> into this file
// (modernization Phase 3 module 1) — serve the real one or the shell under
// test renders unstyled (and any future CSS-dependent assertion lies).
const APP_CSS = readFileSync(resolve(REPO_ROOT, 'static', 'css', 'app.css'), 'utf8');
// Beacon stylesheet (Phase 2 view) — same serve-or-the-shell-renders-unstyled rule.
const BEACON_CSS = readFileSync(resolve(REPO_ROOT, 'static', 'css', 'beacon.css'), 'utf8');
// Ask Claydo ES module, extracted from the inline <script> (Phase 3 module 2).
// Every extracted /static/js/*.js must be fulfilled here or the hermetic
// harness aborts its request and the SPA boots without that feature.
const CLAYDO_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'claydo.js'), 'utf8');
// Human-proof guard shared passcode modal (MC-995) — same rule as claydo.js
// above; claydo.js's persona-editor Save and other call sites now depend on
// window.humanProofFetch existing, so an unregistered module here doesn't
// just skip its own feature, it breaks every gated Save button.
const HUMAN_PROOF_MODAL_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'human-proof-modal.js'), 'utf8');
// Masked passcode/passphrase inputs — human-proof-modal.js and the vault forms render through
// window.MaskedInput, so an unregistered module here breaks every passcode prompt.
const MASKED_INPUT_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'masked-input.js'), 'utf8');
const MASKED_INPUT_CSS = readFileSync(resolve(REPO_ROOT, 'static', 'css', 'masked-input.css'), 'utf8');
// Mobile pairing ES module (Phase 3 module 3) — same rule as claydo.js above.
const MOBILE_PAIRING_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'mobile-pairing.js'), 'utf8');
// Walkthrough / tour ES module (Phase 3 module 4) — same rule as claydo.js above.
const WALKTHROUGH_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'walkthrough.js'), 'utf8');
// Skills panel ES module (Phase 3 module 5) — same rule as claydo.js above.
const SKILLS_PANEL_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'skills-panel.js'), 'utf8');
const ADDONS_PANEL_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'addons-panel.js'), 'utf8');
const PASSKEYS_PANEL_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'passkeys-panel.js'), 'utf8');
const PASSKEYS_WEBAUTHN_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'passkeys-webauthn.js'), 'utf8');
const PASSKEYS_RECOVERY_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'passkeys-recovery.js'), 'utf8');
// Media gallery ES module — same rule as claydo.js above (an unlisted module is
// ABORTED by the hermetic harness, so the SPA boots without it and any
// assertion that depends on it lies).
const MEDIA_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'media.js'), 'utf8');
// Settings drill-down ES module (Phase 3 module 6) — same rule as claydo.js above.
const SETTINGS_DRILL_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'settings-drill.js'), 'utf8');
// Settings sections ES module (Phase 3 module 7) — same rule as claydo.js above.
const SETTINGS_SECTIONS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'settings-sections.js'), 'utf8');
// Terminal pop-out ES module (Phase 3 module 8) — same rule as claydo.js above.
const TERMINAL_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'terminal.js'), 'utf8');
// Mermaid render pipeline ES module (Phase 3 module 9) — same rule as claydo.js above.
const MERMAID_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'mermaid.js'), 'utf8');
// Search-past-chats ES module (Phase 3 module 10) — same rule as claydo.js above.
const SEARCH_CHATS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'search-chats.js'), 'utf8');
// Backlog actions ES module (Phase 3 module 11) — same rule as claydo.js above.
const BACKLOG_ACTIONS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'backlog-actions.js'), 'utf8');
// Cross-project backlog ES module (Phase 3 module 12) — same rule as claydo.js above.
const CROSS_BACKLOG_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'cross-backlog.js'), 'utf8');
// Scheduler ES module (Phase 3 module 13) — same rule as claydo.js above.
const SCHEDULER_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'scheduler.js'), 'utf8');
// Scheduled-runs calendar ES module — same serve-or-it-boots-without-it rule.
const SCHEDULE_CALENDAR_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'schedule-calendar.js'), 'utf8');
const AUTOMATION_SUGGESTIONS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'automation-suggestions.js'), 'utf8');
// MCP servers ES module (Phase 3 module 14) — same rule as claydo.js above.
const MCP_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'mcp.js'), 'utf8');
// Secrets vault ES module — same rule as claydo.js above.
const SECRET_FORM_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'secret-form.js'), 'utf8');
const SECRETS_PANEL_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'secrets-panel.js'), 'utf8');
// System status ES module (Phase 3 module 15) — same rule as claydo.js above.
const SYSTEM_STATUS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'system-status.js'), 'utf8');
const RUNNING_CODE_CHIP_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'running-code-chip.js'), 'utf8');
// Update/Power/restart ES module (Phase 3 module 16) — same rule as claydo.js above.
const UPDATE_POWER_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'update-power.js'), 'utf8');
// Provider-auth ES module (Phase 3 module 17) — same rule as claydo.js above.
const PROVIDER_AUTH_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'provider-auth.js'), 'utf8');
// Schedule-banner ES module (Phase 3 module 18) — same rule as claydo.js above.
const SCHEDULE_BANNER_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'schedule-banner.js'), 'utf8');
// Provider-settings ES module (Phase 3 module 19) — same rule as claydo.js above.
const PROVIDER_SETTINGS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'provider-settings.js'), 'utf8');
// Process-manager ES module (Phase 3 module 20) — same rule as claydo.js above.
const PROCESS_MANAGER_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'process-manager.js'), 'utf8');
// Cross-project Hivemind ES module (Phase 3 module 21) — same rule as claydo.js above.
const CROSS_HIVEMIND_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'cross-hivemind.js'), 'utf8');
const FEED_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'feed.js'), 'utf8');
// Beacon ES module (Phase 2 view) — same rule as claydo.js above.
const BEACON_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'beacon.js'), 'utf8');
const MOBILE_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'mobile.js'), 'utf8');
const PROJECT_ACTIONS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'project-actions.js'), 'utf8');
const COMPOSER_EXTRAS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'composer-extras.js'), 'utf8');
const SLASH_AC_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'slash-autocomplete.js'), 'utf8');
// @mention picker — same serve-or-the-harness-aborts-it rule as every other
// extracted module. Unlisted, the composer boots without it and any assertion
// about mentions would quietly pass by testing nothing.
const MENTION_AC_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'mention-autocomplete.js'), 'utf8');
const APPEARANCE_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'appearance.js'), 'utf8');
const PROJECT_FORMS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'project-forms.js'), 'utf8');
const INTERACTIONS_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'interactions.js'), 'utf8');
const RENDER_CORE_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'render-core.js'), 'utf8');
const MODAL_MANAGER_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'modal-manager.js'), 'utf8');
const AGENT_CONSOLE_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'agent-console.js'), 'utf8');
const POINTER_DRAG_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'pointer-drag.js'), 'utf8');
const FLOOR_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'floor.js'), 'utf8');
const HIVEMIND_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'hivemind.js'), 'utf8');
const AGENT_LOG_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'agent-log.js'), 'utf8');
const DOCUMENTS_SEARCH_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'documents-search.js'), 'utf8');
const DOCUMENTS_VIEW_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'documents-view.js'), 'utf8');
const RESUME_PREVIEW_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'resume-preview.js'), 'utf8');
const CONVERSATION_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'conversation.js'), 'utf8');
const RICH_TEXT_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'rich-text.js'), 'utf8');
// Team proposal card (```mc:team```) — same serve-or-it-boots-without-it rule.
const TEAM_CARD_JS = readFileSync(resolve(REPO_ROOT, 'static', 'js', 'team-card.js'), 'utf8');
const PROJECTS_JSON = readFileSync(resolve(__dirname, 'fixtures', 'projects.json'), 'utf8');

const ORIGIN = 'http://mc.smoke.test';   // arbitrary; every request is intercepted
const BOOT_TIMEOUT_MS = 15000;

// 4x4 PNG — a stand-in custom background image.
const PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAYAAACp8Z5+AAAAEklEQVR4nGP8z8Dwn4EIwDiqEAAA//8DABjcA0/9b3pPAAAAAElFTkSuQmCC';

// Boot scenarios. Each is a fresh page with a different localStorage appearance
// state (set BEFORE first paint via addInitScript). Every one must boot and
// render the grid. These cover the appearance code paths that run during boot —
// the area that has now produced TWO boot-aborting TDZ bugs (bgMode, then
// _bgDimsLoading). The "image, NO dims" case is the one that hung the whole UI
// on 2026-06-08: a legacy image with no stored dims makes applyDashboardBackground
// call _bgLoadImageDims at boot. Without it here the test was falsely green.
const SCENARIOS = [
  { name: 'default theme (no bg)', ls: {} },
  { name: 'image bg, NO stored dims (legacy)', ls: { mc_bg_mode: 'image', mc_bg_image: PNG } },
  { name: 'image bg, with dims + framing', ls: { mc_bg_mode: 'image', mc_bg_image: PNG, mc_bg_imgw: '4', mc_bg_imgh: '4', mc_bg_zoom: '140', mc_bg_posx: '30', mc_bg_posy: '70' } },
  { name: 'solid color bg', ls: { mc_bg_mode: 'color', mc_bg_color: '#123456' } },
  { name: 'warm tone', ls: { mc_tone: 'warm' } },
  // Desk v1 (MC-977, R0 plan ground rule 5) needs all three tones green, not
  // just warm+dark — 'default theme (no bg)' above renders warm too (the
  // fallback when mc_tone is unset), so editorial had no coverage at all.
  { name: 'editorial tone', ls: { mc_tone: 'editorial' } },
  { name: 'dark tone', ls: { mc_tone: 'dark' } },
];

// Static asset map (path → [contentType, body]) shared by the boot scenarios
// and the dispatch guard. Adding a new extracted /static/js/*.js module means
// adding ONE entry here — both code paths pick it up, and the boot scenarios
// self-validate the map (a missing/typo'd entry empties the grid and fails).
const STATIC_MAP = {
  ...loadStaticJsCss(REPO_ROOT),
  '/static/css/app.css': ['text/css; charset=utf-8', APP_CSS],
  '/static/css/beacon.css': ['text/css; charset=utf-8', BEACON_CSS],
  '/static/js/claydo.js': ['text/javascript; charset=utf-8', CLAYDO_JS],
  '/static/js/human-proof-modal.js': ['text/javascript; charset=utf-8', HUMAN_PROOF_MODAL_JS],
  '/static/js/masked-input.js': ['text/javascript; charset=utf-8', MASKED_INPUT_JS],
  '/static/css/masked-input.css': ['text/css; charset=utf-8', MASKED_INPUT_CSS],
  '/static/js/mobile-pairing.js': ['text/javascript; charset=utf-8', MOBILE_PAIRING_JS],
  '/static/js/walkthrough.js': ['text/javascript; charset=utf-8', WALKTHROUGH_JS],
  '/static/js/skills-panel.js': ['text/javascript; charset=utf-8', SKILLS_PANEL_JS],
  '/static/js/addons-panel.js': ['text/javascript; charset=utf-8', ADDONS_PANEL_JS],
  '/static/js/passkeys-panel.js': ['text/javascript; charset=utf-8', PASSKEYS_PANEL_JS],
  '/static/js/passkeys-webauthn.js': ['text/javascript; charset=utf-8', PASSKEYS_WEBAUTHN_JS],
  '/static/js/passkeys-recovery.js': ['text/javascript; charset=utf-8', PASSKEYS_RECOVERY_JS],
  '/static/js/media.js': ['text/javascript; charset=utf-8', MEDIA_JS],
  '/static/js/settings-drill.js': ['text/javascript; charset=utf-8', SETTINGS_DRILL_JS],
  '/static/js/settings-sections.js': ['text/javascript; charset=utf-8', SETTINGS_SECTIONS_JS],
  '/static/js/terminal.js': ['text/javascript; charset=utf-8', TERMINAL_JS],
  '/static/js/mermaid.js': ['text/javascript; charset=utf-8', MERMAID_JS],
  '/static/js/search-chats.js': ['text/javascript; charset=utf-8', SEARCH_CHATS_JS],
  '/static/js/backlog-actions.js': ['text/javascript; charset=utf-8', BACKLOG_ACTIONS_JS],
  '/static/js/cross-backlog.js': ['text/javascript; charset=utf-8', CROSS_BACKLOG_JS],
  '/static/js/scheduler.js': ['text/javascript; charset=utf-8', SCHEDULER_JS],
  '/static/js/schedule-calendar.js': ['text/javascript; charset=utf-8', SCHEDULE_CALENDAR_JS],
  '/static/js/automation-suggestions.js': ['text/javascript; charset=utf-8', AUTOMATION_SUGGESTIONS_JS],
  '/static/js/mcp.js': ['text/javascript; charset=utf-8', MCP_JS],
  '/static/js/secret-form.js': ['text/javascript; charset=utf-8', SECRET_FORM_JS],
  '/static/js/secrets-panel.js': ['text/javascript; charset=utf-8', SECRETS_PANEL_JS],
  '/static/js/system-status.js': ['text/javascript; charset=utf-8', SYSTEM_STATUS_JS],
  '/static/js/running-code-chip.js': ['text/javascript; charset=utf-8', RUNNING_CODE_CHIP_JS],
  '/static/js/update-power.js': ['text/javascript; charset=utf-8', UPDATE_POWER_JS],
  '/static/js/provider-auth.js': ['text/javascript; charset=utf-8', PROVIDER_AUTH_JS],
  '/static/js/schedule-banner.js': ['text/javascript; charset=utf-8', SCHEDULE_BANNER_JS],
  '/static/js/provider-settings.js': ['text/javascript; charset=utf-8', PROVIDER_SETTINGS_JS],
  '/static/js/process-manager.js': ['text/javascript; charset=utf-8', PROCESS_MANAGER_JS],
  '/static/js/cross-hivemind.js': ['text/javascript; charset=utf-8', CROSS_HIVEMIND_JS],
  '/static/js/feed.js': ['text/javascript; charset=utf-8', FEED_JS],
  '/static/js/beacon.js': ['text/javascript; charset=utf-8', BEACON_JS],
  '/static/js/mobile.js': ['text/javascript; charset=utf-8', MOBILE_JS],
  '/static/js/project-actions.js': ['text/javascript; charset=utf-8', PROJECT_ACTIONS_JS],
  '/static/js/composer-extras.js': ['text/javascript; charset=utf-8', COMPOSER_EXTRAS_JS],
  '/static/js/slash-autocomplete.js': ['text/javascript; charset=utf-8', SLASH_AC_JS],
  '/static/js/mention-autocomplete.js': ['text/javascript; charset=utf-8', MENTION_AC_JS],
  '/static/js/appearance.js': ['text/javascript; charset=utf-8', APPEARANCE_JS],
  '/static/js/project-forms.js': ['text/javascript; charset=utf-8', PROJECT_FORMS_JS],
  '/static/js/interactions.js': ['text/javascript; charset=utf-8', INTERACTIONS_JS],
  '/static/js/render-core.js': ['text/javascript; charset=utf-8', RENDER_CORE_JS],
  '/static/js/modal-manager.js': ['text/javascript; charset=utf-8', MODAL_MANAGER_JS],
  '/static/js/agent-console.js': ['text/javascript; charset=utf-8', AGENT_CONSOLE_JS],
  '/static/js/pointer-drag.js': ['text/javascript; charset=utf-8', POINTER_DRAG_JS],
  '/static/js/floor.js': ['text/javascript; charset=utf-8', FLOOR_JS],
  '/static/js/hivemind.js': ['text/javascript; charset=utf-8', HIVEMIND_JS],
  '/static/js/agent-log.js': ['text/javascript; charset=utf-8', AGENT_LOG_JS],
  '/static/js/documents-search.js': ['text/javascript; charset=utf-8', DOCUMENTS_SEARCH_JS],
  '/static/js/documents-view.js': ['text/javascript; charset=utf-8', DOCUMENTS_VIEW_JS],
  '/static/js/resume-preview.js': ['text/javascript; charset=utf-8', RESUME_PREVIEW_JS],
  '/static/js/conversation.js': ['text/javascript; charset=utf-8', CONVERSATION_JS],
  '/static/js/rich-text.js': ['text/javascript; charset=utf-8', RICH_TEXT_JS],
  '/static/js/team-card.js': ['text/javascript; charset=utf-8', TEAM_CARD_JS],
};

// Hermetic router: serve the page + every extracted module + canned
// /api/projects & /api/config; abort everything else so the SPA exercises its
// real fetch-failure fallbacks. Shared by all boot scenarios.
function fulfillStaticOrAbort(route) {
  const path = new URL(route.request().url()).pathname;
  if (path === '/' || path === '/index.html')
    return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: INDEX_HTML });
  const hit = STATIC_MAP[path];
  if (hit)
    return route.fulfill({ status: 200, contentType: hit[0], body: hit[1] });
  if (path === '/api/projects')
    return route.fulfill({ status: 200, contentType: 'application/json', body: PROJECTS_JSON });
  if (path === '/api/config')
    return route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
  return route.abort();  // CDNs + non-essential API → SPA fallbacks handle it
}

async function runScenario(browser, sc) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  await page.addInitScript((ls) => {
    try { for (const k of Object.keys(ls)) localStorage.setItem(k, ls[k]); } catch (e) {}
  }, sc.ls);
  await page.route('**/*', fulfillStaticOrAbort);
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });

  let cardCount = 0, timedOut = false;
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
    cardCount = await page.locator('#projects-col .card').count();
  } catch { timedOut = true; cardCount = await page.locator('#projects-col .card').count().catch(() => 0); }

  const ok = cardCount > 0;
  if (ok) {
    console.log(`✅ ${sc.name}: booted, grid rendered ${cardCount} tile(s).`);
  } else {
    console.error(`❌ ${sc.name}: project grid never rendered (boot aborted).`);
    const colText = await page.locator('#projects-col').innerText().catch(() => '(unreadable)');
    console.error(`     #projects-col text: ${JSON.stringify(colText.slice(0, 120))}`);
    if (timedOut) console.error(`     (waited ${BOOT_TIMEOUT_MS}ms for "#projects-col .card")`);
    if (pageErrors.length) {
      console.error('     Uncaught exception(s) during boot — likely the cause:');
      pageErrors.forEach((e) => console.error(`       • ${e}`));
    } else {
      console.error('     No uncaught exception captured — check the /api/projects fetch path.');
    }
  }
  await ctx.close();
  return ok;
}

// Dispatch guard — boots the page, opens the +New composer, picks a persona, and
// drives dispatchAgent(). This is the cross-module path that broke on 2026-06-12:
// resume-preview.js (the dispatch code) referenced `pendingDispatchCharacter`, a
// module-scoped `let` in conversation.js — a ReferenceError across the ES-module
// boundary that aborted EVERY dispatch (new + resumed chats flipped to STOPPED
// with no agent spawned). The boot test never caught it because it never opened
// the composer. A clean dispatch must (a) raise no uncaught exception and (b)
// promote the optimistic tab to the server session id — proving the whole
// read + clear cross-module persona path executed.
async function runDispatchGuard(browser, reopenedLead = false) {
  const PID = 'smoke_alpha';
  const SESS = 'smoke_sess_1';
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  // The POST firing is the key signal: the regression threw inside dispatchAgent
  // (clearPendingCharacter, line ~294) BEFORE the fetch, so the dispatch endpoint
  // was never hit. If this goes true, the whole cross-module persona path ran.
  let dispatchHit = false;
  await page.route('**/*', (route) => {
    const path = new URL(route.request().url()).pathname;
    // Canned persona so the picker + cross-module character resolution run.
    if (path === '/api/characters')
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify([{ name: 'analyst', scope: 'global', display_name: 'Analyst', description: 'x', file: 'analyst.md', size: 10 }]) });
    // Canned dispatch success so the post-POST promotion path (incl.
    // clearPendingCharacter) executes end-to-end.
    if (/\/agent\/dispatch$/.test(path)) {
      dispatchHit = true;
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ ok: true, session_id: SESS, reopened_lead: reopenedLead }) });
    }
    if (reopenedLead && dispatchHit && /\/agent\/status$/.test(path)) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ sessions: [
        { session_id: SESS, status: 'idle', task: '', log_lines: ['Prior lead conversation'] },
      ] }) });
    }
    if (reopenedLead && path === `/api/project/${PID}/lead-checkin`) {
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ provider: 'gemini', checkin_reason: '', mail_supported: true, email_reason: '' }) });
    }
    // The shared fixture has project_path="" (agentPanelHTML then shows the
    // "set project_path" notice, not the composer). Patch a non-empty path for
    // the guard only — the boot scenarios keep the byte-identical fixture.
    if (path === '/api/projects') {
      const patched = JSON.parse(PROJECTS_JSON);
      if (patched[0]) patched[0].project_path = '/smoke/alpha';
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(patched) });
    }
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('❌ dispatch guard: grid never rendered (boot failed before the guard could run).');
    await ctx.close();
    return false;
  }

  const result = await page.evaluate(async ({ pid, sid, reopenedLead }) => {
    const out = { err: null, finalTab: null };
    try {
      if (typeof openProjectModal !== 'function') throw new Error('openProjectModal not defined');
      if (typeof dispatchAgent !== 'function') throw new Error('dispatchAgent not defined');
      openProjectModal(pid);
      window.agentConvNew = window.agentConvNew || {};
      agentConvNew[pid] = true;                       // force the +New composer
      if (typeof refreshModal === 'function') refreshModal();
      await new Promise((r) => setTimeout(r, 600));   // let _ensureCharacters resolve
      // Pick the persona — exercises setComposerCharacter plus the cross-module
      // getPendingCharacter/resolveCharacterMeta reads inside dispatchAgent.
      if (typeof setComposerCharacter === 'function') setComposerCharacter(pid, 'global:analyst');
      let ta = document.getElementById('agent-task-' + pid);
      if (!ta && typeof newAgentTab === 'function') {
        newAgentTab(pid);                              // the real "+ New" action
        await new Promise((r) => setTimeout(r, 400));
        ta = document.getElementById('agent-task-' + pid);
      }
      if (!ta) {
        out.diag = {
          modalWindows: document.querySelectorAll('.modal-window').length,
          textareas: Array.from(document.querySelectorAll('textarea')).map((e) => e.id || e.className),
        };
        throw new Error('composer textarea (#agent-task-' + pid + ') not rendered');
      }
      ta.value = 'smoke dispatch ping';
      if (reopenedLead) agentOutputBuffers[sid] = ['Prior lead conversation'];
      await dispatchAgent(pid);
      await new Promise((r) => setTimeout(r, 300));
      out.finalTab = activeAgentTab[pid] || null;
      if (reopenedLead && (out.finalTab !== sid || agentOutputBuffers[sid]?.[0] !== 'Prior lead conversation')) {
        throw new Error('New Chat failed to reopen the lead or replaced its existing chat buffer');
      }
    } catch (e) {
      out.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return out;
  }, { pid: PID, sid: SESS, reopenedLead });

  if (reopenedLead && !result.err) {
    try {
      await page.evaluate(pid => window.openProjectProfileDialog(pid), PID);
      const settings = page.locator('#pfd-lead-checkin');
      await settings.getByText('Your project lead follows up in its existing conversation', { exact: false }).waitFor();
      await settings.getByRole('checkbox', { name: 'Lead check-ins' }).check();
      const channel = settings.locator('[name=checkin_channel]');
      const channelValue = await channel.inputValue();
      const emailDisabled = await channel.locator('option[value=email]').evaluate(option => option.disabled);
      const interval = await settings.locator('[name=checkin_interval_minutes]').inputValue();
      if (channelValue !== 'both' || emailDisabled || interval !== '180') {
        throw new Error(`Project Profile check-ins: channel=${channelValue}, emailDisabled=${emailDisabled}, interval=${interval}`);
      }
      console.log('✅ lead check-ins: Project Profile offered Gemini email follow-up.');
    } catch (e) {
      result.err = e.message;
    }
  }

  await ctx.close();

  // EventSource/aborted-fetch noise (SSE + non-essential API are aborted) is
  // expected and not a real failure; only genuine uncaught exceptions count.
  const uncaught = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  let ok = true;
  if (result.err) { ok = false; console.error(`❌ dispatch guard: dispatchAgent threw — ${result.err}`); if (result.diag) console.error('     diag: ' + JSON.stringify(result.diag)); }
  if (uncaught.length) {
    ok = false;
    console.error('❌ dispatch guard: uncaught exception(s) during dispatch:');
    uncaught.forEach((e) => console.error(`       • ${e}`));
  }
  if (ok && !dispatchHit) {
    ok = false;
    console.error('❌ dispatch guard: dispatchAgent never reached the POST — it aborted mid-path ' +
      '(the cross-module persona code throws before the fetch in the regression this guards).');
  }
  if (ok) console.log(reopenedLead ? '✅ lead chat: New Chat reopened its existing tab and kept its buffer.'
    : '✅ dispatch guard: +New composer dispatched cleanly to the server (persona path, no cross-module throw).');
  return ok;
}

// ── Per-provider Model picker guard ──────────────────────────────────────────
// The composer's Model picker is PER PROVIDER: model ids don't cross runtimes
// (`codex -m claude-opus-5` is a hard CLI error), so switching the Agent select
// must rebuild the options AND must not leave the previous provider's model
// armed. Both halves are invisible in the DOM diff of a normal boot, and the
// pending-model map is module-scoped to conversation.js — exactly the shape of
// bug the dispatch guard above exists for.
async function runModelPickerGuard(browser) {
  const PID = 'smoke_alpha';
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  let dispatchBody = null;
  // Two installed providers so the Agent picker renders at all (it hides when
  // only claude is available), each with the catalog the real endpoint serves.
  const PROVIDERS = { providers: [
    { name: 'claude', display_name: 'Claude Code', installed: true, capabilities: {},
      models: [{ id: 'claude-sonnet-5', label: 'Sonnet 5' }, { id: 'claude-opus-5', label: 'Opus 5' }] },
    { name: 'codex', display_name: 'Codex CLI', installed: true, capabilities: {},
      models: [{ id: 'gpt-5-codex', label: 'GPT-5 Codex' }, { id: 'gpt-5', label: 'GPT-5' }] },
  ], default: 'claude' };
  await page.route('**/*', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/agent/providers')
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(PROVIDERS) });
    if (path === '/api/characters')
      return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    if (/\/agent\/dispatch$/.test(path)) {
      try { dispatchBody = JSON.parse(route.request().postData() || '{}'); } catch { dispatchBody = {}; }
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ ok: true, session_id: 'smoke_sess_model' }) });
    }
    if (path === '/api/projects') {
      const patched = JSON.parse(PROJECTS_JSON);
      if (patched[0]) patched[0].project_path = '/smoke/alpha';
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(patched) });
    }
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('❌ model picker: grid never rendered (boot failed before the guard could run).');
    await ctx.close();
    return false;
  }

  const out = await page.evaluate(async ({ pid }) => {
    const r = { err: null };
    const modelOpts = () => {
      const row = document.querySelector('#agent-panel-' + pid + ' .composer-model-row')
        || document.querySelector('.composer-model-row');
      if (!row) return null;
      return Array.from(row.querySelectorAll('option')).map((o) => o.value);
    };
    const settle = () => new Promise((res) => setTimeout(res, 350));
    try {
      openProjectModal(pid);
      window.agentConvNew = window.agentConvNew || {};
      agentConvNew[pid] = true;
      if (typeof refreshModal === 'function') refreshModal();
      await settle();
      r.claudeOpts = modelOpts();

      setComposerProvider(pid, 'codex');
      await settle();
      r.codexOpts = modelOpts();

      setComposerModel(pid, 'gpt-5-codex');
      await settle();
      r.armedOnCodex = window.getPendingDispatchModel(pid);

      // The leak check: flip back to claude — codex's pick must NOT follow.
      setComposerProvider(pid, 'claude');
      await settle();
      r.armedOnClaude = window.getPendingDispatchModel(pid);

      // ...and flipping back to codex remembers it (sticky per provider).
      setComposerProvider(pid, 'codex');
      await settle();
      r.rearmedOnCodex = window.getPendingDispatchModel(pid);

      const ta = document.getElementById('agent-task-' + pid);
      if (!ta) throw new Error('composer textarea not rendered');
      ta.value = 'smoke model ping';
      await dispatchAgent(pid);
      await new Promise((res) => setTimeout(res, 300));
    } catch (e) {
      r.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return r;
  }, { pid: PID });

  await ctx.close();

  const fails = [];
  if (out.err) fails.push(`threw — ${out.err}`);
  const uncaught = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  uncaught.forEach((e) => fails.push(`uncaught: ${e}`));
  if (!out.claudeOpts) fails.push('no Model row rendered for claude');
  else if (!out.claudeOpts.includes('claude-opus-5'))
    fails.push(`claude options missing its own models: ${JSON.stringify(out.claudeOpts)}`);
  if (!out.codexOpts) fails.push('no Model row rendered for codex (the picker Ron saw missing)');
  else {
    if (!out.codexOpts.includes('gpt-5-codex'))
      fails.push(`codex options missing gpt-5-codex: ${JSON.stringify(out.codexOpts)}`);
    if (out.codexOpts.some((v) => v.startsWith('claude-')))
      fails.push(`claude model ids leaked into the codex picker: ${JSON.stringify(out.codexOpts)}`);
  }
  if (out.armedOnCodex !== 'gpt-5-codex') fails.push(`pick not armed for codex (got ${JSON.stringify(out.armedOnCodex)})`);
  if (out.armedOnClaude) fails.push(`codex's model leaked onto claude: ${JSON.stringify(out.armedOnClaude)}`);
  if (out.rearmedOnCodex !== 'gpt-5-codex') fails.push(`per-provider pick not sticky (got ${JSON.stringify(out.rearmedOnCodex)})`);
  if (!dispatchBody) fails.push('dispatch never reached the server');
  else {
    if (dispatchBody.model !== 'gpt-5-codex') fails.push(`dispatch sent model=${JSON.stringify(dispatchBody.model)}`);
    if (dispatchBody.provider !== 'codex') fails.push(`dispatch sent provider=${JSON.stringify(dispatchBody.provider)}`);
  }

  if (fails.length) {
    console.error('❌ model picker guard:');
    fails.forEach((f) => console.error(`       • ${f}`));
    return false;
  }
  console.log('✅ model picker: per-provider options render, no cross-provider leak, chosen model reaches dispatch.');
  return true;
}


// ── Backlog live-refresh + tab-reset guard ───────────────────────────────────
// Two defects that shared one symptom ("I have to close and reopen the project"):
//
//  1. /api/projects stopped shipping the `backlog` array (counts only), so
//     _preserveOpenBacklogs() copies the PREVIOUS array back over the fresh
//     record for any open modal. Every mutation then ended in refreshSilent(),
//     which restored the pre-change list — adds, status toggles and deletes were
//     all invisible until a reopen dropped _backlogFull and forced a refetch.
//  2. closeModalById() never cleared modalActiveTab, so a project closed on the
//     Backlog tab reopened straight back onto Backlog.
//
// Both are pure client state, so only a real browser catches them.
// Claydo must survive a refresh. `mc_open_modals` skips every `__`-prefixed
// modal as transient, which is right for a terminal and wrong for a
// conversation — an accidental F5 used to cost the whole exchange, and in a
// builder mode that is an interview you would have to redo. Claydo keeps its
// own snapshot; this boots straight into one.
async function runClaydoRestoreGuard(browser) {
  const SESSION = {
    mode: 'character', minimized: false, draft: 'half-typed follow-up',
    history: [
      { role: 'user', text: 'a strict reviewer' },
      { role: 'assistant', text: 'Here is the draft.', ready: 'character-ready' },
    ],
  };
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.addInitScript((st) => {
    if (!sessionStorage.getItem('claydo-restore-seeded')) {
      localStorage.setItem('mc_claydo_session', JSON.stringify(st));
      sessionStorage.setItem('claydo-restore-seeded', '1');
    }
  }, SESSION);
  await page.route('**/*', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/projects') return route.fulfill({ status: 200,
      contentType: 'application/json', body: PROJECTS_JSON });
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(2500);
  const launchMinimized = await page.locator('[data-modal-id="__claydo"]').evaluate(
    (win) => win.classList.contains('minimized'));
  await page.evaluate(() => window.openClaydo());
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(2500);
  const out = await page.evaluate(() => {
    const win = document.querySelector('[data-modal-id="__claydo"]');
    return {
      open: !!win,
      minimized: win?.classList.contains('minimized'),
      msgs: win ? Array.from(win.querySelectorAll('.claydo-msg'))
        .map((e) => e.textContent.trim().slice(0, 40)) : [],
      draft: (document.getElementById('claydo-input') || {}).value || '',
      subtitle: (document.getElementById('claydo-subtitle') || {}).textContent || '',
      // A restored session must not immediately overwrite itself with an
      // empty one — that would make the SECOND refresh lose everything.
      saved: JSON.parse(localStorage.getItem('mc_claydo_session') || 'null'),
    };
  });
  await page.evaluate(() => window.minimizeModal('__claydo'));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(2500);
  const reloadMinimized = await page.locator('[data-modal-id="__claydo"]').evaluate(
    (win) => win.classList.contains('minimized'));
  await ctx.close();

  const fails = [];
  if (!launchMinimized) fails.push('fresh launch covered the dashboard with Claydo');
  if (out.minimized) fails.push('reload did not preserve foreground Claydo');
  if (!reloadMinimized) fails.push('reload did not preserve minimized Claydo');
  pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))
    .forEach((e) => fails.push('uncaught: ' + e));
  if (!out.open) fails.push('Claydo did not come back after a reload');
  if (!out.msgs.includes('a strict reviewer'))
    fails.push('the transcript was not replayed: ' + JSON.stringify(out.msgs));
  if (out.draft !== 'half-typed follow-up')
    fails.push('the half-typed draft was lost: ' + JSON.stringify(out.draft));
  if (!/Character workshop/.test(out.subtitle))
    fails.push('the restore came back in the wrong mode: ' + out.subtitle);
  if (!out.saved || (out.saved.history || []).length !== 2)
    fails.push('the restored session did not stay saved, so a second refresh '
      + 'would lose it: ' + JSON.stringify(out.saved && out.saved.history));

  if (fails.length) {
    console.error('FAIL claydo restore guard:');
    fails.forEach((f) => console.error(`       * ${f}`));
    return false;
  }
  console.log('OKAY claydo: the box, the transcript, the mode and the unsent draft '
    + 'all survive a page reload.');
  return true;
}

// ── Old-tour migration must never write unprompted (MC-995 follow-up) ───────
// first-run.js's firstRunNeeded() used to call _setupPersistMigration() for
// any browser carrying the pre-wizard 'walkthrough_done' flag, firing a plain
// unguarded PUT /api/config on every boot. Once the human-proof passcode
// guard (006f03e) started gating that route, this 403'd every single time —
// silently, with no user in the loop to answer a prompt — and burned an
// attempt out of the shared ten-per-window throttle on a browser that hadn't
// touched anything. Dave review of 78052d4 flagged it; the fix deletes the
// write entirely (first-run.js:843).
async function runFirstRunMigrationNoWriteGuard(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  await page.addInitScript(() => { localStorage.setItem('walkthrough_done', '1'); });
  let configPuts = 0;
  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (path === '/api/config') {
      if (req.method() === 'PUT') {
        configPuts++;
        return route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
      }
      // The exact state that used to trigger the migration write: never set
      // up server-side, but this browser already did the old combined tour.
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ setup_completed: false }) });
    }
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('❌ first-run migration guard: grid never rendered (boot failed before the guard could run).');
    await ctx.close();
    return false;
  }
  // firstRunNeeded()/the migration call used to fire ~600ms after boot
  // continuation (same timing every other first-run scenario in this file
  // waits on) — give it a real margin past that before asserting silence.
  await page.waitForTimeout(1200);
  await ctx.close();

  const uncaught = pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e));
  let ok = true;
  if (uncaught.length) {
    ok = false;
    console.error('❌ first-run migration guard: uncaught exception(s):');
    uncaught.forEach((e) => console.error(`       • ${e}`));
  }
  if (configPuts !== 0) {
    ok = false;
    console.error(`❌ first-run migration guard: booting with walkthrough_done set and `
      + `setup_completed:false fired ${configPuts} PUT /api/config request(s) — the old-tour `
      + `migration write must never fire unprompted.`);
  }
  if (ok) console.log('✅ first-run migration guard: walkthrough_done + setup_completed:false boots '
    + 'with ZERO PUT /api/config requests.');
  return ok;
}

// ── A new hire arrives with a name and a face (MC-871 defect B) ─────────────
// Never built before this: the save panel wrote Voice automatically but left
// "Goes by" and "Face" both unset, so a hire landed on the roster nameless and
// faceless until someone opened the persona editor by hand. This drives the
// REAL hand-off — a restored ready-card, "Open in editor", "Save
// character…" — through to the actual POST body that would create the file,
// so it fails if the identity fields are ever wired to a stub instead of the
// real fetch, or silently dropped again the way `agent_name` was dropped from
// create_character_route.
async function runIdentityPrefillGuard(browser) {
  const SESSION = {
    mode: 'character', minimized: false, draft: '',
    history: [
      { role: 'user', text: 'a terse code reviewer' },
      { role: 'assistant', ready: 'character-ready', text:
        'Here is the draft.\n```\n---\nname: terse-reviewer\n'
        + 'description: reviews diffs for bugs\n---\nYou review diffs. Be terse.\n```' },
    ],
  };
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.addInitScript((st) => {
    localStorage.setItem('mc_claydo_session', JSON.stringify(st));
  }, SESSION);
  const identityCalls = [];
  const createCalls = [];
  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (body) => route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify(body) });
    if (path === '/api/projects') return json(JSON.parse(PROJECTS_JSON));
    if (path === '/api/agent/providers') return json({providers: [
      {name: 'claude', display_name: 'Claude Code', installed: true,
        models: [{id: 'sonnet', label: 'Sonnet'}]},
      {name: 'codex', display_name: 'Codex', installed: true,
        efforts: ['low', 'medium', 'high'],
        models: [{id: 'gpt-6-astra', label: 'GPT-6 Astra'}]},
    ]});
    if (path === '/api/avatars') return json({
      figures: ['courier', 'scholar', 'lamplighter'], prefix: 'fig:' });
    if (path === '/api/characters/voice') return json({ voice: '## Voice\n\n- Terse.' });
    if (path === '/api/characters/identity') {
      identityCalls.push(JSON.parse(req.postData() || '{}'));
      return json({ agent_name: 'Fenwick', avatar: 'fig:courier' });
    }
    if (path === '/api/characters' && req.method() === 'POST') {
      createCalls.push(JSON.parse(req.postData() || '{}'));
      return json({ name: 'terse-reviewer', scope: 'global' });
    }
    if (path === '/api/local-auth/status') return json({ configured: true });
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (e) => pageErrors.push(e.message || String(e)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(1500);

  const out = await page.evaluate(async () => {
    const settle = (ms) => new Promise((res) => setTimeout(res, ms || 300));
    const r = { err: null };
    try {
      const win = document.querySelector('[data-modal-id="__claydo"]');
      if (!win) throw new Error('Claydo did not restore its session');
      const openEditorBtn = win.querySelector('.claydo-ready-card .claydo-ready-btn.accent');
      if (!openEditorBtn) throw new Error('no ready card rendered for the restored draft');
      openEditorBtn.click();
      await settle(300);
      const saveBtn = document.querySelector('[data-act="save"]');
      if (!saveBtn) throw new Error('the editor never opened, or has no Save action');
      saveBtn.click();
      const panel = document.querySelector('.claydo-save-panel');
      if (!panel) throw new Error('the save panel never opened');
      // Read, not filled: _claydoOpenSavePanel's description-frontmatter regex
      // used to lack /m, so it only matched when "description:" was the FIRST
      // frontmatter line — never true for the documented name-then-description
      // order (docs/PROMPT_BUILDER_DESIGN.md), leaving the field silently blank
      // on every real hand-off. The fixture above uses that documented order,
      // so this now asserts the prefill instead of papering over it.
      r.descField = panel.querySelector('#claydo-save-desc').value;
      const goBtn = panel.querySelector('#claydo-save-go');
      // Neither generation auto-fires on open any more (MC-995/Fenn R3): each
      // burned a passcode-guard attempt on every panel open, even one the
      // user abandoned without ever hitting Save. Save must therefore open
      // enabled — there is nothing pending to wait for yet.
      r.goEnabledOnOpen = !!goBtn && !goBtn.disabled;
      const answerHumanProof = async (passcode) => {
        for (let i = 0; i < 20 && !document.querySelector('[data-modal-id^="__human-proof-"]'); i++) {
          await settle(50);
        }
        const hpWin = document.querySelector('[data-modal-id^="__human-proof-"]');
        if (!hpWin) return false;
        const modalId = hpWin.dataset.modalId;
        const input = document.getElementById(`hp-passcode-${modalId}`);
        if (input) input.value = passcode;
        window._hpSubmit(modalId);
        await settle(300);
        return true;
      };
      const regenBtn = panel.querySelector('#claydo-save-voice-regen');
      const identityGenBtn = panel.querySelector('#claydo-save-identity-gen');
      regenBtn.click();
      // Checked with NO await in between the click and this read: _beginGen
      // disables Save synchronously, before the passcode modal even mounts.
      r.goDisabledDuringVoiceGen = !!goBtn && goBtn.disabled;
      r.voiceModalAnswered = await answerHumanProof('smoke-dash-passcode');
      identityGenBtn.click();
      r.goDisabledDuringIdentityGen = !!goBtn && goBtn.disabled;
      r.identityModalAnswered = await answerHumanProof('smoke-dash-passcode');
      await settle(300);
      r.agentNameField = panel.querySelector('#claydo-save-agent-name')?.value || '';
      r.avatarField = panel.querySelector('#claydo-save-avatar')?.value || '';
      r.figChips = panel.querySelectorAll('#claydo-save-figs .pe-fig').length;
      r.selectedChip = !!panel.querySelector('#claydo-save-figs .pe-fig.sel');
      r.goEnabledAfterGeneration = !!goBtn && !goBtn.disabled;
      const provider = panel.querySelector('#claydo-save-provider');
      const model = panel.querySelector('#claydo-save-model');
      r.modelDisabledByDefault = model.disabled;
      provider.value = 'claude';
      provider.dispatchEvent(new Event('change'));
      model.value = 'sonnet';
      provider.value = 'codex';
      provider.dispatchEvent(new Event('change'));
      r.modelResetOnProviderChange = model.value === '';
      r.noClaudeModelsInCodex = !Array.from(model.options).some(o => o.value === 'sonnet');
      model.value = 'gpt-6-astra';
      panel.querySelector('#claydo-save-effort').value = 'high';
      goBtn.click();
      // Save now routes through the human-proof passcode modal (MC-995) —
      // the click's async handler awaits humanProofFetch(), which does not
      // resolve until the modal is answered. Poll for it and submit a
      // fixture passcode before checking whether POST /api/characters fired.
      for (let i = 0; i < 20 && !document.querySelector('[data-modal-id^="__human-proof-"]'); i++) {
        await settle(50);
      }
      const hpWin = document.querySelector('[data-modal-id^="__human-proof-"]');
      if (hpWin) {
        const modalId = hpWin.dataset.modalId;
        const input = document.getElementById(`hp-passcode-${modalId}`);
        if (input) input.value = 'smoke-dash-passcode';
        window._hpSubmit(modalId);
      }
      await settle(500);
      const errEl = panel.querySelector('#claydo-save-err');
      r.saveErr = errEl && errEl.style.display !== 'none' ? errEl.textContent : '';
    } catch (e) {
      r.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return r;
  });
  await ctx.close();

  const fails = [];
  if (out.err) fails.push('threw - ' + out.err);
  pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))
    .forEach((e) => fails.push('uncaught: ' + e));
  if (!out.goEnabledOnOpen)
    fails.push('Save opened disabled with nothing generating yet — neither generation '
      + 'auto-fires any more (MC-995/Fenn R3), so there is nothing to wait for');
  if (!out.voiceModalAnswered)
    fails.push('clicking Generate voice never raised the human-proof passcode prompt — '
      + '/api/characters/voice is server-gated and must go through humanProofFetch');
  if (!out.identityModalAnswered)
    fails.push('clicking Choose name & face never raised the human-proof passcode prompt '
      + '— /api/characters/identity is server-gated and must go through humanProofFetch');
  if (!identityCalls.length)
    fails.push('the save panel never called /api/characters/identity — a hire would '
      + 'land with no name and no face suggested at all');
  if (out.agentNameField !== 'Fenwick')
    fails.push('the suggested name never reached the "Goes by" field: '
      + JSON.stringify(out.agentNameField));
  if (out.avatarField !== 'fig:courier')
    fails.push('the suggested face never reached the Face field: '
      + JSON.stringify(out.avatarField));
  if (out.descField !== 'reviews diffs for bugs')
    fails.push('the draft\'s frontmatter description never reached the Description '
      + 'field — a hire would save with it blank: ' + JSON.stringify(out.descField));
  if (!out.figChips) fails.push('the face-chip row never rendered any figures to pick from');
  if (!out.selectedChip)
    fails.push('the suggested face is not shown as selected among the figure chips');
  if (!out.goDisabledDuringVoiceGen)
    fails.push('Save was clickable WHILE voice was still generating — a fast click could '
      + 'ship a hire with a half-written voice nobody saw finish');
  if (!out.goDisabledDuringIdentityGen)
    fails.push('Save was clickable WHILE identity was still generating — a fast click '
      + 'could ship a hire with no name and no face nobody saw chosen');
  if (!out.goEnabledAfterGeneration)
    fails.push('Save stayed disabled after both generations settled');
  if (!out.modelDisabledByDefault || !out.modelResetOnProviderChange || !out.noClaudeModelsInCodex)
    fails.push('creation engine controls leak a model across providers');
  if (!createCalls.length)
    fails.push('clicking "Save character" never reached POST /api/characters'
      + (out.saveErr ? ' (panel showed: ' + out.saveErr + ')' : ''));
  else {
    const body = createCalls[0];
    if (body.provider !== 'codex' || body.model !== 'gpt-6-astra' || body.effort !== 'high')
      fails.push('creation did not preserve the chosen engine: ' + JSON.stringify(body));
    // The actual bar this guard exists to enforce: a newly created agent must
    // have a NON-EMPTY name and a RENDERABLE avatar — not merely that some
    // field was filled in, but that what shipped to the create endpoint is
    // what render-core.js's avatarHTML() would actually draw a face for
    // (fig:<name>, or a real emoji — not blank, not mangled ASCII).
    if (!body.agent_name || !body.agent_name.trim())
      fails.push('the created agent has no name: ' + JSON.stringify(body));
    const av = (body.avatar || '').trim();
    const isFig = av.startsWith('fig:') && av.length > 4;
    const isRenderableEmoji = av.length > 0 && /[^\x00-\x7F]/.test(av);
    if (!isFig && !isRenderableEmoji)
      fails.push('the created agent has no renderable avatar: ' + JSON.stringify(body));
  }

  if (fails.length) {
    console.error('FAIL identity-prefill guard:');
    fails.forEach((f) => console.error(`       * ${f}`));
    return false;
  }
  console.log('OKAY identity prefill: a new hire\'s save panel suggests a name and a '
    + 'face automatically, Save waits for both, and the created agent ships with '
    + 'a real name and a renderable face.');
  return true;
}

async function runClaydoQuotaErrorGuard(browser) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const message = "You've hit your weekly limit; resets tomorrow";
  await page.route('**/*', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/guide/stream') return route.fulfill({status: 200,
      contentType: 'text/event-stream', body:
        `data: ${JSON.stringify({type: 'delta', text: message})}\n\n`
        + `data: ${JSON.stringify({type: 'error', message: 'claude exit 1'})}\n\n`});
    if (path === '/api/projects') return route.fulfill({status: 200,
      contentType: 'application/json', body: PROJECTS_JSON});
    return fulfillStaticOrAbort(route);
  });
  await page.goto(ORIGIN + '/', {waitUntil: 'domcontentloaded'});
  await page.waitForTimeout(1500);
  await page.evaluate(async () => {
    await window.openClaydo();
    document.getElementById('claydo-input').value = 'Astra model coder';
    await window.submitClaydo();
  });
  const error = await page.locator('.claydo-msg.error').textContent();
  await ctx.close();
  if (!error.includes(message) || error.includes('claude exit 1')) {
    console.error('FAIL claydo: quota diagnostic was hidden: ' + error);
    return false;
  }
  console.log('OKAY claydo: a quota diagnostic survives an older server generic exit error.');
  return true;
}

async function runBacklogRefreshGuard(browser) {
  const PID = 'smoke_alpha';
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  // Server-side truth for this project's backlog. Mutations edit THIS, and the
  // modal is only correct if it re-reads it — mirroring the real endpoint split
  // (list endpoint = counts, /backlog = the items).
  let items = [{ id: 'itm_one', text: 'existing item', status: 'open', priority: 'normal',
                 created_at: '2026-08-13T10:00:00Z', attachments: [], notes: [] }];
  await page.route('**/*', (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const json = (body) => route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify(body) });
    if (/\/backlog$/.test(path) && req.method() === 'GET') return json(items);
    if (/\/backlog$/.test(path) && req.method() === 'POST') {
      const body = JSON.parse(req.postData() || '{}');
      const item = { id: 'itm_new', text: body.text, status: 'open',
                     priority: body.priority || 'normal',
                     created_at: '2026-08-13T11:00:00Z', attachments: [], notes: [] };
      items = [item, ...items];
      return json({ ok: true, item });
    }
    if (/\/backlog\/[^/]+$/.test(path) && req.method() === 'DELETE') {
      const id = path.split('/').pop();
      items = items.filter((i) => i.id !== id);
      return json({ ok: true });
    }
    if (path === '/api/projects') {
      // Counts only — exactly like the real endpoint. If the modal renders items
      // from this, the guard is testing the wrong thing.
      const patched = JSON.parse(PROJECTS_JSON);
      if (patched[0]) {
        patched[0].project_path = '/smoke/alpha';
        delete patched[0].backlog;
        patched[0].backlog_open_count = items.filter((i) => i.status === 'open').length;
        patched[0].backlog_total_count = items.length;
      }
      return json(patched);
    }
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('❌ backlog guard: grid never rendered (boot failed before the guard could run).');
    await ctx.close();
    return false;
  }

  const out = await page.evaluate(async ({ pid }) => {
    const r = { err: null };
    const settle = (ms) => new Promise((res) => setTimeout(res, ms || 450));
    const rowTexts = () => Array.from(document.querySelectorAll(
      '.backlog-list .backlog-item'))
      .map((e) => (e.innerText || '').trim());
    try {
      openProjectModal(pid);
      await settle();
      switchModalTab(pid, 'backlog');
      await settle();
      r.before = rowTexts();

      const ta = document.getElementById('backlog-input-' + pid);
      if (!ta) throw new Error('backlog composer not rendered');
      // Compose must be ABOVE the list — otherwise adding means scrolling past
      // every item, which is what buried the "Back to conversation" bar.
      const listEl = document.querySelector('.backlog-list');
      const addEl = document.querySelector('.backlog-add');
      r.composeAboveList = !!(listEl && addEl) &&
        !!(addEl.compareDocumentPosition(listEl) & Node.DOCUMENT_POSITION_FOLLOWING);

      ta.value = 'freshly added item';
      await addBacklogItem(pid);
      await settle(700);
      r.afterAdd = rowTexts();

      // Tab must NOT survive a close/reopen cycle.
      // `let modalActiveTab` (index.html top level) is a global lexical binding —
      // reachable as a bare identifier, NOT a property of window.
      const activeTab = () => (typeof modalActiveTab !== 'undefined' ? modalActiveTab : {})[pid];
      r.tabBeforeClose = activeTab();
      closeModalById(pid);   // openModals is keyed by the bare project id
      await settle(200);
      openProjectModal(pid);
      await settle();
      r.tabAfterReopen = activeTab() || 'agent';
    } catch (e) {
      r.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return r;
  }, { pid: PID });

  await ctx.close();

  const fails = [];
  if (out.err) fails.push(`threw — ${out.err}`);
  pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))
    .forEach((e) => fails.push(`uncaught: ${e}`));
  if (!Array.isArray(out.before) || !out.before.length)
    fails.push('backlog list never rendered its seeded item');
  const added = (out.afterAdd || []).some((t) => t.includes('freshly added item'));
  if (!added)
    fails.push('added item did NOT appear without a reopen — the stale-cache bug is back ' +
      `(rows: ${JSON.stringify(out.afterAdd)})`);
  if (!out.composeAboveList) fails.push('the add-item composer is not above the list');
  if (out.tabBeforeClose !== 'backlog') fails.push(`switchModalTab didn't stick (${out.tabBeforeClose})`);
  if (out.tabAfterReopen !== 'agent')
    fails.push(`reopening restored the '${out.tabAfterReopen}' tab instead of defaulting to agent`);

  if (fails.length) {
    console.error('❌ backlog guard:');
    fails.forEach((f) => console.error(`       • ${f}`));
    return false;
  }
  console.log('✅ backlog: new item renders without a reopen, compose sits above the list, tab resets on close.');
  return true;
}


// ── Backlog numbers + links guard ────────────────────
// The `#num` badge and the link panel are pure render-path work spread across
// three modules (render-core builds the HTML, project-actions supplies
// linkRowHTML/inverseLinkRowHTML/BACKLOG_LINK_TYPES, index.html owns the
// openLinkPanels set). A missing window bridge between any two of them fails
// exactly the way the inline-handler class does: silently, at click time.
//
// It also pins the two invariants the feature rests on:
//   * only ONE direction is stored; the inverse is DERIVED, so item B shows
//     "Blocks #1" without anything ever having been written to B.
//   * in_progress / blocked items RENDER. They used to match neither 'open'
//     nor 'done', and so appeared in no list at all.
async function runBacklogLinksGuard(browser) {
  const PID = 'smoke_alpha';
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  let items = [
    { id: 'itm_a', num: 1, key: 'SA-01', text: 'the blocked one', status: 'open', priority: 'normal',
      created_at: '2026-08-13T10:00:00Z', attachments: [], notes: [{ text: 'Full note body' }],
      links: [{ type: 'blocked_by', target: 'itm_b', ts: '2026-08-22T10:00:00Z' }] },
    { id: 'itm_b', num: 2, key: 'SA-02', text: 'the blocker', status: 'in_progress', priority: 'high',
      created_at: '2026-08-13T10:05:00Z', attachments: [], notes: [], links: [] },
  ];
  const linkPosts = [];
  const detailReads = [];
  await page.route('**/*', (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const json = (body) => route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify(body) });
    if (/\/backlog$/.test(path) && req.method() === 'GET' && url.searchParams.get('view') === 'list') {
      return json(items.map(({ notes, attachments, ...row }) => ({ ...row, detail_pending: true,
        notes_count: notes.length, attachments_count: attachments.length })));
    }
    if (/\/backlog\/[^/]+$/.test(path) && req.method() === 'GET') {
      const id = path.split('/').pop();
      detailReads.push(id);
      return json(items.find(i => i.id === id));
    }
    if (/\/backlog\/[^/]+\/links$/.test(path) && req.method() === 'POST') {
      const id = path.split('/').slice(-2)[0];
      const body = JSON.parse(req.postData() || '{}');
      linkPosts.push({ id, ...body });
      const target = items.find((i) => i.key === body.target);
      const item = items.find((i) => i.id === id);
      if (item && target) item.links = [...(item.links || []),
        { type: body.type, target: target.id, ts: '2026-08-22T11:00:00Z' }];
      return json({ ok: true, item });
    }
    if (path === '/api/projects') {
      const patched = JSON.parse(PROJECTS_JSON);
      if (patched[0]) {
        patched[0].project_path = '/smoke/alpha';
        delete patched[0].backlog;
        patched[0].backlog_open_count = items.length;
        patched[0].backlog_total_count = items.length;
      }
      return json(patched);
    }
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('❌ backlog-links guard: grid never rendered.');
    await ctx.close();
    return false;
  }

  const out = await page.evaluate(async ({ pid }) => {
    const r = { err: null };
    const settle = (ms) => new Promise((res) => setTimeout(res, ms || 450));
    const row = (id) => document.querySelector('.backlog-item[data-item-id="' + id + '"]');
    try {
      openProjectModal(pid);
      await settle();
      switchModalTab(pid, 'backlog');
      await settle();

      r.rowIds = Array.from(document.querySelectorAll('.backlog-list .backlog-item'))
        .map((e) => e.getAttribute('data-item-id'));
      r.keys = Array.from(document.querySelectorAll('.backlog-list .backlog-num'))
        .map((e) => (e.textContent || '').trim());
      r.placeholder = (document.getElementById('linktarget-itm_a') || {}).placeholder;
      r.statusBadges = Array.from(document.querySelectorAll('.backlog-list .status-badge'))
        .map((e) => (e.textContent || '').trim());
      r.noteBeforeOpen = document.getElementById('noteslist-itm_a').textContent;
      row('itm_a').querySelector('.notes-btn').click();
      await settle(150);
      r.noteAfterOpen = document.getElementById('noteslist-itm_a').textContent;

      // Open BOTH link panels: A stores the link, B must derive the inverse.
      for (const id of ['itm_a', 'itm_b']) {
        const btn = row(id) && row(id).querySelector('.links-btn');
        if (!btn) throw new Error('links button missing on ' + id);
        btn.click();
        await settle(150);
      }
      const panelText = (id) => {
        const el = document.getElementById('links-' + id);
        return el ? (el.innerText || '').replace(/\s+/g, ' ').trim() : '';
      };
      r.panelA = panelText('itm_a');
      r.panelB = panelText('itm_b');

      // Add a link through the real UI path (select + input + button handler).
      document.getElementById('linktype-itm_b').value = 'relates_to';
      document.getElementById('linktarget-itm_b').value = 'SA-01';
      await submitBacklogLink(pid, 'itm_b');
      await settle(700);
      r.panelBAfter = panelText('itm_b');

      // Clicking a link chip must actually move to the target.
      const chip = document.querySelector('#links-itm_a .link-chip');
      if (!chip) throw new Error('no link chip to click');
      chip.click();
      await settle(150);
      r.flashed = !!(row('itm_b') && row('itm_b').classList.contains('link-flash'));
    } catch (e) {
      r.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return r;
  }, { pid: PID });

  await ctx.close();

  const fails = [];
  if (out.err) fails.push('threw - ' + out.err);
  pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))
    .forEach((e) => fails.push('uncaught: ' + e));
  if (!(out.rowIds || []).includes('itm_b'))
    fails.push('the in_progress item did NOT render - the open-vs-closed regression is back');
  if (JSON.stringify(out.keys) !== JSON.stringify(['SA-01', 'SA-02']))
    fails.push('key badges wrong: ' + JSON.stringify(out.keys));
  if (out.placeholder !== 'SA-12')
    fails.push('link input taught the wrong key format: ' + JSON.stringify(out.placeholder));
  if (!(out.statusBadges || []).some((t) => /in.progress/i.test(t)))
    fails.push('in_progress item rendered without a status badge');
  if (out.noteBeforeOpen?.includes('Full note body') || !out.noteAfterOpen?.includes('Full note body'))
    fails.push('note body did not load on expansion');
  if (detailReads[0] !== 'itm_a' || detailReads[1] !== 'itm_b')
    fails.push('expanded items did not share their individual detail reads: ' + JSON.stringify(detailReads));
  if (!/Blocked by/i.test(out.panelA || '') || !/the blocker/i.test(out.panelA || ''))
    fails.push('stored link not shown on the source item: ' + JSON.stringify(out.panelA));
  if (!/Blocks/i.test(out.panelB || '') || !/the blocked one/i.test(out.panelB || ''))
    fails.push('inverse link not DERIVED on the target item: ' + JSON.stringify(out.panelB));
  if (!linkPosts.length)
    fails.push('submitBacklogLink never reached the server');
  else if (linkPosts[0].type !== 'relates_to' || linkPosts[0].target !== 'SA-01')
    fails.push('link POST body wrong: ' + JSON.stringify(linkPosts[0]));
  if (!/Relates to/i.test(out.panelBAfter || ''))
    fails.push('the new link did not appear without a reopen');
  if (!out.flashed) fails.push('clicking a link chip did not flash the target row');

  if (fails.length) {
    console.error('❌ backlog-links guard:');
    fails.forEach((f) => console.error('       * ' + f));
    return false;
  }
  console.log('✅ backlog links: MC-01 keys render, in_progress stays visible, the inverse is derived, chips jump.');
  return true;
}


// -- Memory modal: working state + standing positions guard -------------------
// Until this shipped, continuity and positions had no surface at all -- only
// agents could read them, so "are the positions any good?" was a question you
// could only answer by grepping the vault. Three things here fail silently:
//
//   * the handlers are inline onclick in an ES module, so every one needs a
//     window bridge (the same class inline-handler-scope-check.mjs guards).
//   * Save must SUPERSEDE -- POST the same slug and subject back. A save that
//     posted a fresh slug would quietly leave two contradictory rulings on one
//     question, which is the exact thing write_position exists to prevent.
//   * Forget must be a real DELETE. Editing a reason to "never mind" leaves a
//     ruling in the prompt block that still outranks the notes around it.
async function runMemoryPanelGuard(browser) {
  const PID = 'smoke_alpha';
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  let positions = [
    { file: 'position_obsidian.md', subject: 'Obsidian as the memory substrate',
      verdict: 'declined', reason: 'we built the graph machinery ourselves',
      expires_when: 'if the link layer rots', triggers: 'obsidian,second brain',
      decided: '2026-08-23', body: '' },
  ];
  let continuity = { threads: ['MC-903 phase 3'], commitments: ['re-measure the quota'],
    understanding: 'positions just got a surface', updated: '2026-08-24T18:07:49Z' };
  const posts = [], deletes = [], puts = [];
  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (body) => route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify(body) });
    if (/\/memory\/continuity$/.test(path)) {
      if (req.method() === 'PUT') {
        const b = JSON.parse(req.postData() || '{}');
        puts.push(b);
        continuity = Object.assign({}, continuity, b, { updated: '2026-08-24T19:00:00Z' });
        return json(continuity);
      }
      return json(continuity);
    }
    if (/\/memory\/positions\/.+$/.test(path) && req.method() === 'DELETE') {
      const gone = decodeURIComponent(path.split('/').pop());
      deletes.push(gone);
      positions = positions.filter((r) => r.file !== gone);
      return json({ ok: true });
    }
    if (/\/memory\/positions$/.test(path)) {
      if (req.method() === 'POST') {
        const b = JSON.parse(req.postData() || '{}');
        posts.push(b);
        positions = positions.map((r) => (r.subject === b.subject
          ? Object.assign({}, r, { reason: b.reason, expires_when: b.expires_when,
              triggers: b.triggers })
          : r));
        return json({ ok: true, file: 'position_' + b.slug + '.md' });
      }
      return json(positions);
    }
    if (/\/memory$/.test(path)) return json({ content: '# index\n', path: '/smoke/MEMORY.md' });
    if (path === '/api/projects') return json(JSON.parse(PROJECTS_JSON));
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('FAIL memory-panel guard: grid never rendered.');
    await ctx.close();
    return false;
  }

  const out = await page.evaluate(async ({ pid }) => {
    const r = { err: null };
    const settle = (ms) => new Promise((res) => setTimeout(res, ms || 450));
    try {
      await openMemoryModal(pid);
      await settle();
      const win = document.querySelector('[data-modal-id="__memory_' + pid + '"]');
      if (!win) throw new Error('memory modal never opened');
      r.text = (win.innerText || '').replace(/\s+/g, ' ');
      // Per-agent groups now: the ownerless bucket renders as '_shared'.
      r.threads = (document.getElementById('cont-thr-_shared-' + pid) || {}).value;
      r.cards = win.querySelectorAll('.dave-pos').length;

      // Save the working state through the real handler.
      document.getElementById('cont-thr-_shared-' + pid).value = 'one thread\ntwo thread';
      await saveContinuity(pid, '');
      await settle();

      // Edit a reason and Save -- must supersede, not fork.
      const ta = win.querySelector('.dave-pos [data-k="reason"]');
      ta.value = 'still true, and cheaper than we thought';
      await savePosition(pid, 'position_obsidian.md');
      await settle();
      r.reasonAfter = (win.querySelector('.dave-pos [data-k="reason"]') || {}).value;

      // Forget it. confirm() is stubbed true for the duration.
      const realConfirm = window.confirm;
      window.confirm = () => true;
      await forgetPosition(pid, 'position_obsidian.md');
      await settle();
      window.confirm = realConfirm;
      r.cardsAfter = win.querySelectorAll('.dave-pos').length;
      r.emptyAfter = !!win.querySelector('.dave-empty');
    } catch (e) {
      r.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return r;
  }, { pid: PID });

  await ctx.close();

  const fails = [];
  if (out.err) fails.push('threw - ' + out.err);
  pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))
    .forEach((e) => fails.push('uncaught: ' + e));
  if (!/Working state/i.test(out.text || '')) fails.push('no working-state section rendered');
  if (!/Standing positions/i.test(out.text || '')) fails.push('no positions section rendered');
  if (!/Memory index/i.test(out.text || '')) fails.push('MEMORY.md section vanished from the modal');
  if (out.threads !== 'MC-903 phase 3') fails.push('threads not loaded: ' + JSON.stringify(out.threads));
  if (out.cards !== 1) fails.push('expected 1 position card, got ' + out.cards);
  if (!puts.length) fails.push('saveContinuity never reached the server');
  else if (JSON.stringify(puts[0].threads) !== JSON.stringify(['one thread', 'two thread']))
    fails.push('continuity PUT did not split lines: ' + JSON.stringify(puts[0].threads));
  if (!posts.length) fails.push('savePosition never reached the server');
  else {
    if (posts[0].slug !== 'obsidian')
      fails.push('save forked a new slug instead of superseding: ' + JSON.stringify(posts[0].slug));
    if (posts[0].subject !== 'Obsidian as the memory substrate')
      fails.push('save lost the subject: ' + JSON.stringify(posts[0].subject));
    if (!/cheaper than we thought/.test(posts[0].reason || ''))
      fails.push('save sent the stale reason: ' + JSON.stringify(posts[0].reason));
  }
  if (out.reasonAfter !== 'still true, and cheaper than we thought')
    fails.push('the saved reason did not survive the re-render: ' + JSON.stringify(out.reasonAfter));
  if (deletes[0] !== 'position_obsidian.md')
    fails.push('forget did not DELETE the right file: ' + JSON.stringify(deletes));
  if (out.cardsAfter !== 0) fails.push('the forgotten position is still on screen');
  if (!out.emptyAfter) fails.push('no empty state after forgetting the last position');

  if (fails.length) {
    console.error('FAIL memory-panel guard:');
    fails.forEach((f) => console.error('       * ' + f));
    return false;
  }
  console.log('OKAY memory panel: working state loads and saves, a position save supersedes its own slug, Forget deletes.');
  return true;
}


// ── Scheduled Tasks modal layout guard ──────────────────────────────────────
// The modal grew from one section to three (pause switch, stewards, schedules)
// while `.scheduler-section` still carried `height: calc(100% - 56px)` and its
// own `overflow-y:auto`. Three flex items each demanding the full body height
// get shrunk to a third apiece, so every section turned into its own stunted
// scroll box: a 62px pause bar padded out with dead space, and two dozen
// schedule cards sealed inside a ~250px window with no outer scrollbar to
// reach them. Nothing threw and nothing looked broken in code review — it is a
// pure layout failure, so it needs a layout assertion.
//
// The invariant: ONE scroll container for the modal, and no section is one.
async function runSchedulerLayoutGuard(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  const page = await ctx.newPage();
  // Enough rows that the list cannot fit — the bug is only visible when the
  // content overflows.
  const SCHEDULES = Array.from({ length: 12 }, (_, i) => ({
    id: 'sch_' + i, project_id: 'smoke_alpha', project_name: 'Smoke Test Alpha',
    enabled: i % 2 === 0,
    schedule_type: 'daily', time: '09:30', days: [], task: 'Scheduled task number ' + i,
    character: i === 0 ? 'project:scout' : '',
    character_display: i === 0 ? { name: 'Posy', avatar: 'fig:courier', inherited: false } : null,
  }));
  // Consent-first automation suggestions (MC-915). One pending row so the
  // section actually renders and its layout is held to the same one-scroller
  // invariant as the rest of the modal — an empty queue hides the section, so
  // stubbing it empty would have added a DOM node nothing ever checked.
  const SUGGESTIONS = [{
    id: 'a1b2c3d4e5f6a7b8', project_id: 'smoke_alpha', project_name: 'Smoke Test Alpha',
    source: 'recurring_manual_dispatch',
    title: 'Run the nightly ledger reconciliation',
    rationale: 'Dispatched by hand 6 times on 6 different days, and no schedule covers it.',
    evidence: { count: 6, distinct_days: 6, first_seen: '', last_seen: '' },
    spec: { project_id: 'smoke_alpha', task: 'Run the nightly ledger reconciliation',
            schedule_type: 'daily', time: '14:00', character: '', continue_session: false },
  }];
  const CHARACTERS = [
    { name: 'archivist', display_name: 'archivist', scope: 'global',
      agent_name: 'Quill', avatar: 'fig:archivist', description: 'Files things' },
    { name: 'scout', display_name: 'scout', scope: 'project', project_id: 'smoke_alpha',
      agent_name: 'Posy', avatar: 'fig:courier', description: 'Looks around' },
  ];
  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (b) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(b) });
    if (path === '/api/schedules' && req.method() === 'GET') return json(SCHEDULES);
    if (path === '/api/automation/suggestions' && req.method() === 'GET') return json(SUGGESTIONS);
    if (path === '/api/config') return json({ scheduler_paused: false });
    if (path === '/api/steward/loop-health') return json({ ok: true });
    if (path === '/api/characters') return json(CHARACTERS);
    // The form's Project select is built from projects that HAVE a folder, and
    // the shared fixture ships project_path="" — without this the select is
    // empty, the picker never loads, and the guard fails for the wrong reason.
    if (path === '/api/projects') {
      const patched = JSON.parse(PROJECTS_JSON);
      if (patched[0]) patched[0].project_path = '/smoke/alpha';
      return json(patched);
    }
    if (/\/steward$/.test(path)) return json({ enabled: false });
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('SCHEDFAIL scheduler layout guard: grid never rendered.');
    await ctx.close();
    return false;
  }

  const out = await page.evaluate(async () => {
    const r = { err: null };
    const settle = (ms) => new Promise((res) => setTimeout(res, ms || 500));
    try {
      await openScheduler();
      await settle(900);
      const content = document.querySelector('[data-modal-id="__scheduler"] .modal-content');
      if (!content) { r.err = 'scheduler modal did not open'; return r; }
      const body = content.querySelector('.scheduler-body');
      r.hasBody = !!body;
      if (!body) { r.err = 'no .scheduler-body scroll container'; return r; }

      // 1. The body is the scroller, and it actually has something to scroll.
      r.bodyScrolls = body.scrollHeight > body.clientHeight + 4;
      body.scrollTop = body.scrollHeight;
      await settle(200);
      r.bodyScrolled = body.scrollTop > 10;

      // 2. No section is its own scroll box, and none is taller than its own
      //    content — that inflation IS the dead space the user sees.
      // Dead space = the gap between where the last child ends and where the
      // section's own padding ends. Summing child heights instead would count
      // margins as dead space and cry wolf on every normal layout.
      r.sections = [...content.querySelectorAll('.scheduler-section')].map((el) => {
        const cs = getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        const last = el.lastElementChild;
        const dead = last
          ? rect.bottom - parseFloat(cs.paddingBottom) - last.getBoundingClientRect().bottom
          : 0;
        return {
          overflowY: cs.overflowY,
          height: Math.round(rect.height),
          deadSpace: Math.round(dead),
          fixedHeight: cs.height,
        };
      });
      r.sectionCount = r.sections.length;

      // Consent-first automation suggestions (MC-915). The safety property is
      // that a suggestion is INERT until a human clicks Accept, so the guard
      // checks the card offers both a way in and a way out and says so — a
      // card with only an Accept button is a nag, and one with neither is a
      // dead end that leaves the row on screen forever.
      const sCards = document.querySelectorAll('#automation-suggestion-list .schedule-card');
      r.suggestionCards = sCards.length;
      const sc = sCards[0];
      if (sc) {
        const btns = [...sc.querySelectorAll('button')].map((b) => b.textContent.trim());
        r.suggestionButtons = btns;
        // Only the final action button carries the accent (modal convention).
        r.suggestionAccentBtns = [...sc.querySelectorAll('button.btn-add')]
          .map((b) => b.textContent.trim());
        r.suggestionSaysInert = /until you accept/i.test(sc.textContent || '');
      }
      r.anySectionScrolls = r.sections.some((x) => x.overflowY === 'auto' || x.overflowY === 'scroll');
      // 40px of slack: the bug left 100px+ under every section, while normal
      // collapsed margins account for well under that.
      r.anySectionInflated = r.sections.some((x) => x.deadSpace > 40);

      // 3. Every schedule row is reachable, not sealed off below the fold.
      r.cardCount = document.querySelectorAll('#schedule-list .schedule-card').length;
      const last = [...document.querySelectorAll('#schedule-list .schedule-card')].pop();
      if (last) {
        const lb = last.getBoundingClientRect();
        const bb = body.getBoundingClientRect();
        r.lastCardVisible = lb.top < bb.bottom + 2 && lb.bottom > bb.top - 2;
      }

      // 4. A scheduled task names WHO runs it. The card says so without an
      //    Edit round-trip, and the form offers the roster rather than making
      //    the persona a project-level accident.
      const who = document.querySelector('#schedule-list .sched-who');
      r.whoPill = who ? who.textContent.trim() : null;
      r.whoFace = !!(who && who.querySelector('img.av-fig'));
      r.whoPillCount = document.querySelectorAll('#schedule-list .sched-who').length;

      showScheduleForm();
      await settle(700);
      const agent = document.getElementById('sched-agent');
      r.hasAgentPicker = !!agent;
      if (agent) {
        r.agentOptions = [...agent.options].map((o) => o.value);
        r.agentGroups = [...agent.querySelectorAll('optgroup')].map((g) => g.label);
        r.agentDefaultsToInherit = agent.value === '';
        agent.value = 'project:scout';
        agent.dispatchEvent(new Event('change'));
        await settle(200);
        r.faceAfterPick = !!document.querySelector('#sched-agent-face img.av-fig');
      }
    } catch (e) {
      r.err = String((e && e.message) || e);
    }
    return r;
  });

  let ok = true;
  const fail = (m) => { console.error('SCHEDFAIL ' + m); ok = false; };
  if (out.err) fail(out.err);
  if (!out.hasBody) fail('the modal has no single .scheduler-body scroll container.');
  // 4 since MC-915: suggestions, pause switch, stewards, schedules. The
  // suggestions section is display:none when the queue is empty, so this only
  // reads 4 because the fixture stubs one pending row.
  if (out.sectionCount !== 4) fail(`expected 4 sections, saw ${out.sectionCount}.`);
  if (out.suggestionCards !== 1) fail(`expected 1 suggestion card, saw ${out.suggestionCards}.`);
  if (String(out.suggestionButtons) !== 'Dismiss,Accept') {
    fail('a suggestion must offer exactly Dismiss and Accept, saw: '
       + JSON.stringify(out.suggestionButtons));
  }
  if (String(out.suggestionAccentBtns) !== 'Accept') {
    fail('only the final action button may carry the accent, saw: '
       + JSON.stringify(out.suggestionAccentBtns));
  }
  if (!out.suggestionSaysInert) {
    fail('the suggestion card must say nothing runs until the human accepts it.');
  }
  if (out.anySectionScrolls) {
    fail('a .scheduler-section is its own scroll box — the modal must have exactly '
       + 'one scroller: ' + JSON.stringify(out.sections));
  }
  if (out.anySectionInflated) {
    fail('a .scheduler-section is taller than its content (dead space): '
       + JSON.stringify(out.sections));
  }
  if (!out.bodyScrolls) fail('the body does not overflow — the fixture should not fit.');
  if (!out.bodyScrolled) fail('the body did not scroll.');
  if (out.cardCount !== 12) fail(`expected 12 schedule cards, saw ${out.cardCount}.`);
  if (!out.lastCardVisible) fail('the last schedule card is unreachable after scrolling to the bottom.');
  if (out.whoPillCount !== 1) fail(`expected 1 "runs as" pill, saw ${out.whoPillCount}.`);
  if (!/Posy/.test(out.whoPill || '')) fail(`the card does not name who runs it: ${out.whoPill}`);
  if (!out.whoFace) fail('the "runs as" pill has no face.');
  if (!out.hasAgentPicker) fail('the schedule form has no Agent picker.');
  if (!out.agentDefaultsToInherit) fail('the Agent picker does not default to the project default.');
  if (!(out.agentOptions || []).includes('project:scout')) {
    fail('the Agent picker does not offer this project’s personas: ' + JSON.stringify(out.agentOptions));
  }
  if (!(out.agentOptions || []).includes('global:archivist')) {
    fail('the Agent picker does not offer global personas: ' + JSON.stringify(out.agentOptions));
  }
  if ((out.agentGroups || []).length !== 2) {
    fail('project and global personas are not grouped: ' + JSON.stringify(out.agentGroups));
  }
  if (!out.faceAfterPick) fail('picking an agent did not paint its face.');
  if (pageErrors.length) fail('page errors: ' + pageErrors.join(' | '));
  if (ok) {
    console.log('OKAY scheduler: one scroll container, no section is its own scroll box, '
      + `no dead space, all ${out.cardCount} schedules are reachable, a task `
      + 'names the agent that runs it (card pill + grouped picker), and a '
      + 'suggestion offers Accept + Dismiss and says nothing runs until you accept.');
  }
  await ctx.close();
  return ok;
}


// ── Scheduled-runs calendar guard ────────────────────────────────────────────
// Two things here can be confidently wrong rather than obviously broken, which
// is why they get asserted rather than eyeballed:
//
//   * recurrence expansion — a daily/cron schedule placed on the wrong weekday
//     looks completely plausible. `days` is 1=Mon..7=Sun here while JS getDay()
//     is 0=Sun..6=Sat, and cron with BOTH dom and dow restricted is a UNION,
//     not an intersection.
//   * the paused/disabled treatment — the whole point is that the grid must
//     never imply a run that cannot happen.
async function runScheduleCalendarGuard(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  const page = await ctx.newPage();
  const SCHEDULES = [
    { id: 'sch_daily', project_id: 'alpha', project_name: 'Alpha', enabled: true,
      schedule_type: 'daily', time: '09:30', days: [1, 3, 5], task: 'Weekday standup' },
    { id: 'sch_everyday', project_id: 'beta', project_name: 'Beta', enabled: true,
      schedule_type: 'daily', time: '07:00', days: [], description: 'Every single day',
      task: 'LONG PROMPT BODY: ' + 'x'.repeat(400) },
    { id: 'sch_off', project_id: 'beta', project_name: 'Beta', enabled: false,
      schedule_type: 'daily', time: '21:00', days: [], task: 'Disabled nightly' },
    { id: 'sch_interval', project_id: 'gamma', project_name: 'Gamma', enabled: true,
      schedule_type: 'interval', interval_minutes: 5, task: 'Reaction poller' },
    { id: 'sch_cron', project_id: 'delta', project_name: 'Delta', enabled: true,
      schedule_type: 'cron', cron_expr: '0 6 * * 1', task: 'Monday cron' },
    { id: 'sch_weird', project_id: 'delta', project_name: 'Delta', enabled: true,
      schedule_type: 'cron', cron_expr: '@yearly', task: 'Unparseable cron',
      next_run: '2027-01-01T00:00:00Z' },
  ];
  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (b) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(b) });
    if (path === '/api/schedules' && req.method() === 'GET') return json(SCHEDULES);
    if (/^\/api\/schedules\/[^/]+$/.test(path) && req.method() === 'PUT') {
      const id = path.split('/').pop();
      const body = JSON.parse(req.postData() || '{}');
      const rec = SCHEDULES.find((x) => x.id === id);
      if (rec) rec.enabled = body.enabled;
      return json({ ok: true });
    }
    if (path === '/api/config') return json({ scheduler_paused: false });
    // A run is coloured by the project it belongs to, using that project's own
    // accent. `gamma` deliberately has none, so the fallback is exercised too.
    if (path === '/api/projects') {
      return json([
        { id: 'alpha', name: 'Alpha', project_path: '/smoke/alpha',
          modal_color: { color: 'var(--green-text)', bg: 'var(--green-dim)' } },
        { id: 'beta', name: 'Beta', project_path: '/smoke/beta',
          modal_color: { color: 'var(--purple-text)', bg: 'var(--purple-dim)' } },
        { id: 'gamma', name: 'Gamma', project_path: '/smoke/gamma' },
        { id: 'delta', name: 'Delta', project_path: '/smoke/delta',
          modal_color: { color: 'var(--red-text)', bg: 'var(--red-dim)' } },
      ]);
    }
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('CALFAIL calendar guard: grid never rendered.');
    await ctx.close();
    return false;
  }

  const out = await page.evaluate(async () => {
    const r = { err: null };
    const settle = (ms) => new Promise((res) => setTimeout(res, ms || 400));
    try {
      const scheds = await (await fetch('/api/schedules')).json();
      // A Sunday, so the week runs Sun 2026-08-16 .. Sat 2026-08-22.
      const weekStart = new Date(2026, 7, 16, 0, 0, 0, 0);
      const wk = scalBuildWeek(scheds, weekStart);
      const dayOf = (i) => wk.days[i].items.map((it) => it.s.id);
      r.sun = dayOf(0); r.mon = dayOf(1); r.tue = dayOf(2);
      r.alwaysIds = wk.always.map((s) => s.id);
      r.unparsedIds = wk.unparsed.map((s) => s.id);
      const monTimes = wk.days[1].items.map((it) =>
        String(it.when.getHours()).padStart(2, '0') + ':' + String(it.when.getMinutes()).padStart(2, '0'));
      r.monTimes = monTimes;
      r.monSorted = monTimes.slice().sort().join() === monTimes.join();

      const c = _scalParseCron('0 6 1 * 5');
      r.cronUnion = !!c && c.domRestricted && c.dowRestricted;
      r.cronBad = _scalParseCron('@yearly');

      // Calendar is its own modal reached from the nav — NOT a mode of the
      // Scheduled Tasks modal, where it sat under that modal's own pause bar
      // (two identical pause messages) and the whole Stewards section.
      await openSchedulerCalendar();
      await settle(900);
      r.navEntries = Array.from(document.querySelectorAll('[data-nav="calendar"]')).length;
      r.ownModal = !!document.querySelector('[data-modal-id="__calendar"]');
      r.hasTimeGrid = !!document.querySelector('#schedule-calendar .scal-time-cols');
      r.hourLabels = Array.from(document.querySelectorAll('#schedule-calendar .scal-hour span'))
        .map((e) => e.textContent.trim());
      r.blockCount = document.querySelectorAll('#schedule-calendar .scal-block').length;
      // A run wears its PROJECT's accent — the same one the tile and the Floor
      // room draw. It used to be a hash of the project id, which made the
      // calendar the one surface whose colours nobody could set and nothing
      // else agreed with.
      r.blockColors = {};
      document.querySelectorAll('#schedule-calendar .scal-block').forEach((el) => {
        const t = el.getAttribute('title') || '';
        const c = (el.style.getPropertyValue('--scal-color') || '').trim();
        if (/standup/i.test(t)) r.blockColors.alpha = c;         // sch_daily
        if (/Every single day/i.test(t)) r.blockColors.beta = c;  // sch_everyday
        if (/Monday cron/i.test(t)) r.blockColors.delta = c;     // sch_cron
      });
      r.hueLeftovers = document.querySelectorAll('#schedule-calendar [style*="--scal-hue"]').length;
      r.deadCount = document.querySelectorAll('#schedule-calendar .scal-block.dead').length;
      // Always-running schedules belong in an all-day band INSIDE the frame
      // (Outlook/Google style), one cell per day column — not a separate strip
      // above the calendar framing them as an exception to the day.
      r.hasAlwaysStrip = !!document.querySelector('#schedule-calendar .scal-strip.always');
      r.allDayBand = !!document.querySelector('#schedule-calendar .scal-allday');
      r.allDayCells = document.querySelectorAll('#schedule-calendar .scal-allday-cell').length;
      r.allDayChips = document.querySelectorAll('#schedule-calendar .scal-allday-chip').length;
      // It must sit above the hour body, not float somewhere else.
      const band = document.querySelector('#schedule-calendar .scal-allday');
      const hourBody = document.querySelector('#schedule-calendar .scal-time-body');
      r.allDayAboveHours = !!(band && hourBody &&
        band.getBoundingClientRect().bottom <= hourBody.getBoundingClientRect().top + 2);
      r.hasUnparsedStrip = !!document.querySelector('#schedule-calendar .scal-strip.unparsed');
      // Exactly one pause notice on this surface, and no second banner.
      r.pausePills = document.querySelectorAll('#schedule-calendar .scal-paused-pill').length;

      // Blocks must be positioned by TIME, not stacked in a day bucket. The
      // 07:00 run has to sit above the 21:00 one in the same column.
      const posOf = (title) => {
        const el = Array.from(document.querySelectorAll('#schedule-calendar .scal-block'))
          .find((b) => (b.textContent || '').includes(title));
        return el ? Math.round(parseFloat(el.style.top)) : null;
      };
      r.topEarly = posOf('Every single day');
      r.topLate = posOf('Disabled nightly');

      // The block label is a TITLE. The full agent prompt must NOT be on the grid.
      const firstBlock = document.querySelector('#schedule-calendar .scal-block');
      r.blockText = firstBlock ? firstBlock.textContent.trim() : '';
      r.gridLeaksPrompt = /Generate 500 scenarios|LONG PROMPT BODY/.test(
        document.getElementById('schedule-calendar').textContent);

      // …and opening one reveals it.
      r.detailBeforeOpen = document.querySelectorAll('.scal-detail').length;
      scalOpenDetail('sch_everyday');
      await settle(400);
      const sheet = document.querySelector('.scal-detail');
      r.detailOpened = !!sheet;
      r.detailShowsPrompt = !!(sheet && sheet.textContent.includes('LONG PROMPT BODY'));
      scalCloseDetail();
      await settle(200);
      r.detailClosed = document.querySelectorAll('.scal-detail').length === 0;

      // Four ranges, like every phone calendar. Each must actually change the
      // number of day columns / cells — a switcher that renders the same grid
      // four times looks like it works.
      r.views = {};
      for (const v of ['day', '3day', 'week']) {
        scalSetView(v);
        await settle(300);
        r.views[v] = document.querySelectorAll('#schedule-calendar .scal-col').length;
      }
      scalSetView('month');
      await settle(400);
      r.monthCells = document.querySelectorAll('#schedule-calendar .scal-mcell').length;
      r.monthHasTimeGrid = !!document.querySelector('#schedule-calendar .scal-time-cols');
      // A daily job must appear ONCE per month cell, not once per occurrence.
      const firstCell = document.querySelector('#schedule-calendar .scal-mcell');
      r.monthChipsInCell = firstCell ? firstCell.querySelectorAll('.scal-mchip').length : -1;
      r.monthDupInCell = firstCell
        ? (() => {
            const t = Array.from(firstCell.querySelectorAll('.scal-mchip')).map(e => e.textContent);
            return t.length !== new Set(t).size;
          })() : false;
      // Drilling into a day from the month grid.
      document.querySelector('#schedule-calendar .scal-mcell').click();
      await settle(400);
      r.afterCellClick = document.querySelectorAll('#schedule-calendar .scal-col').length;

      scalSetView('week');
      await settle(400);
      // The hour band must SCROLL, and must not spill past the modal. The render
      // target sits between the flex container and the grid, so a missing flex
      // rule on it silently turns the scroller into a full-height block: the day
      // then just stops at whatever fit on screen with no way to reach the rest.
      const body = document.querySelector('#schedule-calendar .scal-time-body');
      const timeEl = document.querySelector('#schedule-calendar .scal-time');
      const surface = document.querySelector('.scal-surface');
      r.bodyScrolls = !!(body && body.scrollHeight > body.clientHeight);
      r.gridWithinSurface = !!(timeEl && surface &&
        Math.round(timeEl.getBoundingClientRect().bottom)
          <= Math.round(surface.getBoundingClientRect().bottom) + 2);
      if (body) { body.scrollTop = 99999; r.scrolledTo = body.scrollTop; }
      // The grid must cover the WHOLE day. Clamping to the used band meant a
      // week of morning jobs rendered a calendar with no evening at all, and no
      // amount of scrolling could reveal one.
      r.hours = Array.from(document.querySelectorAll('#schedule-calendar .scal-hour span'))
        .map((e) => e.textContent.trim());
      // …and it should still OPEN on the first run rather than at midnight.
      // Navigation must actually move, and must SAY so — a permanently-captioned
      // "Today" button read as a label for the range, so every day looked like
      // today. It now appears only when today is off-screen.
      scalSetView('day');
      // Earlier steps drilled into a month cell, which moves the anchor — reset
      // to today first or "on today" assertions are testing some other day.
      scalShift(0);
      await settle(350);
      const label = () => document.querySelector('#schedule-calendar .scal-range').textContent.trim();
      const todayBtn = () => document.querySelectorAll('#schedule-calendar .scal-today').length;
      r.labelOnToday = label();
      r.todayBtnOnToday = todayBtn();
      scalShift(1); await settle(350);
      r.labelNext = label();
      r.todayBtnAway = todayBtn();
      r.todayHighlightAway = document.querySelectorAll('#schedule-calendar .scal-head.today').length;

      // Swipe left = forward, exactly like the > button.
      const swipeSurface = document.querySelector('.scal-surface');
      const touchAt = (x, y) => new Touch({ identifier: 1, target: swipeSurface, clientX: x, clientY: y });
      const fire = (type, x, y) => swipeSurface.dispatchEvent(new TouchEvent(type, {
        bubbles: true, cancelable: true,
        touches: type === 'touchend' ? [] : [touchAt(x, y)],
        changedTouches: [touchAt(x, y)],
      }));
      const swipe = (dx, dy) => { fire('touchstart', 200, 300); fire('touchend', 200 + dx, 300 + (dy || 0)); };

      swipe(-150); await settle(350);
      r.labelAfterSwipeFwd = label();
      swipe(150); await settle(350);
      r.labelAfterSwipeBack = label();

      // A mostly-vertical drag is a scroll, not a page turn.
      r.labelBeforeVertical = label();
      swipe(20, 300); await settle(300);
      r.labelAfterVertical = label();

      scalShift(0); await settle(300);
      r.labelAfterJumpHome = label();

      // ── Long-press an empty hour cell → create a schedule at that time ─────
      // Tomorrow, so every cell is in the future and the Once branch is the one
      // under test (a past slot deliberately offers Daily instead).
      scalShift(1); await settle(400);
      const slots = document.querySelectorAll('#schedule-calendar .scal-slot');
      r.slotCount = slots.length;
      r.slotsCarryTime = slots.length > 0 && Array.from(slots).every((s) => !!s.dataset.at);
      const cell = slots[Math.min(9, slots.length - 1)];
      const press = async (el, holdMs, dy) => {
        const t = (y) => new Touch({ identifier: 2, target: el, clientX: 100, clientY: y });
        el.dispatchEvent(new TouchEvent('touchstart', {
          bubbles: true, touches: [t(200)], changedTouches: [t(200)] }));
        if (dy) el.dispatchEvent(new TouchEvent('touchmove', {
          bubbles: true, touches: [t(200 + dy)], changedTouches: [t(200 + dy)] }));
        await settle(holdMs);
        el.dispatchEvent(new TouchEvent('touchend', {
          bubbles: true, touches: [], changedTouches: [t(200 + (dy || 0))] }));
      };
      // A hold that travels is someone scrolling the grid — it must not create.
      await press(cell, 750, 120);
      await settle(350);
      r.formAfterDrag = !!document.querySelector('#schedule-form-area .schedule-form');

      await press(cell, 750, 0);
      await settle(800);
      r.schedulerOpened = !!document.querySelector('[data-modal-id="__scheduler"]');
      r.formOpened = !!document.querySelector('#schedule-form-area .schedule-form');
      // A draft has no id, so this must still be a CREATE — an "Update" here
      // would mean the draft was mistaken for an existing row and the save
      // would PUT to /api/schedules/undefined.
      r.formVerb = (document.querySelector('#schedule-form-area .btn-sched-save')?.textContent || '').trim();
      r.formHasRunNow = !!document.querySelector('#schedule-form-area .btn-sched-cancel[onclick^="runScheduleNow"]');
      // datetime-local carries LOCAL wall time; an ISO slice would put the UTC
      // reading in the box and silently move the run on save.
      const p2 = (n) => String(n).padStart(2, '0');
      const want = new Date(cell.dataset.at);
      r.wantRunAt = `${want.getFullYear()}-${p2(want.getMonth() + 1)}-${p2(want.getDate())}T${p2(want.getHours())}:${p2(want.getMinutes())}`;
      r.gotRunAt = document.getElementById('sched-runat')?.value || '';
      closeModalById('__scheduler');
      await settle(250);
      scalShift(0); await settle(300);

      scalSetView('week');
      await settle(500);
      const b2 = document.querySelector('#schedule-calendar .scal-time-body');
      r.openScrollTop = b2 ? Math.round(b2.scrollTop) : -1;

      r.liveBefore = document.querySelectorAll('#schedule-calendar .scal-block:not(.dead)').length;
      await scalToggle('sch_everyday', false);
      await settle(600);
      r.liveAfter = document.querySelectorAll('#schedule-calendar .scal-block:not(.dead)').length;
    } catch (e) {
      r.err = e.message;
    }
    return r;
  });

  await ctx.close();

  const fails = [];
  const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  if (out.err) fails.push('threw - ' + out.err);
  pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))
    .forEach((e) => fails.push('uncaught: ' + e));
  // Sunday: only the two every-day rows. days:[1,3,5] must NOT land here — that
  // is the 1=Mon vs 0=Sun conversion.
  if (!eq(out.sun, ['sch_everyday', 'sch_off']))
    fails.push('Sunday wrong: ' + JSON.stringify(out.sun));
  if (!eq(out.mon, ['sch_cron', 'sch_everyday', 'sch_daily', 'sch_off']))
    fails.push('Monday wrong: ' + JSON.stringify(out.mon));
  if (out.tue.includes('sch_daily'))
    fails.push('Mon/Wed/Fri schedule leaked onto Tuesday');
  if (!out.monSorted) fails.push('day not time-ordered: ' + JSON.stringify(out.monTimes));
  if (!eq(out.alwaysIds, ['sch_interval'])) fails.push('always-strip wrong: ' + JSON.stringify(out.alwaysIds));
  if (!eq(out.unparsedIds, ['sch_weird'])) fails.push('unparsed-strip wrong: ' + JSON.stringify(out.unparsedIds));
  if (!out.cronUnion) fails.push('cron dom+dow union flags not set');
  if (out.cronBad !== null) fails.push('unparseable cron was not rejected - it would be guessed at');
  if (!out.blockCount) fails.push('calendar rendered no blocks');
  if (!out.deadCount) fails.push('the disabled schedule did not render as dead');
  if (out.hasAlwaysStrip)
    fails.push('always-running still rendered as a separate strip above the grid');
  if (!out.allDayBand) fails.push('no all-day band — always-running schedules vanished');
  if (out.allDayCells !== 7)
    fails.push('all-day band has ' + out.allDayCells + ' cells, expected one per day column');
  if (out.allDayChips !== 7)
    fails.push('the always-running schedule is not on every day (' + out.allDayChips + ' chips)');
  if (!out.allDayAboveHours) fails.push('the all-day band is not above the hour body');
  if (!out.hasUnparsedStrip) fails.push('unparsed strip missing (silently dropping schedules)');
  if (out.navEntries < 2) fails.push('Calendar missing from sidebar and/or mobile drawer (found ' + out.navEntries + ')');
  if (!out.ownModal) fails.push('Calendar did not open as its own modal');
  if (!out.hasTimeGrid) fails.push('no time grid rendered - it is a day-bucket list again');
  if (!(out.hourLabels || []).length) fails.push('no hour gutter labels');
  else if (!/^\d\d:00$/.test(out.hourLabels[0])) fails.push('hour labels malformed: ' + out.hourLabels[0]);
  if ((out.hours || []).length !== 24)
    fails.push('grid does not cover the full day (' + (out.hours || []).length + ' hour rows)');
  else if (out.hours[0] !== '00:00' || out.hours[23] !== '23:00')
    fails.push('day does not run 00:00-23:00 (' + out.hours[0] + ' .. ' + out.hours[23] + ')');
  if (!(out.openScrollTop > 0))
    fails.push('calendar opened at midnight instead of scrolling to the first run');
  if (out.labelOnToday === out.labelNext)
    fails.push('navigating a day did not change the range label (' + out.labelOnToday + ')');
  if (out.todayBtnOnToday !== 0)
    fails.push('the Today button is shown while already on today - it reads as a label');
  if (out.todayBtnAway !== 1)
    fails.push('no way back to today once navigated away');
  if (out.todayHighlightAway !== 0)
    fails.push('a non-today day is highlighted as today');
  if (out.labelAfterSwipeFwd === out.labelNext)
    fails.push('swiping left did not advance the calendar');
  if (out.labelAfterSwipeBack !== out.labelNext)
    fails.push('swiping right did not go back (' + out.labelAfterSwipeBack + ')');
  if (out.labelAfterVertical !== out.labelBeforeVertical)
    fails.push('a vertical drag paged the calendar - it should scroll instead');
  if (out.labelAfterJumpHome !== out.labelOnToday)
    fails.push('Today did not return to today');
  // Scheduler is live in this fixture, so there must be NO pause pill at all —
  // and never more than one when paused (the duplicate-banner regression).
  if (out.pausePills !== 0) fails.push('pause notice shown while the scheduler is live (' + out.pausePills + ')');
  if (out.topEarly === null || out.topLate === null)
    fails.push('could not locate the timed blocks to compare');
  else if (!(out.topEarly < out.topLate))
    fails.push('blocks are not positioned by time (07:00 at ' + out.topEarly + 'px, 21:00 at ' + out.topLate + 'px)');
  if (out.gridLeaksPrompt) fails.push('the full agent prompt is rendered on the grid - labels must be titles');
  if (out.detailBeforeOpen !== 0) fails.push('detail sheet was open before it was asked for');
  if (!out.detailOpened) fails.push('clicking a block did not open the detail sheet');
  if (!out.detailShowsPrompt) fails.push('the detail sheet does not show the full prompt');
  if (!out.detailClosed) fails.push('the detail sheet did not close');
  if (out.views.day !== 1) fails.push('Day view rendered ' + out.views.day + ' columns');
  if (out.views['3day'] !== 3) fails.push('3-Day view rendered ' + out.views['3day'] + ' columns');
  if (out.views.week !== 7) fails.push('Week view rendered ' + out.views.week + ' columns');
  if (out.monthHasTimeGrid) fails.push('Month view drew the time grid instead of day cells');
  // Whole weeks: a month always spans a multiple of 7 cells, 28..42.
  if (!(out.monthCells >= 28 && out.monthCells <= 42 && out.monthCells % 7 === 0))
    fails.push('Month grid is not whole weeks (' + out.monthCells + ' cells)');
  if (out.monthDupInCell) fails.push('a schedule appears more than once in one month cell');
  if (out.afterCellClick !== 1) fails.push('clicking a month cell did not drill into that day');
  if (!out.bodyScrolls) fails.push('the hour band does not scroll - later hours are unreachable');
  if (!out.scrolledTo) fails.push('scrolling the hour band had no effect');
  if (!out.gridWithinSurface) fails.push('the grid overflows its surface (bottom is clipped by the modal)');
  if (!(out.liveAfter < out.liveBefore))
    fails.push('toggling off from the grid did not strike its chips (' + out.liveBefore + ' -> ' + out.liveAfter + ')');
  // Long-press to create.
  if (!out.slotsCarryTime)
    fails.push('hour cells carry no data-at, so there is nothing to create AT (' + out.slotCount + ' cells)');
  if (out.formAfterDrag)
    fails.push('a hold that travelled opened the form - scrolling the grid must not create a schedule');
  if (!out.schedulerOpened) fails.push('long-pressing an hour cell did not open the scheduler');
  if (!out.formOpened) fails.push('long-pressing an hour cell did not open the schedule form');
  if (out.formVerb !== 'Create')
    fails.push('the prefilled form says "' + out.formVerb + '" - a draft has no id and must CREATE, not PUT');
  if (out.formHasRunNow)
    fails.push('the prefilled form offers Run Now for a schedule that does not exist yet');
  if (out.gotRunAt !== out.wantRunAt)
    fails.push('prefilled run-at is ' + out.gotRunAt + ', want local ' + out.wantRunAt);
  // Per-project colour: the project's OWN accent, and two projects must differ.
  const _bc = out.blockColors || {};
  if (_bc.alpha !== 'var(--green-text)')
    fails.push("a run does not wear its project's accent: alpha=" + _bc.alpha + ' (want var(--green-text))');
  if (_bc.beta !== 'var(--purple-text)')
    fails.push("a run does not wear its project's accent: beta=" + _bc.beta + ' (want var(--purple-text))');
  if (_bc.delta !== 'var(--red-text)')
    fails.push("a run does not wear its project's accent: delta=" + _bc.delta + ' (want var(--red-text))');
  if (_bc.alpha && _bc.alpha === _bc.beta)
    fails.push('two projects render in the same colour - the calendar stops identifying anything');
  if (out.hueLeftovers)
    fails.push(out.hueLeftovers + ' block(s) still set the old hashed --scal-hue');

  if (fails.length) {
    console.error('CALFAIL calendar guard:');
    fails.forEach((f) => console.error('       - ' + f));
    return false;
  }
  console.log('OKAY calendar: time grid places runs by hour, titles on blocks + prompt in the sheet, one pause notice, toggle works, long-press creates at that slot.');
  return true;
}


// ── mc:question survives a repaint guard ─────────────────────────────────────
// _repaintAgentOutput is clear-and-rebuild: it wipes agent-output-<sid> and
// re-appends from agentOutputBuffers. A question card is a DOM element, not a
// buffered log line, so the rebuild could not bring it back — the agent sat
// parked with no form on screen until some later event forced another render.
// Ron hit it twice in one session by switching conversations, and the same five
// call sites had ALL remembered to re-derive the typing indicator afterwards,
// which is what makes this worth pinning: the omission is easy to repeat.
//
// Asserted at the seam rather than through a full tab-switch, because the seam
// is the invariant — a repaint must never destroy an unanswered question. Any
// caller, present or future, inherits it.
async function runQuestionRepaintGuard(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.route('**/*', (route) => fulfillStaticOrAbort(route));
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('❌ question-repaint guard: grid never rendered.');
    await ctx.close();
    return false;
  }

  const out = await page.evaluate(() => {
    const r = { err: null };
    const SID = 'sess_q_guard', PID = 'smoke_alpha', QID = 'qid_guard_1';
    try {
      // A live panel for a session parked on a question. agentOutputBuffers /
      // agentStatusCache / agentHistory are top-level `let`s in index.html —
      // global lexical bindings, reachable bare but NOT as window properties.
      const host = document.createElement('div');
      host.id = `agent-output-${SID}`;
      document.body.appendChild(host);
      agentOutputBuffers[SID] = ['> do the thing', 'working...'];
      agentStatusCache[SID] = {
        status: 'running', task: 'do the thing', projectId: PID,
        waitingForQuestion: true,
        pendingQuestions: [{ question_id: QID, questions: [
          { header: 'Topic', question: 'Which one?', multiSelect: false,
            options: [{ label: 'A', description: 'first' }, { label: 'B', description: 'second' }] },
        ] }],
      };
      agentHistory.unshift({ sessionId: SID, projectId: PID, projectName: 'Alpha',
        task: 'do the thing', status: 'running' });

      window.renderAgentQuestion(SID, PID, agentStatusCache[SID].pendingQuestions[0].questions, QID);
      const sel = `.agent-question[data-qid="${QID}"]`;
      r.cardBefore = !!host.querySelector(sel);

      window._repaintAgentOutput(SID);
      r.cardAfter = !!host.querySelector(sel);
      r.cardCount = host.querySelectorAll(sel).length;   // exactly one — not stacked
      r.linesAfter = host.innerText.includes('working...');

      // A session NOT waiting on a question must not gain a phantom card.
      agentStatusCache[SID].waitingForQuestion = false;
      window._repaintAgentOutput(SID);
      r.cardWhenNotWaiting = !!host.querySelector(sel);
    } catch (e) {
      r.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return r;
  });

  await ctx.close();

  const fails = [];
  if (out.err) fails.push(`threw — ${out.err}`);
  pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))
    .forEach((e) => fails.push(`uncaught: ${e}`));
  if (!out.cardBefore) fails.push('question card never rendered — guard tested nothing');
  if (!out.cardAfter)
    fails.push('the repaint DESTROYED the unanswered question card (the reported bug is back)');
  if (out.cardAfter && out.cardCount !== 1)
    fails.push(`repaint stacked ${out.cardCount} copies of the card instead of 1`);
  if (!out.linesAfter) fails.push('repaint lost the buffered log lines');
  if (out.cardWhenNotWaiting)
    fails.push('repaint resurrected a question for a session no longer waiting on one');

  if (fails.length) {
    console.error('❌ question-repaint guard:');
    fails.forEach((f) => console.error(`       • ${f}`));
    return false;
  }
  console.log('✅ mc:question: an unanswered question card survives a repaint, exactly once.');
  return true;
}


// ── The Floor (MC-897 phase 1) ───────────────────────────────────────────────
// A board nobody trusts is worse than no board: you keep opening the twenty
// modals anyway and now you maintain a view as well. So this checks the three
// things the board is FOR — two agents in one room render as two figures, the
// room that needs a human sorts first, and clicking a figure reaches that
// SESSION rather than merely that project.
async function runFloorGuard(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const FLOOR = {
    rooms: [
      { id: 'smoke_beta', name: 'Beta', emoji: '', color: '#c86', figures: [
        { session_id: 's-ask', claude_session_id: 'csid-ask', state: 'asking',
          reason: 'question', activity: '', task: 'needs an answer',
          name: 'Quill', name_from: 'character', avatar: '\u{1F50D}',
          character: { name: 'quill', display: 'Quill' }, provider: 'claude',
          model: 'claude-opus-5', started_at: '2026-08-24T10:00:00Z', age: '2h',
          trigger_type: 'manual', hivemind_id: '' } ] },
      { id: 'smoke_alpha', name: 'Alpha', emoji: '', color: '', figures: [
        { session_id: 's-fenn', claude_session_id: 'csid-fenn', state: 'working',
          reason: null, activity: 'tool', task: 'reviewing MC-142',
          name: 'Scout', name_from: 'self', avatar: 'fig:wizard',
          character: { name: 'fenn', display: 'Fenn' }, provider: 'claude',
          model: 'claude-sonnet-5', started_at: '2026-08-24T11:00:00Z', age: '12m',
          trigger_type: 'manual', hivemind_id: '' },
        { session_id: 's-anon', claude_session_id: 'csid-anon', state: 'idle',
          reason: null, activity: '', task: 'no persona was picked',
          name: 'Vector', name_from: 'default', avatar: '',
          character: null, provider: 'claude', model: '',
          started_at: '2026-08-23T11:00:00Z', age: '20h',
          trigger_type: 'manual', hivemind_id: '' } ] },
    ],
    quiet: [{ id: 'smoke_gamma', name: 'Gamma', emoji: '', color: '' }],
    // The bench is the whole roster: a free type AND one already working, which
    // is the case that used to disappear off the board entirely.
    bench: [{ name: 'marlow', scope: 'global', display: 'Marlow',
              description: 'writes specs', avatar: '\u{270D}', provider: 'claude',
              model: 'claude-fable-5', effort: 'high', rooms: [] },
            { name: 'fenn', scope: 'global', display: 'Fenn',
              description: 'reviews diffs', avatar: '\u{1F4D6}', provider: 'claude',
              model: 'claude-sonnet-5', effort: '', rooms: ['Alpha'] }],
    counts: { rooms: 2, figures: 3, quiet: 1, bench: 2 },
    activity_states: true, poll_seconds: 30,
  };
  let floorCalls = 0;
  const renames = [];
  await page.route('**/*', (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = (body) => route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify(body) });
    const rn = path.match(/^\/api\/floor\/figure\/([^/]+)\/name$/);
    if (rn) {
      renames.push([rn[1], JSON.parse(req.postData() || '{}').name]);
      return json({ ok: true });
    }
    if (path === '/api/floor') { floorCalls++; return json(FLOOR); }
    if (path === '/api/projects') return json(JSON.parse(PROJECTS_JSON));
    // The persona editor, opened for real at the end of this guard.
    if (path.startsWith('/api/characters/')) return json({
      name: 'marlow', scope: 'global', agent_name: 'Marlow', avatar: 'fig:wizard',
      description: 'writes specs', body: 'You write specs.', skills: [],
      engine: {}, });
    if (path === '/api/avatars') return json({
      figures: ['wizard', 'beekeeper', 'archivist', 'warden'], prefix: 'fig:' });
    // The persona editor's skill picker: 2 global + 1 archived (never offered).
    if (path === '/api/skills') return json([
      { name: 'dataviz', scope: 'global', description: 'charts' },
      { name: 'Apple-Design', scope: 'global', description: 'design review' },
      { name: 'old-thing', scope: 'archive', description: 'gone' }]);
    if (path.startsWith('/api/avatars/')) return route.fulfill({
      status: 200, contentType: 'image/png',
      body: Buffer.from(PNG.split(',')[1], 'base64') });
    return fulfillStaticOrAbort(route);
  });
  const pageErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message || String(err)));
  await page.goto(ORIGIN + '/', { waitUntil: 'domcontentloaded' });
  try {
    await page.waitForSelector('#projects-col .card', { timeout: BOOT_TIMEOUT_MS });
  } catch {
    console.error('FAIL floor guard: grid never rendered.');
    await ctx.close();
    return false;
  }

  const out1 = await page.evaluate(async () => {
    const r = { err: null };
    const settle = (ms) => new Promise((res) => setTimeout(res, ms || 400));
    try {
      // Through the real sidebar route, not by calling openFloor() directly —
      // an unrouted nav entry is exactly the kind of break this catches.
      sidebarNav('floor');
      await settle();
      const win = document.querySelector('[data-modal-id="__floor"]');
      if (!win) throw new Error('the floor modal never opened');
      r.rooms = win.querySelectorAll('.fl-room').length;
      r.roomOrder = Array.from(win.querySelectorAll('.fl-room-head'))
        .map((e) => e.textContent.trim().split('\n')[0].trim());
      r.figsPerRoom = Array.from(win.querySelectorAll('.fl-figs'))
        .map((e) => e.querySelectorAll('.fl-fig').length);
      r.untyped = win.querySelectorAll('.fl-type.fl-untyped').length;
      r.names = Array.from(win.querySelectorAll('.fl-who')).map((e) => e.textContent.trim());
      r.chosen = win.querySelectorAll('.fl-who.fl-named').length;
      // An avatar is one field with two shapes: an emoji, or fig:<name>
      // rendered as an image. Both live inside the same .fl-face slot.
      r.faces = Array.from(win.querySelectorAll('.fl-fig .av-emoji')).map((e) => e.textContent.trim());
      r.figs = Array.from(win.querySelectorAll('.fl-fig img.av-fig'))
        .map((e) => new URL(e.getAttribute('src'), location.href).pathname);
      r.nofaces = win.querySelectorAll('.fl-fig .av-none').length;
      // The slot is FIXED so every card's name starts at the same x.
      const _slot = win.querySelector('.fl-fig .fl-face');
      r.faceBox = _slot ? Math.round(_slot.getBoundingClientRect().width) : 0;
      // THE BOARD MUST OWN A SCROLL AREA. `.modal-content` is a flex column
      // with overflow:hidden by design, so a surface without its own scroller
      // silently truncates — which is exactly what happened on a phone: 728px
      // of window, 1,339px of board, 611px unreachable and nothing to swipe.
      // Desktop hid it because the board happened to fit.
      const _fb = document.getElementById('floor-body');
      r.bodyScrolls = !!_fb && getComputedStyle(_fb).overflowY === 'auto';
      const _mc = win.querySelector('.modal-content');
      r.contentClipsContent = !!_mc && _mc.scrollHeight > _mc.clientHeight + 2;
      r.asking = win.querySelectorAll('.fl-fig.fl-asking').length;
      r.text = (win.innerText || '').replace(/\s+/g, ' ');

      // Quiet projects stay collapsed until asked for.
      // Ask what RENDERED, not what attribute is set. The old check looked for
      // `:not([hidden])` and passed while the list was visible the whole time:
      // `hidden` works through a UA `display:none`, and the author's
      // `display:flex` beat it. A test that asserts the mechanism instead of
      // the outcome cannot see that.
      const _qVis = (w) => {
        const el = w.querySelector('.fl-quiet-list');
        return !!el && getComputedStyle(el).display !== 'none';
      };
      r.quietVisibleBefore = _qVis(win);
      // Quiet is the least important section and must sit LAST — it used to
      // land between the rooms and the bench, so the eye hit a grey count on
      // the way to the thing it wanted.
      const _sections = Array.from(win.querySelectorAll('.fl-bench, .fl-quiet'))
        .map((e) => (e.className.indexOf('fl-bench') === 0 ? 'bench' : 'quiet'));
      r.sectionOrder = _sections;
      r.roomTint = (win.querySelector('.fl-room') || {}).style
        ? win.querySelector('.fl-room').style.borderLeftColor : '';
      floorToggleQuiet();
      await settle();
      const win2 = document.querySelector('[data-modal-id="__floor"]');
      r.quietVisibleAfter = _qVis(win2);

      // Renaming must be reachable from the card AND must not open the chat
      // underneath it — the name sits inside the figure's own click target.
      const realPrompt = window.prompt;
      window.prompt = () => 'Scribe';
      const openedByRename = [];
      const realOpenProj0 = window.openProjectModal;
      window.openProjectModal = (id) => openedByRename.push(id);
      document.querySelector('[data-modal-id="__floor"] .fl-who').click();
      await settle(600);
      window.prompt = realPrompt;
      window.openProjectModal = realOpenProj0;
      r.renameOpenedChat = openedByRename.length;

      // A bench card must offer rooms, and picking one must SET the persona
      // without dispatching — a bench click knows who, never what.
      const placed = [];
      const newTabs = [];
      const realSetChar = window.setComposerCharacter;
      const realNewTab = window.newAgentTab;
      const dispatched = [];
      window.setComposerCharacter = (pid2, ch) => placed.push([pid2, ch]);
      window.newAgentTab = (pid2) => newTabs.push(pid2);
      const realOpenProj1 = window.openProjectModal;
      window.openProjectModal = () => {};
      document.querySelector('[data-modal-id="__floor"] .fl-bench-main').click();
      await settle();
      const w3 = document.querySelector('[data-modal-id="__floor"]');
      r.picks = Array.from(w3.querySelectorAll('.fl-pick')).map((e) => e.textContent.trim());
      const pick = w3.querySelector('.fl-pick');
      if (pick) pick.click();
      await settle(700);
      window.setComposerCharacter = realSetChar;
      window.newAgentTab = realNewTab;
      window.openProjectModal = realOpenProj1;
      r.placed = placed;
      r.newTabs = newTabs;
      r.dispatched = dispatched.length;

      // Every bench card must offer an edit route, and it must be the SHARED
      // persona editor rather than a Floor-flavoured second one.
      const edits = [];
      const realEditor = window.openPersonaEditor;
      window.openPersonaEditor = (pid3, sc, nm) => edits.push([sc, nm]);
      r.benchEdits = win.querySelectorAll('.fl-bench-card .fl-edit').length;
      // A WORKING agent must be editable too. This is the whole bug: the
      // pencil lived only on bench cards, and a busy type was filtered off the
      // bench — so starting an agent removed the only way to edit it.
      r.figEdits = win.querySelectorAll('.fl-fig .fl-edit').length;
      const fe = win.querySelector('.fl-fig .fl-edit');
      if (fe) fe.click();
      await settle(200);
      const be = win.querySelector('.fl-bench-card .fl-edit');
      if (be) be.click();
      await settle(200);
      window.openPersonaEditor = realEditor;
      r.edits = edits;
      // A busy type stays on the bench and says where it already is.
      r.busy = Array.from(win.querySelectorAll('.fl-busy')).map((e) => e.textContent.trim());
    } catch (e) {
      r.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return r;
  });

  // The checks above use the DOM's synthetic el.click() to prove the pencil is
  // WIRED to floorEditType/openPersonaEditor — but el.click() never goes through
  // the browser's own hit-test, so it cannot see a dead-click bug caused by the
  // hit-test itself being wrong. MC-871: drag-to-hire's floorFigDown grabbed
  // pointer capture on the whole card/figure on every pointerdown (so a real
  // drag could keep tracking the pointer past the card's edge). Chromium
  // retargets the `click` UI event to whichever element currently holds pointer
  // capture, so a REAL click on the nested `.fl-edit` button landed on the
  // outer card instead — the pencil's own onclick (and its stopPropagation)
  // never ran. Verified empirically: a scripted PointerEvent+.click() does NOT
  // reproduce this (Chromium only retargets clicks born from real input), only
  // actual mouse down/up does. Confirmed this reproduces on the pre-fix code
  // (capture taken in floorFigDown) and passes once capture is deferred to
  // _floorHireActivate (real drags only).
  const _clickOpensEditor = async (selector) => {
    const box = await page.locator(selector).first().boundingBox();
    if (!box) return { opened: false, reason: 'element not found: ' + selector };
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.waitForTimeout(30);   // a real user's down/up are never in the same tick
    await page.mouse.up();
    await page.waitForTimeout(300);
    const opened = await page.evaluate(() => !!document.querySelector('.persona-editor'));
    await page.evaluate(() => document.querySelector('.persona-editor')?.remove());
    return { opened };
  };
  const benchRealClick = await _clickOpensEditor('[data-modal-id="__floor"] .fl-bench-card .fl-edit');
  const figRealClick = await _clickOpensEditor('[data-modal-id="__floor"] .fl-fig .fl-edit');

  const out2 = await page.evaluate(async () => {
    const r = { err: null };
    const settle = (ms) => new Promise((res) => setTimeout(res, ms || 400));
    try {
      const win = document.querySelector('[data-modal-id="__floor"]');
      // The face picker: a 38px chip cannot show a beekeeper's smoker, so
      // hovering one must lift the full render OUT of `.pe-scroll` — which
      // clips its overflow, so anything that grows in place is cut off.
      await window.openPersonaEditor('smoke_alpha', 'global', 'marlow');
      await settle(400);
      const pe = document.querySelector('.persona-editor');
      const chip = pe && pe.querySelector('.pe-fig');
      r.pickerChips = pe ? pe.querySelectorAll('.pe-fig').length : 0;
      // Skill picker: chips toggle names in the comma-separated field, and the
      // field stays the source of truth (typing repaints the chips).
      const sInput = pe && pe.querySelector('#pe-skills');
      const sChips = pe ? Array.from(pe.querySelectorAll('.pe-skill')) : [];
      r.skillChips = sChips.map((b) => b.dataset.skill);
      if (sInput && sChips.length) {
        sChips[0].click();
        r.skillAfterPick = sInput.value;
        r.skillSel = sChips[0].classList.contains('sel');
        sInput.value = 'apple-design';
        sInput.dispatchEvent(new Event('input', { bubbles: true }));
        r.skillTyped = sChips.map((b) => b.classList.contains('sel'));
        sChips[1].click();
        r.skillAfterUnpick = sInput.value;
      }
      if (chip) {
        chip.dispatchEvent(new MouseEvent('mouseenter', { bubbles: false }));
        await settle(120);
        const pk = pe.querySelector('.pe-peek');
        const img = pk && pk.querySelector('.av');
        r.peekShown = !!(pk && getComputedStyle(pk).display !== 'none');
        r.peekSize = img ? Math.round(img.getBoundingClientRect().width) : 0;
        r.peekChipSize = Math.round(chip.getBoundingClientRect().width);
        // Inside .pe-scroll it would be clipped by the scroller, which is the
        // whole reason it is a floating node.
        r.peekInScroll = !!(pk && pk.closest('.pe-scroll'));
        const b = pk ? pk.getBoundingClientRect() : null;
        r.peekOnScreen = !!(b && b.top >= 0 && b.left >= 0
          && b.bottom <= window.innerHeight && b.right <= window.innerWidth);
        chip.dispatchEvent(new MouseEvent('mouseleave', { bubbles: false }));
        await settle(120);
        r.peekHidden = getComputedStyle(pe.querySelector('.pe-peek')).display === 'none';
      }
      pe && pe.remove();

      // Every state must be visible as a WORD, not only as a coloured dot.
      r.stateWords = Array.from(win.querySelectorAll('.fl-state'))
        .map((e) => e.textContent.trim());

      // + Hire must route to Claydo's character mode, not a second builder.
      const modes = [];
      const realSetMode = window.setClaydoMode;
      const realOpenClaydo = window.openClaydo;
      window.setClaydoMode = (m) => modes.push(m);
      window.openClaydo = () => Promise.resolve();
      document.querySelector('[data-modal-id="__floor"] .fl-hire').click();
      await settle(400);
      window.setClaydoMode = realSetMode;
      window.openClaydo = realOpenClaydo;
      r.hireModes = modes;

      // Clicking a figure must route to the SESSION.
      const calls = [];
      const realOpenConv = window.openConversation;
      const realOpenProj = window.openProjectModal;
      window.openConversation = (pid, csid, mcid) => calls.push([pid, csid, mcid]);
      window.openProjectModal = () => {};
      const fig = document.querySelector('[data-modal-id="__floor"] .fl-fig');
      fig.click();
      await settle(700);
      window.openConversation = realOpenConv;
      window.openProjectModal = realOpenProj;
      r.opened = calls;
    } catch (e) {
      r.err = e.message + ' | ' + ((e.stack || '').split('\n')[1] || '').trim();
    }
    return r;
  });

  await ctx.close();
  const out = { ...out1, ...out2, err: out1.err || out2.err, benchRealClick, figRealClick };

  const fails = [];
  if (out.err) fails.push('threw - ' + out.err);
  if (!benchRealClick.opened)
    fails.push('a REAL mouse click on the bench card edit pencil did not open the '
      + 'persona editor (pointer-capture dead-click regression): ' + JSON.stringify(benchRealClick));
  if (!figRealClick.opened)
    fails.push('a REAL mouse click on a working figure edit pencil did not open the '
      + 'persona editor (pointer-capture dead-click regression): ' + JSON.stringify(figRealClick));
  pageErrors.filter((e) => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))
    .forEach((e) => fails.push('uncaught: ' + e));
  if (!floorCalls) fails.push('the board never called /api/floor');
  if (out.rooms !== 2) fails.push('expected 2 rooms, got ' + out.rooms);
  if (!/^Beta/.test(out.roomOrder && out.roomOrder[0] || ''))
    fails.push('the room needing a human did not sort first: ' + JSON.stringify(out.roomOrder));
  if (JSON.stringify(out.figsPerRoom) !== JSON.stringify([1, 2]))
    fails.push('two agents in one project did not render as two figures: '
      + JSON.stringify(out.figsPerRoom));
  if (out.untyped !== 1) fails.push('the typeless figure lost its "no type" tag');
  if (!(out.names || []).includes('Vector'))
    fails.push('a figure with no persona showed no name at all: ' + JSON.stringify(out.names));
  if (out.chosen !== 1)
    fails.push('a self-chosen name was not distinguished from an inherited one');
  if (!renames.length) fails.push('renaming a figure never reached the server');
  else if (renames[0][1] !== 'Scribe')
    fails.push('the rename sent the wrong name: ' + JSON.stringify(renames[0]));
  if (out.renameOpenedChat) fails.push('renaming also opened the chat underneath');
  if (!(out.faces || []).includes('\u{1F50D}'))
    fails.push('an emoji face did not render: ' + JSON.stringify(out.faces));
  if (!(out.figs || []).includes('/api/avatars/wizard'))
    fails.push('a fig: avatar did not render as an image: ' + JSON.stringify(out.figs));
  if (out.nofaces !== 1)
    fails.push('a figure with no avatar did not get the neutral placeholder');
  if (!out.bodyScrolls)
    fails.push('the floor body is not a scroll area — long boards will be unreachable on a phone');
  if (out.contentClipsContent)
    fails.push('modal-content is overflowing: content below the fold with nothing to scroll');
  if (out.faceBox !== 72)
    fails.push('the face slot is not the fixed 72px the layout assumes: ' + out.faceBox);
  if (!(out.picks || []).length)
    fails.push('a bench card offered no rooms to place the type into');
  if (!(out.placed || []).length)
    fails.push('picking a room never set the persona');
  else if (out.placed[0][1] !== 'global:marlow')
    fails.push('the wrong persona reached the composer: ' + JSON.stringify(out.placed[0]));
  if (out.dispatched)
    fails.push('a bench click dispatched work nobody described');
  if (JSON.stringify(out.newTabs || []) !== JSON.stringify(['smoke_beta']))
    fails.push('placing a type did not open the NEW-chat screen, so the persona '
      + 'was set on a screen the user is not looking at: ' + JSON.stringify(out.newTabs));
  if (JSON.stringify(out.sectionOrder || []) !== JSON.stringify(['bench', 'quiet']))
    fails.push('quiet projects are not last: ' + JSON.stringify(out.sectionOrder));
  if (!out.roomTint)
    fails.push('a room did not wear its project colour');
  if (out.benchEdits !== 2)
    fails.push('a bench card had no edit affordance: ' + out.benchEdits);
  if (out.figEdits !== 2)
    fails.push('a working agent has no edit affordance — starting one must not '
      + 'take away the only way to edit its type: ' + out.figEdits);
  if (JSON.stringify(out.edits || []) !== JSON.stringify([['global', 'quill'], ['global', 'marlow']]))
    fails.push('the edit buttons did not reach the shared persona editor with the '
      + 'right persona: ' + JSON.stringify(out.edits));
  if (JSON.stringify(out.busy || []) !== JSON.stringify(['already in Alpha']))
    fails.push('a type already working did not say where: ' + JSON.stringify(out.busy));
  if (JSON.stringify(out.skillChips) !== '["dataviz","apple-design"]')
    fails.push('the persona editor skill picker listed ' + JSON.stringify(out.skillChips)
      + ' (want the 2 global skills, none archived)');
  if (out.skillAfterPick !== 'dataviz' || out.skillSel !== true)
    fails.push('clicking a skill chip did not add it to the Skills field: '
      + JSON.stringify([out.skillAfterPick, out.skillSel]));
  if (JSON.stringify(out.skillTyped) !== '[false,true]')
    fails.push('typing in the Skills field did not repaint the chips: ' + JSON.stringify(out.skillTyped));
  if (out.skillAfterUnpick !== '')
    fails.push('clicking a selected skill chip did not remove it: ' + JSON.stringify(out.skillAfterUnpick));
  if (out.pickerChips !== 4)
    fails.push('the persona editor listed the wrong number of faces: ' + out.pickerChips);
  if (!out.peekShown) fails.push('hovering a face showed no preview');
  if (!(out.peekSize >= 120))
    fails.push('the hover preview is not full size: ' + out.peekSize + 'px');
  if (!(out.peekSize > out.peekChipSize * 2))
    fails.push('the hover preview is barely bigger than the chip it previews: '
      + out.peekSize + ' vs ' + out.peekChipSize);
  if (out.peekInScroll)
    fails.push('the hover preview lives inside .pe-scroll, which clips it');
  if (!out.peekOnScreen)
    fails.push('the hover preview rendered partly off-screen');
  if (!out.peekHidden) fails.push('the hover preview never went away');
  if (JSON.stringify((out.stateWords || []).sort())
      !== JSON.stringify(['idle', 'needs you', 'working']))
    fails.push('a figure state is not readable as a word: ' + JSON.stringify(out.stateWords));
  if (JSON.stringify(out.hireModes || []) !== JSON.stringify(['character']))
    fails.push('+ Hire did not open Claydo in character mode: '
      + JSON.stringify(out.hireModes));
  if (out.asking !== 1) fails.push('the asking figure got no attention styling');
  if (!/Marlow/.test(out.text || '')) fails.push('the bench did not render');
  if (out.quietVisibleBefore) fails.push('quiet projects were expanded by default');
  if (!out.quietVisibleAfter) fails.push('the quiet section would not expand');
  if (!out.opened || out.opened.length !== 1)
    fails.push('clicking a figure opened no conversation');
  else if (out.opened[0][1] !== 'csid-ask' || out.opened[0][2] !== 's-ask')
    fails.push('a figure click did not carry its own session: '
      + JSON.stringify(out.opened[0]));

  if (fails.length) {
    console.error('FAIL floor guard:');
    fails.forEach((f) => console.error(`       * ${f}`));
    return false;
  }
  console.log('OKAY the floor: rooms sort by who needs you, two agents in one project render '
    + 'as two figures, faces and names are settable, a bench card places a type into a '
    + 'room without dispatching, and + Hire routes to Claydo.');
  return true;
}


// The durable default face is edited as a draft on the Floor.
async function runAgentFaceGuard(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const puts = [];
  let config = {agent_name: 'Vector', agent_avatar: 'fig:navigator', agent_max_turns: 0,
    agent_permission_mode: '', agent_emojis_enabled: false};
  await page.route('**/*', route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
    if (path === '/api/config') {
      if (req.method() === 'PUT') { const body = JSON.parse(req.postData() || '{}'); puts.push(body); Object.assign(config, body); return json({ok: true}); }
      return json(config);
    }
    if (path === '/api/avatars') return json({figures: ['navigator','wizard','warden']});
    if (path.startsWith('/api/avatars/')) return route.fulfill({status: 200, contentType: 'image/png', body: Buffer.from(PNG.split(',')[1], 'base64')});
    if (path === '/api/local-auth/status') return json({configured: true});
    return fulfillStaticOrAbort(route);
  });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  try {
    await page.goto(ORIGIN + '/', {waitUntil: 'domcontentloaded'});
    await page.waitForSelector('#projects-col .card', {timeout: BOOT_TIMEOUT_MS});
    await page.evaluate(() => window.openFloorPreferences());
    await page.waitForSelector('#agent-face-figs .settings-fig');
    const input = page.locator('#floor-pref-agent_avatar');
    if (await input.inputValue() !== 'fig:navigator') throw new Error('Saved face was not loaded');
    if (await page.locator('#agent-face-figs .settings-fig').count() !== 3) throw new Error('Avatar inventory was not used');
    if (await page.locator('.settings-fig.sel').getAttribute('data-face') !== 'fig:navigator') throw new Error('Saved chip is not selected');
    if (!/navigator$/.test(await page.locator('#agent-face-preview img').getAttribute('src'))) throw new Error('Preview has wrong face');
    await page.locator('[data-face="fig:wizard"]').click();
    if (await input.inputValue() !== 'fig:wizard') throw new Error('Picking a face did not change the draft');
    if (await page.locator('.settings-fig.sel').count() !== 1) throw new Error('Selection is not exclusive');
    if (puts.length) throw new Error('Picking a face saved before confirmation');
    const save = async () => {
      await page.locator('[data-modal-id="__floor_preferences"] button[type="submit"]').click();
      await page.waitForSelector('[data-modal-id^="__human-proof-"]');
      await page.evaluate(() => {
        const id = document.querySelector('[data-modal-id^="__human-proof-"]').dataset.modalId;
        document.getElementById('hp-passcode-' + id).value = 'smoke-dash-passcode'; window._hpSubmit(id);
      });
      await page.waitForSelector('[data-modal-id="__floor_preferences"]', {state: 'detached'});
    };
    await save();
    await page.evaluate(() => window.openFloorPreferences());
    await page.waitForSelector('#agent-face-figs .settings-fig');
    if (await input.inputValue() !== 'fig:wizard') throw new Error('Saved face did not survive reopen');
    await page.locator('[data-face="fig:wizard"]').click();
    if (await input.inputValue() !== '') throw new Error('Clicking selected face did not clear it');
    await save();
    if (JSON.stringify(puts.map(p => p.agent_avatar)) !== JSON.stringify(['fig:wizard',''])) throw new Error('Face writes did not preserve the exact selection');
    if (puts.some(p => Object.keys(p).some(k => !['agent_avatar','passcode'].includes(k)))) throw new Error('Face save changed unrelated preferences');
    await page.evaluate(() => window.openFloorPreferences());
    const operate = page.getByLabel('Unattended browser operate', {exact: true});
    await operate.waitFor();
    if (await operate.isChecked()) throw new Error('Unattended browser operate did not start off');
    await operate.check();
    if (puts.length !== 2) throw new Error('Unattended browser operate saved before confirmation');
    await save();
    if (puts.length !== 3 || puts[2].browser_unattended_operate_enabled !== true ||
        puts[2].passcode !== 'smoke-dash-passcode') throw new Error('Operate setting skipped the passcode write');
    await page.evaluate(() => window.openFloorPreferences());
    await operate.waitFor();
    if (!(await operate.isChecked())) throw new Error('Enabled Operate did not survive reopening preferences');
    await operate.uncheck();
    await page.locator('[data-modal-id="__floor_preferences"]').getByRole('button', {name: 'Save', exact: true}).click();
    await page.waitForSelector('[data-modal-id="__floor_preferences"]', {state: 'detached'});
    if (puts.length !== 4 || JSON.stringify(puts[3]) !== '{"browser_unattended_operate_enabled":false}')
      throw new Error('Turning off Operate did not submit a standalone passcode-free write');
    if (errors.some(e => !/aborted|net::ERR|Failed to fetch|EventSource/i.test(e))) throw new Error(errors.join('; '));
    console.log('✅ Floor face: inventory, saved selection, exclusive draft, confirmation, reopen and clear all work.');
    console.log('✅ Unattended browser operate starts off, requires a passcode to enable, and turns off without one.');
    return true;
  } catch (error) { console.error('❌ Floor face: ' + error.message); return false; }
  finally { await ctx.close(); }
}


let browser, allOk = false;
try {
  browser = await chromium.launch();
  const results = [];
  for (const sc of SCENARIOS) results.push(await runScenario(browser, sc));
  // Cross-module dispatch guard — runs after the boot scenarios so a boot
  // regression is reported on its own first.
  results.push(await runDispatchGuard(browser));
  results.push(await runDispatchGuard(browser, true));
  results.push(await runFirstRunMigrationNoWriteGuard(browser));
  results.push(await runModelPickerGuard(browser));
  results.push(await runClaydoRestoreGuard(browser));
  results.push(await runClaydoQuotaErrorGuard(browser));
  results.push(await runIdentityPrefillGuard(browser));
  results.push(await runBacklogRefreshGuard(browser));
  results.push(await runBacklogLinksGuard(browser));
  results.push(await runMemoryPanelGuard(browser));
  results.push(await runScheduleCalendarGuard(browser));
  results.push(await runSchedulerLayoutGuard(browser));
  results.push(await runQuestionRepaintGuard(browser));
  results.push(await runFloorGuard(browser));
  results.push(await runAgentFaceGuard(browser));
  allOk = results.every(Boolean);
  console.log(allOk
    ? `\n✅ PASS — ${SCENARIOS.length} boot scenarios + dispatch, first-run-migration, model-picker, identity-prefill, backlog, backlog-links, memory-panel, calendar, scheduler-layout, question-repaint, floor & agent-face guards all green.`
    : `\n❌ FAIL — ${results.filter((r) => !r).length}/${results.length} check(s) failed.`);
} catch (err) {
  console.error('❌ FAIL — smoke harness error:', err && err.stack ? err.stack : err);
} finally {
  if (browser) await browser.close().catch(() => {});
  process.exit(allOk ? 0 : 1);
}
