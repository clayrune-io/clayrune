// The campaign drawer's Autopilot block: settings, preview, Activate, Confirm and
// the on-state readout (docs/DESK_AUTOPILOT_CONTRACT.md). Turning it on takes a
// click or tap on Activate, then on Confirm, then the dashboard passcode. Nothing
// here is offered to the agent: no Ask button, and no keyboard activation.
//
// The block believes the server. A write whose reply is lost, or cancelled, is
// settled by reading the campaign again (desk-v1-limit-save.js); a failed read
// is drawn as a failure, never as "nothing scheduled".
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store;
  const kit = () => window.DeskV1Kit;
  const marks = () => window.DeskV1AutopilotMarks;
  const saves = () => window.DeskV1LimitSave;
  const edits = () => window.DeskV1LimitEdits;
  const files = () => window.DeskV1AutopilotFiles;
  const OFF_LINE = 'Off: every post waits for your approval.';
  const ON_LINE = 'On: posts inside these limits go out at their time without asking.';
  const UNKNOWN = 'Could not confirm whether Autopilot is on. Reload.';
  // The agent bar's line on this block: where the switch is, nothing it can do.
  const BAR_LINE = 'Autopilot is switched on and off by you, in this campaign’s Autopilot block.';
  const forms = new Map();
  // The editor each campaign is drawn into, so a late answer finds its place.
  const hosts = new Map();

  const campaignOf = (id) => marks().find(id);
  const projectOf = (camp) => store().state().projects.find((p) => p.id === camp.projectId) || null;
  const channels = () => store().state().channels || [];
  const accountName = (id) => {
    const channel = channels().find((c) => c.id === id);
    return channel ? channel.label || channel.identity || channel.platform : id;
  };
  const byHand = (id) => ['manual', 'assisted'].includes(channels().find((c) => c.id === id)?.capability);
  const url = (camp, action) => `/api/desk/campaigns/${encodeURIComponent(camp.id)}/autopilot/${action}`;
  const todayUtc = () => new Date().toISOString().slice(0, 10);
  const longDay = (day) => new Intl.DateTimeFormat(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
    .format(new Date(`${day}T12:00:00`));
  const posts = (n) => `${n} ${n === 1 ? 'post' : 'posts'}`;
  const firstLine = (text) => String(text || '').split('\n').map((line) => line.trim()).find(Boolean) || 'No text yet';
  const ENDED = ['completed', 'archived'];

  // What the block is showing. A campaign that has ended sends nothing, so it wins
  // over On, as paused does in the wording; not knowing wins over everything.
  function modeOf(camp) {
    if (marks().unconfirmed(camp.id)) return 'unknown';
    if (ENDED.includes(camp.state)) return 'ended';
    return camp.autopilot?.enabled ? 'on' : 'off';
  }

  function summary(camp) {
    const mode = modeOf(camp);
    if (mode === 'unknown') return UNKNOWN;
    if (mode === 'ended') return `This campaign has ended (${camp.state}). Autopilot sends nothing.`;
    if (mode === 'on') {
      return camp.state === 'paused' ? 'On, but the campaign is paused: nothing is sent until you resume.' : ON_LINE;
    }
    return `${OFF_LINE}${camp.autopilot?.off?.reason ? ` ${camp.autopilot.off.reason}` : ''}`;
  }

  const fieldsFrom = (camp) => {
    const plan = camp.plan || {};
    return {
      accounts: (plan.accounts || []).filter((id) => channels().some((c) => c.id === id)),
      per_week: plan.cadence?.per_week ?? '',
      end_date: String(plan.end?.date || camp.term?.ends || '').slice(0, 10),
      post_cap: plan.end?.post_cap ?? '',
    };
  };

  function formFor(camp) {
    if (!forms.has(camp.id)) {
      forms.set(camp.id, {
        ...fieldsFrom(camp), include: false, preview: null, error: '', busy: false,
        raise: null, sentBack: null, saved: false, notice: '', jobs: 0, seq: 0, unsaved: new Set(),
      });
    }
    return forms.get(camp.id);
  }

  const whole = (value) => /^\d+$/.test(String(value).trim()) && Number(value) >= 1;
  function problems(form) {
    const out = [];
    if (!form.accounts.length) out.push('Tick at least one account.');
    if (!whole(form.per_week)) out.push('Posts a week must be a whole number, 1 or more.');
    if (!form.end_date) out.push('Pick an end date.');
    else if (form.end_date < todayUtc()) out.push('The end date has passed. Pick today or later.');
    if (String(form.post_cap).trim() && !whole(form.post_cap)) out.push('The total cap is a whole number, or left empty.');
    return out;
  }

  const settings = (camp, form) => ({
    accounts: [...form.accounts], per_week: Number(form.per_week), end_date: form.end_date,
    post_cap: String(form.post_cap).trim() ? Number(form.post_cap) : null,
    agent: projectOf(camp)?.presence?.desk_agent || '', include_waiting: form.include,
  });

  function fieldsHTML(form, locked) {
    const off = locked ? 'disabled' : '';
    return `<fieldset class="dc-ap-accounts" ${off}><legend>Accounts</legend>
        ${channels().map((c) => `<label><input type="checkbox" data-ap-account="${esc(c.id)}" ${form.accounts.includes(c.id) ? 'checked' : ''} ${off}>
          <span>${esc(accountName(c.id))}${c.connected === false ? ' <small>not connected</small>' : byHand(c.id) ? ' <small>you post it by hand</small>' : ''}</span></label>`).join('') || '<p>No accounts connected yet.</p>'}
      </fieldset>
      <label class="dc-ap-field"><span>Posts a week</span><input type="number" min="1" step="1" inputmode="numeric" data-ap-field="per_week" value="${esc(form.per_week)}" ${off}></label>
      <label class="dc-ap-field"><span>End date</span><input type="date" required data-ap-field="end_date" value="${esc(form.end_date)}" ${off}></label>
      <label class="dc-ap-field"><span>Total posts (optional)</span><input type="number" min="1" step="1" inputmode="numeric" placeholder="no cap" data-ap-field="post_cap" value="${esc(form.post_cap)}" ${off}></label>`;
  }

  function budgetLine(camp) {
    const budget = camp.how?.budget;
    return budget && budget.source !== 'none'
      ? `Spending up to $${budget.amount || 0} (set under Limits).`
      : 'No campaign budget is set, so Autopilot posts that cost money wait for you. Posts you approve yourself still go out. Set a budget under Limits.';
  }

  // A started campaign keeps its project; one without can still be given one.
  const pickable = (camp) => ['draft', 'proposed'].includes(camp.state) || !camp.projectId;

  const errorHTML = (form) => (form.error ? `<p class="dc-ap-error" data-ap-error role="alert">${esc(form.error)}</p>` : '');

  // ── not known ──
  function unknownHTML() {
    return `<p class="dc-ap-lead" data-ap-state="unknown" data-ap-unknown role="alert"><strong>${esc(UNKNOWN)}</strong>
      <button type="button" class="btn-secondary" data-ap-reload>Reload</button></p>`;
  }

  // ── ended ──
  function endedHTML(camp) {
    return `<p class="dc-ap-lead" data-ap-state="ended"><strong>This campaign has ended.</strong> It is ${esc(camp.state)}, so Autopilot sends nothing.</p>
      ${camp.autopilot?.enabled ? `<p class="dc-ap-note">Autopilot was left switched on. <button type="button" class="btn-secondary" data-ap-turn-off>Turn off</button></p>` : ''}`;
  }

  // ── off: settings ──
  function settingsHTML(camp, form) {
    const project = projectOf(camp);
    const question = ['draft', 'proposed'].includes(camp.state) ? window.deskV1CampaignPendingQuestion(camp) : null;
    const need = !project ? 'Pick a project before turning Autopilot on.'
      : !project.presence?.desk_agent ? `Choose a Desk agent for ${project.name} in Brief before turning Autopilot on.` : '';
    const demo = !store().live();
    // While the first preview is being read the settings it is reading hold still.
    const locked = form.busy;
    return `<p class="dc-ap-lead" data-ap-state="off"><strong>Not switched on.</strong> Once switched on, posts inside these limits go out at their time without asking.</p>
      ${demo ? '<p class="dc-ap-note" data-ap-demo>Demo data: Autopilot cannot be previewed or switched on here.</p>' : ''}
      ${camp.autopilot?.off?.reason ? `<p class="dc-ap-note" data-ap-off-reason>${esc(camp.autopilot.off.reason)}</p>` : ''}
      ${question ? `<div class="dc-ap-question" data-needs-answer data-blocker-id="${esc(question.id)}"><strong>Needs your answer</strong>
        <p>${esc(question.question)}</p>
        ${question.answers.map((a) => `<button type="button" class="btn-secondary" data-answer-id="${esc(a.id)}">${esc(a.label)}</button>`).join('')}</div>` : ''}
      ${pickable(camp) ? '<div data-ap-project></div>' : `<p class="dc-ap-note" data-launch-project-ro>Project: ${esc(project ? project.name : 'none')}</p>`}
      ${fieldsHTML(form, locked)}
      <p class="dc-ap-note" data-ap-budget>${esc(budgetLine(camp))}</p>
      ${need ? `<p class="dc-ap-note" data-ap-need>${esc(need)} ${project ? '<button type="button" class="btn-secondary" data-ap-brief>Open Brief</button>' : ''}</p>` : ''}
      ${errorHTML(form)}
      <div class="dc-ap-actions"><button type="button" class="btn-add" data-ap-preview ${demo || need || form.busy ? 'disabled' : ''}>Preview</button></div>`;
  }

  // A listed waiting post may be past the preview's 14 days, so read it from the store.
  function versionInfo(form, versionId) {
    const row = form.preview.versions.find((r) => r.version_id === versionId);
    const media = form.preview.waiting_media?.[versionId];
    if (row) return { account: row.account_id, text: row.text, when: row.scheduled_at, media };
    for (const family of store().state().families) {
      const version = (family.versions || []).find((v) => v.id === versionId);
      if (version) return { account: version.channelId, text: version.body || family.body || family.title, when: version.publishAt, media };
    }
    return { account: '', text: versionId, when: null, media };
  }

  function rowHTML(account, when, text, note, media) {
    return `<li><span class="dc-ap-row-head"><strong>${esc(accountName(account))}</strong>
        <span>${esc(when ? marks().whenText(when) : 'No time set')}</span></span>
      <span class="dc-ap-row-text">${esc(text || 'No text yet')}</span>
      ${files().rowHTML(media)}
      ${note ? `<span class="dc-ap-row-note">${esc(note)}</span>` : ''}</li>`;
  }

  // ── off: preview ──
  function previewHTML(camp, form) {
    const { versions, waiting, through } = form.preview;
    const goes = versions.filter((r) => r.status === 'will_send');
    const waits = versions.filter((r) => r.status !== 'will_send');
    return `<p class="dc-ap-lead" data-ap-state="preview"><strong>Not switched on yet.</strong> Up to ${esc(longDay(new Date(through).toLocaleDateString('en-CA')))}:</p>
      <section data-ap-goes><h4>Would go out (${goes.length})</h4>
        <ul class="dc-ap-list">${goes.map((r) => rowHTML(r.account_id, r.send_at, r.text,
    r.via === 'per_post' ? 'You already approved this one.' : '', r.media)).join('') || '<li>No posts.</li>'}</ul></section>
      <section data-ap-waits><h4>Would wait for you (${waits.length})</h4>
        <ul class="dc-ap-list">${waits.map((r) => rowHTML(r.account_id, r.scheduled_at, r.text,
    r.status === 'manual' ? 'You post this one by hand.' : r.reason, r.media)).join('') || '<li>No posts.</li>'}</ul></section>
      ${waiting.length ? `<section class="dc-ap-include" data-ap-waiting>
        <label><input type="checkbox" data-ap-include ${form.include ? 'checked' : ''} ${form.busy ? 'disabled' : ''}>
          <span>Also send the ${posts(waiting.length)} already waiting</span></label>
        ${Object.keys(form.preview.waiting_media || {}).length
    ? '<p class="dc-ap-note" data-ap-include-files>Including them approves their pictures and video. You see each file before you confirm.</p>' : ''}
        <ul class="dc-ap-list">${waiting.map((id) => {
    const info = versionInfo(form, id);
    return rowHTML(info.account, info.when, info.text, '', info.media);
  }).join('')}</ul></section>` : ''}
      <p class="dc-ap-note" data-ap-budget>${esc(budgetLine(camp))}</p>
      ${errorHTML(form)}
      <p class="dc-ap-note">Nothing is granted yet. Activate answers to a click or tap only.</p>
      <div class="dc-ap-actions">
        <button type="button" class="btn-secondary" data-ap-back>Back</button>
        <button type="button" class="btn-add" data-ap-activate ${form.busy ? 'disabled' : ''}>Activate</button>
      </div>`;
  }

  // ── on ──
  // What the server last said about this campaign's sends. It is the only part a
  // read repaints: the limits below it may have the person's cursor in them.
  function readoutHTML(camp, form) {
    const parts = [];
    if (marks().failed()) {
      parts.push(`<p class="dc-ap-note" data-ap-read-failed role="alert">Could not load what Autopilot will send.
        <button type="button" class="btn-secondary" data-ap-retry>Retry</button></p>`);
    } else if (!marks().loaded()) {
      parts.push('<p data-ap-week>This week: reading.</p>');
    } else {
      const view = marks().view(camp.id);
      const rows = marks().forCampaign(camp.id);
      const next = rows.filter((r) => r.status === 'will_send')
        .sort((a, b) => new Date(a.send_at).getTime() - new Date(b.send_at).getTime()).slice(0, 3);
      const waits = rows.filter((r) => r.in_queue).length;
      parts.push(`<p data-ap-week>${view?.per_week != null ? `This week: ${view.weekly_count} of ${posts(view.per_week)}.` : 'This week: reading.'}</p>
        <section data-ap-next><h4>Next sends</h4><ul class="dc-ap-list">${next.map((r) =>
    rowHTML(r.account_id, r.send_at, firstLine(r.text), '', r.media)).join('') || '<li>Nothing is scheduled to go out.</li>'}</ul></section>
        ${waits ? `<p data-ap-waits-count>${posts(waits)} ${waits === 1 ? 'waits' : 'wait'} for you. <button type="button" class="btn-secondary" data-ap-review>Open To review</button></p>` : ''}`);
    }
    if (form.saved) {
      const back = form.sentBack;
      parts.push(`<section class="dc-ap-note" data-ap-sent-back role="status">${back && back.length
        ? `Saved. ${posts(back.length)} now ${back.length === 1 ? 'waits' : 'wait'} for you:<ul class="dc-ap-list">${back.map((r) =>
          rowHTML(r.account_id, r.scheduled_at, firstLine(r.text), r.reason, r.media)).join('')}</ul>`
        : back ? 'Saved. No post was sent back.' : 'Saved.'}</section>`);
    }
    return parts.join('');
  }

  // What the person has to decide or has been told, under the limits.
  function footHTML(form) {
    return `${form.raise ? `<div class="dc-ap-raise" data-ap-raise role="alert">
        <p>This raises a limit (${esc(window.DeskV1LimitsDiff.text(form.raise.rows))}). Saving turns Autopilot off until you activate it again.</p>
        <button type="button" class="btn-secondary" data-ap-raise-keep>Keep the old limit</button>
        <button type="button" class="btn-add" data-ap-raise-save>Save and turn Autopilot off</button></div>` : ''}
      ${form.jobs && !form.raise ? '<p class="dc-ap-note" data-ap-saving role="status">Saving…</p>' : ''}
      ${form.notice ? `<p class="dc-ap-note" data-ap-notice role="status">${esc(form.notice)}</p>` : ''}
      ${errorHTML(form)}`;
  }

  function onHTML(camp, form) {
    const state = camp.autopilot;
    const agent = kit().resolveDeskAgent(state.agent).name || 'Your Desk agent';
    const lead = camp.state === 'paused' ? 'The campaign is paused: nothing is sent until you resume.'
      : 'Posts inside these limits go out at their time without asking.';
    return `<p class="dc-ap-lead" data-ap-state="on"><strong>On.</strong> ${lead}</p>
      <p class="dc-ap-note" data-ap-by>Turned on by ${state.by === 'human' ? 'you' : esc(state.by)}, ${esc(marks().whenText(state.at))}. ${esc(agent)} drafts.</p>
      ${files().textOnlyHTML(state)}
      <div data-ap-readout>${readoutHTML(camp, form)}</div>
      <h4>Limits it runs inside</h4>
      ${fieldsHTML(form, false)}
      <p class="dc-ap-note" data-ap-budget>${esc(budgetLine(camp))}</p>
      <div data-ap-foot>${footHTML(form)}</div>
      <div class="dc-ap-actions"><button type="button" class="btn-secondary" data-ap-turn-off>Turn off</button></div>`;
  }

  // Activate, Confirm, the waiting box and the raise confirmation take a person's
  // click or tap and nothing else (desk-v1-pointer-only.js).
  const pointerOnly = (control, act) => window.DeskV1PointerOnly.bind(control, act);

  // A destination as the grant will bind it: what the person calls it, and which
  // handle or organization and which sign-in the server will use.
  function destinationText(preview, id) {
    const where = preview.destinations?.[id] || {};
    const name = accountName(id);
    const identity = where.identity && !name.includes(where.identity) ? where.identity : '';
    const signIn = where.credential ? `signed in with ${where.credential}`
      : where.browser_profile ? `through browser profile ${where.browser_profile}` : '';
    return [name, identity, where.organization ? `organization ${where.organization}` : '', signIn].filter(Boolean).join(' · ');
  }

  function confirmHTML(camp, form) {
    const body = settings(camp, form);
    const hand = body.accounts.filter(byHand);
    const waiting = form.preview.waiting.length;
    const drafts = kit().deskAgentName({ project: projectOf(camp) });
    const talking = window.DeskV1AgentBar?.agentName();
    return `<div data-ap-confirm><p>Without asking you, “${esc(camp.plan.title || 'this campaign')}” may post:</p>
      <ul>
        ${body.accounts.map((id) => `<li data-ap-destination>on ${esc(destinationText(form.preview, id))}</li>`).join('')}
        <li>at most ${posts(body.per_week)} a week</li>
        <li>until ${esc(longDay(body.end_date))}</li>
        <li>${body.post_cap ? `at most ${posts(body.post_cap)} in total` : 'with no cap on the total'}</li>
      </ul>
      <p>${esc(budgetLine(camp))}</p>
      ${hand.length ? `<p>${esc(hand.map(accountName).join(', '))}: you post these by hand.</p>` : ''}
      ${waiting ? `<p data-ap-confirm-waiting>${form.include
    ? `The ${posts(waiting)} already waiting ${waiting === 1 ? 'is' : 'are'} included.`
    : `The ${posts(waiting)} already waiting ${waiting === 1 ? 'stays' : 'stay'} waiting.`}</p>` : ''}
      ${files().confirmHTML(form.preview, form.include)}
      <p data-ap-drafts>${esc(talking && talking !== drafts ? `${drafts} drafts; you are talking to ${talking}.` : `${drafts} drafts.`)}</p></div>`;
  }

  // Said once, for the sheets this block opens: the Desk agent has no Ask button
  // on them (desk-v1-agent-button.js reads the marker).
  function noAsk(sheet) {
    if (sheet) sheet.dataset.noAsk = '';
  }

  function confirmActivate(camp, form, paint) {
    const body = { ...settings(camp, form), confirmation: form.preview.confirmation };
    kit().openConfirmSheet({
      title: 'Turn on Autopilot',
      bodyHTML: confirmHTML(camp, form),
      confirmLabel: 'Confirm',
      onConfirm: () => activate(camp, form, body, paint),
    });
    const accept = [...document.querySelectorAll('[data-confirm-accept]')].pop();
    noAsk(accept.closest('.desk-v1-rules-sheet'));
    pointerOnly(accept, accept.onclick);
  }

  // The server's campaign, read again. Adopts it, and says whether it is on.
  async function settleOn(camp) {
    if (!(await saves().reread(camp))) return null;
    return !!camp.autopilot?.enabled;
  }

  async function activate(camp, form, body, paint) {
    form.error = '';
    let res;
    try {
      res = await window.humanProofFetch(url(camp, 'activate'), { method: 'POST', body: JSON.stringify(body) },
        { title: 'Turn on Autopilot', description: 'Re-enter your dashboard passcode to turn on Autopilot for this campaign.' });
    } catch (e) {
      res = null;
    }
    // Only a 4xx says no: the server looked and nothing was switched on. A 5xx or a
    // gateway error may sit on top of a committed grant, and a 200 whose body cannot
    // be read has not said what it granted: those are read back, never believed.
    const refused = res && !res.ok && res.status >= 400 && res.status < 500 && res.status !== 409 && res.status !== 408;
    if (refused) {
      form.error = res.body?.error || res.body?.message || `HTTP ${res.status}`;
      paint();
      return;
    }
    if (res?.ok && res.body && typeof res.body === 'object' && res.body.autopilot !== undefined) {
      saves().adopt(camp, res.body);
    } else {
      // Cancelled after a reply that never came, already enabled, the preview moved,
      // an error that may or may not have committed, or a reply nobody could read:
      // the campaign says which. Never a new proposed preview over a grant.
      const now = await settleOn(camp);
      if (now === null) { paint(); return; }
      if (!now) {
        if (res?.status === 409) {
          form.error = res.body?.error || res.body?.message || 'The preview changed. Look it over again.';
          await readPreview(camp, form, form.error);
        } else if (res) {
          form.error = res.ok ? 'Autopilot did not switch on.'
            : `Autopilot did not switch on: ${res.body?.error || res.body?.message || `HTTP ${res.status}`}`;
        }
        paint();
        return;
      }
    }
    forms.delete(camp.id);
    await marks().refresh();
    paint();
  }

  async function readPreview(camp, form, keepError = '') {
    const mine = ++form.seq;
    form.busy = true;
    try {
      const preview = await store().api('POST', url(camp, 'preview'), settings(camp, form));
      if (form.seq !== mine) return;
      form.preview = preview;
      form.error = keepError;
    } catch (e) {
      if (form.seq !== mine) return;
      form.preview = null;
      form.error = e.message || String(e);
    } finally {
      if (form.seq === mine) form.busy = false;
    }
  }

  // ── on: saving a limit ──
  // An edit says what it changes; the plan it changes is whatever is saved when its
  // turn comes, after every earlier save has settled.
  const planWith = (key, form) => {
    const body = settings({}, form);
    if (key === 'accounts') return (plan) => ({ ...plan, accounts: body.accounts });
    if (key === 'per_week') return (plan) => ({ ...plan, cadence: { ...plan.cadence, per_week: body.per_week } });
    if (key === 'end_date') return (plan) => ({ ...plan, end: { ...plan.end, date: body.end_date } });
    return (plan) => ({ ...plan, end: { ...plan.end, post_cap: body.post_cap } });
  };

  // The block is showing this campaign now, and the person can see it.
  const live = (host, id) => !!host && host.isConnected && !host.hidden && host.dataset.panel === 'launch'
    && host.dataset.apCampaign === id && hosts.get(id) === host;

  function syncFields(host, form) {
    host.querySelectorAll('[data-ap-field]').forEach((input) => {
      if (input !== document.activeElement) input.value = form[input.dataset.apField] ?? '';
    });
    host.querySelectorAll('[data-ap-account]').forEach((box) => {
      if (box !== document.activeElement) box.checked = form.accounts.includes(box.dataset.apAccount);
    });
  }

  function summaryChanged(host) {
    const params = host.apParams;
    const summaryEl = document.getElementById('desk-v1-camp-summary');
    if (summaryEl && params) window.deskV1FillCampaignSummary(summaryEl, params);
    params?.onChange?.();
  }

  // The on-state's moving parts, drawn again in place. The limit fields are only
  // touched when asked, and never the one the person is in.
  function soften(host, camp, { fields = false } = {}) {
    const form = formFor(camp);
    const readout = host.querySelector('[data-ap-readout]');
    if (readout) { readout.innerHTML = readoutHTML(camp, form); bindReadout(host, camp); }
    const foot = host.querySelector('[data-ap-foot]');
    if (foot) { foot.innerHTML = footHTML(form); bindFoot(host, camp); }
    if (fields) syncFields(host, form);
    summaryChanged(host);
  }

  // Draw again once the person is out of the field they were typing in.
  function whenIdle(host, go) {
    const active = document.activeElement;
    const typing = active && host.contains(active) && active.matches('input:not([type="checkbox"]), textarea, select');
    if (!typing) { go(); return; }
    const leave = (event) => {
      if (host.contains(event.relatedTarget)) return;
      host.removeEventListener('focusout', leave);
      setTimeout(go, 0);
    };
    host.addEventListener('focusout', leave);
  }

  // Something about this campaign changed: draw whatever it now needs.
  function update(camp, opts) {
    const host = hosts.get(camp.id);
    if (!live(host, camp.id)) return;
    if (modeOf(camp) !== host.dataset.apMode) whenIdle(host, () => { if (live(host, camp.id)) render(host, host.apParams); });
    else if (host.dataset.apMode === 'on') soften(host, camp, opts);
    else summaryChanged(host);
  }

  // A read came back. The block shows it and nothing else about the page moves.
  function onRead(host) {
    const id = host.dataset.apCampaign;
    if (!live(host, id)) { host.apStop?.(); host.apStop = null; return; }
    const camp = campaignOf(id);
    if (camp) update(camp);
  }

  async function persist(camp, plan, confirmed, turn) {
    const form = formFor(camp);
    const snap = saves().snapshot(camp);
    // What was covered before this save, read now: the drawer may have just opened.
    await marks().refresh();
    if (turn.expired) return false;
    const before = marks().failed() ? null : marks().coveredIds(camp.id);
    camp.plan = plan;
    let outcome = 'saved';
    try {
      await window.deskV1PatchCampaign(camp, ['plan']);
      // Past its deadline this write belongs to the re-read that followed it.
      if (turn.expired) return false;
      marks().wrote(camp.id);
    } catch (e) {
      if (turn.expired) return false;
      outcome = await saves().settle(camp, snap, e);
      if (turn.expired) return false;
      if (outcome === 'refused') formFor(camp).error = `Not saved. ${e.message || e}`;
    }
    if (outcome === 'unknown') return;
    await marks().refresh();
    if (turn.expired) return false;
    const now = formFor(camp);
    now.saved = outcome === 'saved' && !!camp.autopilot?.enabled;
    const known = before && !marks().failed();
    now.sentBack = now.saved && known
      ? (() => {
        const still = new Set(marks().coveredIds(camp.id));
        return before.filter((id) => !still.has(id)).map((id) => marks().row(id)).filter(Boolean);
      })()
      : null;
    if (outcome === 'read') now.notice = 'The reply was lost. This is what the server has saved.';
    return form && confirmed;
  }

  // One edit of the limits, run when every earlier one has settled.
  async function runEdit(camp, change, keys, turn) {
    const form = formFor(camp);
    const saved = window.deskV1CampaignBounds(camp);
    const plan = change(camp.plan || {});
    const rows = window.DeskV1LimitsDiff.diff(saved, window.deskV1CampaignBounds({ ...camp, plan }), accountName);
    if (rows.length) { form.raise = { change, rows, keys }; return; }
    await persist(camp, plan, false, turn);
  }

  // Runs one edit in the campaign's ordered line, the one the Limits editor also
  // writes through (desk-v1-limit-edits.js), and draws the block again when it ends.
  // `keys` are the form fields the edit carries. One that was not sent stays in the
  // form as typed, marked unsaved; one that ran out its time shows what the server holds.
  function ordered(camp, work, keys = []) {
    formFor(camp).jobs += 1;
    update(camp);
    // The fields show what is saved, except what was never sent.
    const showSaved = () => {
      const now = formFor(camp);
      const typed = {};
      now.unsaved.forEach((key) => { typed[key] = now[key]; });
      Object.assign(now, fieldsFrom(campaignOf(camp.id) || camp), typed);
    };
    const repaint = () => { showSaved(); update(campaignOf(camp.id) || camp, { fields: true }); };
    return edits().edit(camp, work, { repaint }).then((result) => {
      const now = formFor(camp);
      now.jobs = Math.max(0, now.jobs - 1);
      // The held edit and those dropped behind it settle in either order: both are told.
      const tell = (line) => { if (!now.error.includes(line)) now.error = `${now.error} ${line}`.trim(); };
      if (result === edits().SKIPPED) tell(edits().NOT_READ);
      if (result === saves().UNCERTAIN) tell(edits().TOOK_TOO_LONG);
      if (result === saves().UNSENT) {
        keys.forEach((key) => now.unsaved.add(key));
        tell(edits().NOT_SENT);
      }
      if (result === saves().HELD) {
        keys.forEach((key) => now.unsaved.add(key));
        tell(edits().STILL_OUT);
      }
      // Nothing else waits and no raise is pending.
      if (!now.jobs && !now.raise) showSaved();
      update(campaignOf(camp.id) || camp, { fields: !now.jobs });
    });
  }

  const enqueue = (camp, change, keys) => ordered(camp, (now, turn) => runEdit(now, change, keys, turn), keys);

  function editedOn(camp, form, key) {
    form.sentBack = null;
    form.saved = false;
    form.notice = '';
    form.unsaved.delete(key);
    const wrong = problems(form);
    if (wrong.length) { form.error = wrong.join(' '); update(camp); return; }
    form.error = '';
    const next = planWith(key, form);
    // A raise waiting for its answer carries on with this edit added to it.
    const earlier = form.raise?.change;
    const keys = [...(form.raise?.keys || []), key];
    form.raise = null;
    enqueue(camp, earlier ? (plan) => next(earlier(plan)) : next, keys);
  }

  function saveRaise(camp) {
    const form = formFor(camp);
    if (!form.raise) return;
    const { change, keys } = form.raise;
    form.raise = null;
    ordered(camp, (now, turn) => persist(now, change(now.plan || {}), true, turn), keys);
  }

  function turnOff(camp, paint) {
    kit().openConfirmSheet({
      title: 'Turn off Autopilot?',
      body: `“${camp.plan.title || 'This campaign'}”: every post waits for your approval again. Posts you approved yourself still go out.`,
      confirmLabel: 'Turn off',
      onConfirm: async () => {
        let note = '';
        try {
          const body = await store().api('POST', url(camp, 'off'), {});
          // A success nobody could read has not said what it did: the campaign does.
          if (body && typeof body === 'object' && body.autopilot !== undefined) saves().adopt(camp, body);
          else await settleOn(camp);
        } catch (e) {
          // A refusal changed nothing. Anything else may have: the campaign says.
          const on = saves().refused(e) ? true : await settleOn(camp);
          if (on) note = `Autopilot is still on: ${e.message || e}`;
        }
        if (note) kit().toast(note);
        forms.delete(camp.id);
        await marks().refresh();
        paint();
      },
    });
    noAsk([...document.querySelectorAll('.desk-v1-rules-sheet')].pop());
  }

  function bindReadout(host, camp) {
    const review = host.querySelector('[data-ap-review]');
    // Home keeps its filter in its own state, not in the route's params.
    if (review) review.onclick = () => window.deskV1Nav('calendar', { campaignId: camp.id, filter: 'review' });
    const retry = host.querySelector('[data-ap-retry]');
    if (retry) retry.onclick = () => { retry.disabled = true; marks().refresh(); };
  }

  function bindFoot(host, camp) {
    const keep = host.querySelector('[data-ap-raise-keep]');
    if (keep) keep.onclick = () => {
      const form = formFor(camp);
      form.raise = null;
      Object.assign(form, fieldsFrom(camp));
      update(camp, { fields: true });
    };
    const raise = host.querySelector('[data-ap-raise-save]');
    if (raise) pointerOnly(raise, () => { raise.disabled = true; saveRaise(camp); });
  }

  function bind(host, camp, form, paint) {
    const on = modeOf(camp) === 'on';
    const edited = (key) => {
      if (on) { editedOn(camp, form, key); return; }
      // Settings change: whatever was previewed is no longer what is asked for.
      form.seq += 1;
      form.preview = null;
      form.error = '';
    };
    host.querySelectorAll('[data-ap-account]').forEach((box) => box.onchange = () => {
      form.accounts = [...host.querySelectorAll('[data-ap-account]:checked')].map((b) => b.dataset.apAccount);
      edited('accounts');
    });
    host.querySelectorAll('[data-ap-field]').forEach((input) => input.onchange = () => {
      form[input.dataset.apField] = input.value;
      edited(input.dataset.apField);
    });
    const preview = host.querySelector('[data-ap-preview]');
    if (preview) preview.onclick = async () => {
      const wrong = problems(form);
      if (wrong.length) { form.error = wrong.join(' '); paint(); return; }
      form.include = false;
      const asked = readPreview(camp, form);
      paint();
      await asked;
      paint();
    };
    const include = host.querySelector('[data-ap-include]');
    if (include) pointerOnly(include, async () => {
      form.include = include.checked;
      const waiting = readPreview(camp, form);
      paint();
      await waiting;
      paint();
    });
    const back = host.querySelector('[data-ap-back]');
    if (back) back.onclick = () => { form.seq += 1; form.busy = false; form.preview = null; form.include = false; form.error = ''; paint(); };
    const go = host.querySelector('[data-ap-activate]');
    if (go) pointerOnly(go, () => confirmActivate(camp, form, paint));
    host.querySelectorAll('[data-ap-turn-off]').forEach((off) => { off.onclick = () => turnOff(camp, paint); });
    const reload = host.querySelector('[data-ap-reload]');
    if (reload) reload.onclick = async () => {
      reload.disabled = true;
      await saves().reread(camp);
      await marks().refresh();
      paint();
    };
    const brief = host.querySelector('[data-ap-brief]');
    if (brief) brief.onclick = () => window.deskV1GotoCampaignPanel('how', { campaignId: camp.id });
    host.querySelectorAll('[data-answer-id]').forEach((button) => button.onclick = () => {
      const question = window.deskV1CampaignPendingQuestion(camp);
      window.deskV1CampaignAnswerQuestion(camp, question, question.answers.find((a) => a.id === button.dataset.answerId), paint);
    });
    bindReadout(host, camp);
    bindFoot(host, camp);
  }

  function render(host, params) {
    const camp = campaignOf(params.campaignId);
    if (!camp) { host.textContent = 'Campaign not found.'; return; }
    // Opened, not repainted: nothing typed or previewed before carries over, and
    // the server is asked once what it says now.
    const opened = !host.querySelector('[data-ap]');
    if (opened) forms.delete(camp.id);
    hosts.set(camp.id, host);
    host.dataset.apCampaign = camp.id;
    host.apParams = params;
    // A reply for a panel that was hidden, or for another campaign, is not drawn.
    if (!host.apStop) host.apStop = marks().watch(() => onRead(host));
    const paint = () => {
      if (!live(host, camp.id)) return;
      render(host, params);
      const summaryEl = document.getElementById('desk-v1-camp-summary');
      if (summaryEl) window.deskV1FillCampaignSummary(summaryEl, params);
      params.onChange?.();
    };
    const form = formFor(camp);
    const mode = modeOf(camp);
    host.dataset.apMode = mode;
    host.innerHTML = `<div class="dc-ap" data-ap>
      ${mode === 'unknown' ? unknownHTML() : mode === 'ended' ? endedHTML(camp) : mode === 'on' ? onHTML(camp, form)
    : form.preview ? previewHTML(camp, form) : settingsHTML(camp, form)}
      <div data-ap-term></div>
    </div>`;
    const projectHost = host.querySelector('[data-ap-project]');
    if (projectHost && window.deskV1MountProjectField) {
      window.deskV1MountProjectField(projectHost, camp);
      projectHost.addEventListener('change', () => setTimeout(paint, 0));
    }
    window.DeskV1CampaignTerm.mount(host.querySelector('[data-ap-term]'), camp, paint);
    bind(host, camp, form, paint);
    // After the shell's own sync of the bar, which clears this line.
    queueMicrotask(() => {
      if (live(host, camp.id)) window.DeskV1AgentBar?.firstRun(BAR_LINE);
    });
    if (opened) marks().open();
  }

  // Leaving the drawer drops unsaved settings and any half-read preview.
  const reset = (campaignId) => {
    const form = forms.get(campaignId);
    if (form) form.seq += 1;
    forms.delete(campaignId);
  };

  window.DeskV1Autopilot = { render, summary, reset };
})();
