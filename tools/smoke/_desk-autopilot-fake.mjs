// A fake of the Desk server for the Autopilot smokes, written from the real code
// (mc/desk_autopilot.py, mc/desk_autopilot_preview.py, mc/desk.py update_campaign,
// mc/desk_campaign_budget.py). It sends only fields the real server sends.
// desk-v1-live-autopilot.mjs runs the block against the real routes.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { deskLoaded, loadStaticJsCss } from './_static.mjs';
import { workspaceFromFixtures } from './desk-v1-fixture-api.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const index = readFileSync(resolve(root, 'static/index.html'), 'utf8');
const files = loadStaticJsCss(root);

export const PASS = 'fixture-passcode';
export const NOW = '2026-12-07T09:00:00-08:00';
export const ACTIVATED = '2026-12-07T17:00:00+00:00';
export const LIMIT_RAISED = 'A campaign limit was raised. Activate Autopilot again to use the new limits.';
export const TURNED_OFF = 'Autopilot was turned off.';
export const BUDGET_403 = 'Only a person can remove or raise a campaign budget. '
  + 'If you are an agent editing other fields in How, send the existing budget back unchanged.';
const ALREADY_ON = 'Turn Autopilot off before activating it again.';
const STALE = 'The Autopilot preview changed. Preview the settings again before activating.';
const characters = [
  { ref: 'global:writer', scope: 'global', name: 'writer', agent_name: 'Posy', display_name: 'Posy' },
  { ref: 'global:dave', scope: 'global', name: 'dave', agent_name: 'Dave', display_name: 'Dave' },
];

const WAITING = ['drafting', 'needs_review', 'held', 'failed', 'blocked'];
const APPROVED = ['approved', 'scheduled'];
const APPROVABLE = ['needs_review', 'held', 'failed'];
const GRANT_STATES = ['drafting', 'needs_review'];
const DAY = 86400000;
// desk_engagement.X_READ_UNIT_COST
const READ_COST = 0.005;
const copy = (value) => JSON.parse(JSON.stringify(value));

export const version = (id, channelId, state, publishAt, extra = {}) => ({
  id, channelId, state, publishAt, body: '', approvalDigest: `d:${id}`, claims: [], claimsState: {},
  approved: APPROVED.includes(state) ? { by: 'human', at: '2026-12-06T10:00:00+00:00' } : null, ...extra,
});

export function fixture() {
  const workspace = workspaceFromFixtures();
  const camp = workspace.campaigns.find((c) => c.id === 'camp-1');
  const project = workspace.projects.find((p) => p.id === camp.projectId);
  project.presence = { ...project.presence, desk_agent: 'global:writer' };
  Object.assign(camp, { state: 'active', term: null, terms: [], startedAt: '2026-11-01T10:00:00+00:00' });
  camp.how = { ...camp.how, budget: { source: 'none', amount: 0 }, agent: null };
  camp.plan = { ...camp.plan, title: 'In their own words', how: copy(camp.how), accounts: ['ch-x-ron'],
    cadence: { per_week: 4 }, end: { date: '2027-01-31', post_cap: 10 } };
  // Approved under the old flow, never switched on: it must read Off.
  camp.approved = { by: 'human', at: '2026-11-01T10:00:00+00:00', bounds: boundsOf(camp) };
  camp.autopilot_off = null;
  workspace.campaigns = [camp];
  for (const account of workspace.accounts) {
    Object.assign(account, { capability: 'direct', identity: account.identity || account.id, connected: true,
      publish: { ready: true, reason: null, unattended_ok: true } });
    delete account.preview;
  }
  const piece = (id, state, day, body) => ({
    id, campaignId: camp.id, projectId: camp.projectId, kind: 'post', title: `Title ${id}`, body, assets: [],
    versions: [version(`${id}-v`, 'ch-x-ron', state, `2026-12-${day}T10:00:00-08:00`)],
  });
  workspace.pieces = [
    piece('covered', 'needs_review', '08', 'Autopilot covers this one.'),
    piece('draft', 'drafting', '09', 'A draft Autopilot covers.'),
    piece('over', 'needs_review', '10', 'Over the weekly limit.'),
    piece('stuck', 'scheduled', '11', 'Approved by hand earlier.'),
    piece('held', 'drafting', '12', 'A draft held for your approval.'),
  ];
  return workspace;
}

// mc/desk_autopilot_media.py describe / at_activation
const describe = (piece) => (piece.assets || []).map((a) => ({ name: a.title, kind: a.kind }));
const fileList = (piece) => (piece.assets || []).map((a) => [a.id, a.sha || `sha-${a.id}`]);
const agreedTo = (pieces, files) => Object.keys(files || {}).flatMap((id) => (pieces.find((p) => p.id === id)?.assets || [])
  .map((a) => ({ name: a.title, kind: a.kind, readable: true, src: a.src || null, play: a.play || null })));

// mc/desk_autopilot_media.py refusal, for the reasons a fixture can reach. An
// account with `mediaOff` stands for Pictures and video being unticked.
function mediaRefusal(piece, account, grant, no) {
  const recorded = grant.autopilot.files;
  const bound = recorded?.[piece.id];
  if (!(piece.assets || []).length && !bound) return;
  if (account?.capability !== 'direct' || !['x', 'linkedin'].includes(account.platform)) {
    no(`Autopilot cannot send pictures or video to ${account?.label}. Approve this post yourself.`, 'unsupported_media');
  } else if (!recorded) {
    no('Autopilot was switched on when it only sent text. Turn it off and on again to include pictures and video, or approve this post yourself.', 'activation_text_only');
  } else if (bound && JSON.stringify(bound) !== JSON.stringify(fileList(piece))) {
    no('The pictures or video on this post changed after Autopilot was switched on. Check the post and approve it yourself.', 'media_changed');
  } else if (account.mediaOff) {
    no(`Turn on Pictures and video in ${account.label}’s Permissions. Then approve this post.`, 'media_permission');
  }
}

// mc/desk.py _campaign_bounds
function boundsOf(camp) {
  return copy({ accounts: camp.plan.accounts || [], cadence: camp.plan.cadence || {}, end: camp.plan.end || {},
    term: camp.term || {}, budget: camp.how?.budget || {} });
}

// mc/desk.py bounds_widen
function widened(a, b) {
  const more = (p, n) => p != null && (n == null || n > p);
  const later = (p, n) => !!p && (!n || new Date(n) > new Date(p));
  const gap = a.cadence?.min_gap_h;
  return (b.accounts || []).some((id) => !(a.accounts || []).includes(id))
    || more(a.cadence?.per_week, b.cadence?.per_week)
    || (!!gap && (!b.cadence?.min_gap_h || b.cadence.min_gap_h < gap))
    || later(a.end?.date, b.end?.date) || more(a.end?.post_cap, b.end?.post_cap)
    || later(a.term?.ends, b.term?.ends) || more(a.term?.post_cap, b.term?.post_cap)
    || Number(b.budget?.amount || 0) > Number(a.budget?.amount || 0)
    || (a.budget?.source === 'own' && b.budget?.source === 'project');
}

const grantOf = (camp) => (camp.approved?.by === 'human' && camp.approved.autopilot?.enabled ? camp.approved : null);

// mc/desk_sign_in.py where
function where(account) {
  const out = { platform: account.platform, identity: account.identity || account.id };
  if (account.capability === 'assisted') out.browser_profile = account.browser_profile || 'main';
  if (account.capability === 'direct') {
    out.credential = account.credential || `${account.platform}.oauth.${account.id}`;
    if (account.platform === 'linkedin') out.organization = account.organization_id || null;
  }
  return out;
}

// What GET /workspace and every campaign write answer with (desk.v1_campaign).
function v1(camp) {
  const out = copy(camp);
  const grant = grantOf(camp);
  delete out.approved;
  delete out.autopilot_off;
  out.approval = camp.approved ? copy(camp.approved) : camp.approved;
  out.autopilot = grant
    ? { enabled: true, by: grant.by, at: grant.at, agent: grant.autopilot.agent, media: !!grant.autopilot.files }
    : { enabled: false, off: camp.autopilot_off || null };
  return out;
}

export function server(mutate) {
  const workspace = fixture();
  const camp = workspace.campaigns[0];
  mutate?.(workspace, camp);
  const log = [];
  // fault: name -> 'lose' (commit, then drop the reply) | 'down' (never commits).
  // hold: name -> a promise the reply waits for.
  // drift: seconds the server's clock moves on each review read.
  // prior: what each campaign already spent before this run (desk_spend_guard budget `spent` + `reads`).
  const srv = { workspace, camp, log, ledger: [], prior: {}, fault: {}, hold: {}, agentCaller: false, drift: 0, reads: 0 };
  const clock = () => new Date(NOW).getTime() + srv.reads * srv.drift * 1000;
  const accounts = () => Object.fromEntries(workspace.accounts.map((a) => [a.id, a]));
  const campaignOf = (id) => workspace.campaigns.find((c) => c.id === id);

  function stop(target, reason, code) {
    const grant = grantOf(target);
    if (!grant) return;
    const { autopilot, ...rest } = grant;
    target.approved = rest;
    target.autopilot_off = { reason, code, at: ACTIVATED };
  }

  // mc/desk_autopilot_preview.py _rows: the parts the screens read.
  function rows(trial, { horizon } = {}) {
    const now = clock();
    const sent = srv.ledger.map((r) => ({ campaign: r.campaign_id, at: new Date(r.published_at).getTime() }));
    const spent = {};
    const list = [];
    for (const piece of workspace.pieces) {
      // mc/desk_autopilot_preview.py _rows: an archived piece is not read.
      if (piece.archivedAt) continue;
      for (const v of piece.versions) {
        if (![...WAITING, ...APPROVED, 'unknown_outcome'].includes(v.state)) continue;
        if (trial && piece.campaignId !== trial.id) continue;
        list.push({ piece, v, at: v.publishAt ? new Date(v.publishAt).getTime() : null });
      }
    }
    list.sort((a, b) => (a.at ?? now) - (b.at ?? now));
    const out = [];
    for (const { piece, v, at } of list) {
      if (horizon && at && at >= horizon) continue;
      const target = trial || campaignOf(piece.campaignId);
      const account = accounts()[v.channelId];
      const grant = target && grantOf(target);
      const send = Math.max(at ?? now, now);
      const text = v.body || piece.body;
      const byHand = APPROVED.includes(v.state) && !!v.approved;
      let reason = null;
      const no = (message, code) => { reason = reason || { message, code }; };
      if (v.state === 'unknown_outcome') no('Check whether this post already went out.', 'unknown_outcome');
      else {
        if (target && !['active', 'proposed', 'draft'].includes(target.state)) {
          no(`the campaign is not active (it is ${target.state})`, 'campaign_held');
        }
        const end = target?.plan?.end?.date;
        if (end && send >= new Date(`${end}T00:00:00Z`).getTime() + DAY) {
          no(`This campaign ended on ${end}. Extend its end date, then approve to keep posting.`, 'campaign_ended');
        }
        if (!byHand) {
          if (!grant) no('This version needs your approval.', 'waiting_for_approval');
          else if (v.autopilotReview) no('This version was sent back or flagged for review.', 'review_required');
          else if (!GRANT_STATES.includes(v.state)) no('This version was sent back or flagged for review.', 'review_required');
          else if (grant.autopilot.excluded_versions.includes(v.id)) no('This version was already waiting and was left out at activation.', 'excluded_at_activation');
          else if (at == null) no('Choose a date and time for this version.', 'missing_time');
          else if (!target.plan.accounts.includes(v.channelId)) no('This account is outside the Autopilot limits.', 'account_outside_grant');
          else if (['manual', 'assisted'].includes(account?.capability)) no('This account requires a person to post it.', 'manual_account');
          else mediaRefusal(piece, account, grant, no);
        }
        if (grant) {
          const week = sent.filter((s) => s.campaign === target.id && s.at > send - 7 * DAY).length;
          const per = target.plan.cadence?.per_week;
          if (per != null && week >= per) no(`the weekly ceiling is reached (${week} of ${per} in the last 7 days)`, 'weekly_ceiling');
        }
        if (account && account.publish?.ready === false) no(`${account.label} cannot publish: ${account.publish.reason}`, 'account_not_ready');
      }
      let status = 'waiting_for_you';
      if (!reason && account) status = ['manual', 'assisted'].includes(account.capability) ? 'manual' : 'will_send';
      if (status === 'will_send' && account.platform === 'x') {
        const cost = /https?:\/\//i.test(text) ? 0.2 : 0.015;
        const budget = target?.how?.budget || {};
        const unset = (budget.source || 'none') === 'none';
        if (target && !(byHand && unset)) {
          // desk_spend_guard.campaign_budget: what the campaign already spent comes off first.
          const left = Number(budget.amount || 0) - (srv.prior[target.id] || 0) - (spent[target.id] || 0);
          if (unset) no(`the campaign "${target.plan.title}" has no budget, so it cannot make paid calls (posting to x costs $${cost.toFixed(3)}): set a budget in its brief`, 'campaign_budget');
          else if (cost > left + 1e-9) no(`posting to x costs $${cost.toFixed(3)} but the campaign "${target.plan.title}" has $${left.toFixed(3)} left of its $${Number(budget.amount || 0).toFixed(2)} budget: raise it in the campaign's brief`, 'campaign_budget');
          else {
            spent[target.id] = (spent[target.id] || 0) + cost;
            // _account_send: the tick verifies a sent X post with a paid read when the budget has room for it.
            if (READ_COST <= left - cost + 1e-9) spent[target.id] += READ_COST;
          }
        }
        if (reason) status = 'waiting_for_you';
      }
      if (status === 'will_send') sent.push({ campaign: piece.campaignId, at: send });
      if (status === 'waiting_for_you' && !grant && target?.autopilot_off && reason?.code === 'waiting_for_approval') {
        reason = { message: target.autopilot_off.reason, code: target.autopilot_off.code };
      }
      out.push({
        piece_id: piece.id, version_id: v.id, campaign_id: piece.campaignId, account_id: v.channelId, text,
        state: v.state, scheduled_at: v.publishAt, status, media: describe(piece),
        via: status === 'waiting_for_you' ? null : byHand ? 'per_post' : 'autopilot',
        send_at: status === 'will_send' ? (srv.sendAtOf ? srv.sendAtOf(piece.id, send) : new Date(send).toISOString()) : null,
        reason: reason?.message ?? null, code: reason?.code ?? null,
        in_queue: status === 'waiting_for_you' && (APPROVABLE.includes(v.state)
          || ['blocked', 'unknown_outcome'].includes(v.state)
          || (['campaign_budget', 'campaign_ended', 'term_ended'].includes(reason?.code) && APPROVED.includes(v.state))
          || (!!(grant || target?.autopilot_off) && at != null)),
      });
    }
    return out;
  }
  srv.rows = rows;

  function review() {
    const campaigns = {};
    for (const target of workspace.campaigns) {
      const view = v1(target).autopilot;
      if (view.enabled) {
        // desk_autopilot.weekly_count: sends in the last seven days only.
        view.weekly_count = srv.ledger.filter((r) => r.campaign_id === target.id
          && new Date(r.published_at).getTime() > clock() - 7 * DAY).length;
        view.per_week = target.plan.cadence?.per_week ?? null;
      }
      campaigns[target.id] = view;
    }
    return { as_of: new Date(NOW).toISOString(), campaigns, versions: rows() };
  }

  // mc/desk_autopilot.py proposed + confirmation
  function propose(target, body) {
    const known = accounts();
    const problem = (!Array.isArray(body.accounts) || !body.accounts.length || body.accounts.some((a) => !known[a])) ? 'accounts must list distinct workspace account ids'
      : !(Number.isInteger(body.per_week) && body.per_week >= 1) ? 'per_week must be a positive whole number'
        : !(body.post_cap === null || (Number.isInteger(body.post_cap) && body.post_cap >= 1)) ? 'post_cap must be null or a positive whole number'
          : !(/^\d{4}-\d{2}-\d{2}$/.test(body.end_date || '') && body.end_date >= NOW.slice(0, 10)) ? 'end_date must be today or later in YYYY-MM-DD format (UTC)'
            : typeof body.include_waiting !== 'boolean' ? 'include_waiting must be true or false' : '';
    if (problem) return { status: 400, error: problem };
    const agent = workspace.projects.find((p) => p.id === target.projectId)?.presence?.desk_agent;
    if (!agent || body.agent !== agent) return { status: 409, error: 'The Desk agent changed or is missing. Pick it again before activating.' };
    const trial = copy(target);
    trial.plan = { ...trial.plan, accounts: body.accounts, cadence: { ...trial.plan.cadence, per_week: body.per_week },
      end: { date: body.end_date, post_cap: body.post_cap } };
    const waiting = workspace.pieces.filter((p) => p.campaignId === target.id && !p.archivedAt)
      .flatMap((p) => p.versions.filter((v) => WAITING.includes(v.state)).map((v) => v.id));
    const destinations = Object.fromEntries(body.accounts.map((id) => [id, where(known[id])]));
    trial.approved = { by: 'human', at: ACTIVATED, bounds: boundsOf(trial),
      autopilot: { enabled: true, agent, destinations, excluded_versions: body.include_waiting ? [] : waiting,
        files: Object.fromEntries(workspace.pieces.filter((p) => p.campaignId === target.id && !p.archivedAt
          && body.include_waiting && p.versions.some((v) => WAITING.includes(v.state))).map((p) => [p.id, fileList(p)])) } };
    trial.autopilot_off = null;
    const confirmation = JSON.stringify([trial.approved.bounds, agent, destinations, body.include_waiting,
      body.include_waiting ? [...waiting].sort() : [], trial.approved.autopilot.files]);
    return { trial, waiting, destinations, confirmation };
  }

  function patch(target, body) {
    const budget = target.how?.budget || {};
    if (srv.agentCaller && body.how && (budget.source || 'none') !== 'none') {
      const next = body.how.budget || {};
      if ((next.source || 'none') === 'none' || Number(next.amount || 0) > Number(budget.amount || 0)) {
        return { status: 403, error: BUDGET_403 };
      }
    }
    const before = boundsOf(target);
    const keys = { ...body };
    delete keys.term;                                  // mc/desk_campaign_term.py
    if (keys.plan && target.term?.starts && keys.plan.end?.date && keys.plan.end.date !== target.plan.end?.date) {
      target.term = { ...target.term, ends: keys.plan.end.date };
    }
    Object.assign(target, keys);
    if (grantOf(target) && widened(before, boundsOf(target))) stop(target, LIMIT_RAISED, 'limits_changed');
    return {};
  }

  srv.stop = () => stop(camp, TURNED_OFF, 'turned_off');
  srv.turnOn = (overrides = {}) => {
    const body = { accounts: [...camp.plan.accounts], per_week: camp.plan.cadence.per_week,
      end_date: camp.plan.end.date, post_cap: camp.plan.end.post_cap, agent: 'global:writer',
      include_waiting: true, ...overrides };
    const made = propose(camp, body);
    if (made.error) throw new Error(made.error);
    Object.assign(camp, made.trial);
  };
  srv.v1 = () => v1(camp);

  srv.handle = async (route) => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname, method = req.method();
    const json = (body, status = 200) => route.fulfill({ status, json: body });
    if (path === '/') return route.fulfill({ contentType: 'text/html', body: index });
    if (files[path]) return route.fulfill({ contentType: files[path][0], body: files[path][1] });
    if (path === '/api/config') return json({ desk_v1_live: true, user_timezone: 'America/Los_Angeles' });
    if (path === '/api/projects') return json(workspace.projects.map((p) => ({ ...p, status: 'active', activity_log: [], backlog: [] })));
    if (path === '/api/characters') return json(characters);
    if (path === '/api/local-auth/status') return json({ configured: true });
    if (!path.startsWith('/api/desk/')) return route.abort();
    let body = null;
    try { body = req.postDataJSON(); } catch { /* none */ }
    const name = path === '/api/desk/workspace' ? 'workspace' : path === '/api/desk/review' ? 'review'
      : /\/autopilot\/(\w+)$/.exec(path)?.[1] || (/\/campaigns\/[^/]+$/.test(path) && method === 'PATCH' ? 'patch' : 'other');
    log.push({ method, path, name, body });
    if (srv.fault[name] === 'down') return route.abort('connectionreset');
    const reply = async (value, status = 200) => {
      if (srv.hold[name]) await srv.hold[name];
      if (srv.fault[name] === 'lose') return route.abort('connectionreset');
      if (srv.fault[name] === 'error') return json({ error: 'the server could not do that' }, 500);
      return json(value, status);
    };
    if (name === 'workspace' && method === 'GET') {
      return reply({ ...workspace, campaigns: workspace.campaigns.map(v1) });
    }
    if (path === '/api/desk/pieces' && method === 'GET') return json(workspace.pieces);
    if (name === 'review' && method === 'GET') { srv.reads += 1; return reply(copy(review())); }
    const base = `/api/desk/campaigns/${camp.id}`;
    if (path === `${base}/autopilot/preview` && method === 'POST') {
      const made = propose(camp, body);
      if (made.error) return reply({ error: made.error }, made.status);
      const horizon = new Date(NOW).getTime() + 14 * DAY;
      return reply({ as_of: new Date(NOW).toISOString(), through: new Date(horizon).toISOString(),
        waiting: made.waiting, destinations: made.destinations, confirmation: made.confirmation,
        files: agreedTo(workspace.pieces, made.trial.approved.autopilot.files),
        waiting_media: Object.fromEntries(workspace.pieces.filter((p) => (p.assets || []).length)
          .flatMap((p) => p.versions.filter((v) => made.waiting.includes(v.id)).map((v) => [v.id, describe(p)]))),
        versions: rows(made.trial, { horizon }) });
    }
    if (path === `${base}/autopilot/activate` && method === 'POST') {
      if (body.passcode !== PASS) return json({ error: 'bad_passcode' }, 403);
      if (grantOf(camp)) return reply({ error: ALREADY_ON, problems: [] }, 409);
      const made = propose(camp, body);
      if (made.error) return reply({ error: made.error }, made.status);
      if (body.confirmation !== made.confirmation) return reply({ error: STALE, problems: [] }, 409);
      Object.assign(camp, made.trial);
      return reply(v1(camp));
    }
    if (path === `${base}/autopilot/off` && method === 'POST') {
      stop(camp, TURNED_OFF, 'turned_off');
      return reply(v1(camp));
    }
    if (path === base && method === 'PATCH' && url.searchParams.get('shape') === 'v1') {
      if (srv.fault.patch === 'error') return reply({}, 500);   // refused: nothing committed
      const out = patch(camp, copy(body));
      return out.error ? reply({ error: out.error }, out.status) : reply(v1(camp));
    }
    if (/\/chat(\/read)?$/.test(path)) return json({ agent: null, thread: [] });
    if (method === 'GET' && /\/(thread|library|presence)/.test(path)) return json({ thread: [], library: [] });
    return route.abort();
  };
  return srv;
}

// A browser on the Desk, and the handful of things every scenario does there.
export async function boot({ width = 1440, height = 900, theme = 'warm', mutate } = {}) {
  const phone = width < 700;
  const context = await chromium.launchPersistentContext('', {
    viewport: { width, height }, timezoneId: 'America/Los_Angeles', isMobile: phone, hasTouch: phone,
  });
  const page = context.pages()[0];
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.clock.setFixedTime(new Date(NOW));
  await page.addInitScript((tone) => localStorage.setItem('mc_tone', tone), theme);
  const srv = server(mutate);
  await page.route('**/*', (route) => srv.handle(route).catch(() => {}));
  await page.goto('http://mc.smoke.test/', { waitUntil: 'domcontentloaded' });
  await deskLoaded(page);
  await page.waitForSelector('#projects-col .card, #projects-col .mc-chat-row');
  await page.evaluate(() => window.sidebarNav('social'));
  const calendar = page.locator('.desk-v1-calendar-home');
  await calendar.waitFor();

  const { camp, log } = srv;
  const block = page.locator('[data-campaign-editor="launch"] [data-ap]');
  const sheet = page.locator('.desk-v1-rules-confirm-overlay');
  const passInput = page.locator('[id^="hp-passcode-"]');
  const $ = (selector) => block.locator(selector);
  const sent = (name) => log.filter((r) => r.name === name && (name === 'workspace' || name === 'review' || r.method !== 'GET'));
  const openPanel = (panel) => page.evaluate(([id, to]) => window.deskV1Nav('campaign', { campaignId: id, panel: to }), [camp.id, panel]);
  return {
    context, page, srv, camp, log, errors, calendar, block, sheet, passInput, $, sent, openPanel,
    openBlock: async () => { await openPanel('launch'); await block.waitFor(); },
    home: async () => { await page.evaluate(() => window.deskV1JumpTo('home', {})); await calendar.waitFor(); },
    // A typed value counts once it is committed, by leaving the field.
    field: async (name, value) => {
      const input = $(`[data-ap-field="${name}"]`);
      await input.fill(value);
      await input.blur();
    },
    passcode: async () => { await passInput.waitFor(); await passInput.fill(PASS); await passInput.press('Enter'); },
    cancelPasscode: async () => {
      await page.locator('.modal-window[data-modal-id^="__human-proof-"] .btn-secondary').click();
      await passInput.waitFor({ state: 'detached' });
    },
  };
}
