// The campaign drawer's Autopilot block: settings, preview, Activate, Confirm and
// the on-state readout (docs/DESK_AUTOPILOT_CONTRACT.md). Turning it on takes a
// click or tap on Activate, then on Confirm, then the dashboard passcode. Nothing
// here is offered to the agent: no Ask button, and no keyboard activation.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const store = () => window.DeskV1Store;
  const kit = () => window.DeskV1Kit;
  const marks = () => window.DeskV1AutopilotMarks;
  const OFF_LINE = 'Off: every post waits for your approval.';
  const ON_LINE = 'On: posts inside these limits go out at their time without asking.';
  // The agent bar's line on this block: where the switch is, nothing it can do.
  const BAR_LINE = 'Autopilot is switched on and off by you, in this campaign’s Autopilot block.';
  const forms = new Map();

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

  function summary(camp) {
    const state = camp.autopilot;
    if (state?.enabled) {
      return camp.state === 'paused' ? 'On, but the campaign is paused: nothing is sent until you resume.' : ON_LINE;
    }
    return `${OFF_LINE}${state?.off?.reason ? ` ${state.off.reason}` : ''}`;
  }

  function formFor(camp) {
    if (!forms.has(camp.id)) {
      const plan = camp.plan || {};
      forms.set(camp.id, {
        accounts: (plan.accounts || []).filter((id) => channels().some((c) => c.id === id)),
        per_week: plan.cadence?.per_week ?? '',
        end_date: String(plan.end?.date || camp.term?.ends || '').slice(0, 10),
        post_cap: plan.end?.post_cap ?? '',
        include: false, preview: null, error: '', busy: false, raise: null, sentBack: null,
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

  function fieldsHTML(form) {
    return `<fieldset class="dc-ap-accounts"><legend>Accounts</legend>
        ${channels().map((c) => `<label><input type="checkbox" data-ap-account="${esc(c.id)}" ${form.accounts.includes(c.id) ? 'checked' : ''}>
          <span>${esc(accountName(c.id))}${c.connected === false ? ' <small>not connected</small>' : byHand(c.id) ? ' <small>you post it by hand</small>' : ''}</span></label>`).join('') || '<p>No accounts connected yet.</p>'}
      </fieldset>
      <label class="dc-ap-field"><span>Posts a week</span><input type="number" min="1" step="1" inputmode="numeric" data-ap-field="per_week" value="${esc(form.per_week)}"></label>
      <label class="dc-ap-field"><span>End date</span><input type="date" required data-ap-field="end_date" value="${esc(form.end_date)}"></label>
      <label class="dc-ap-field"><span>Total posts (optional)</span><input type="number" min="1" step="1" inputmode="numeric" placeholder="no cap" data-ap-field="post_cap" value="${esc(form.post_cap)}"></label>`;
  }

  function budgetLine(camp) {
    const budget = camp.how?.budget;
    return budget && budget.source !== 'none'
      ? `Spending up to $${budget.amount || 0} (set under Limits).`
      : 'No campaign budget is set, so posts that cost money wait for you. Set one under Limits.';
  }

  // A started campaign keeps its project; one without can still be given one.
  const pickable = (camp) => ['draft', 'proposed'].includes(camp.state) || !camp.projectId;

  const errorHTML = (form) => (form.error ? `<p class="dc-ap-error" data-ap-error role="alert">${esc(form.error)}</p>` : '');

  // ── off: settings ──
  function settingsHTML(camp, form) {
    const project = projectOf(camp);
    const question = ['draft', 'proposed'].includes(camp.state) ? window.deskV1CampaignPendingQuestion(camp) : null;
    const need = !project ? 'Pick a project before turning Autopilot on.'
      : !project.presence?.desk_agent ? `Choose a Desk agent for ${project.name} in Brief before turning Autopilot on.` : '';
    const demo = !store().live();
    return `<p class="dc-ap-lead" data-ap-state="off"><strong>Not switched on.</strong> ${OFF_LINE} ${ON_LINE}</p>
      ${demo ? '<p class="dc-ap-note" data-ap-demo>Demo data: Autopilot cannot be previewed or switched on here.</p>' : ''}
      ${camp.autopilot?.off?.reason ? `<p class="dc-ap-note" data-ap-off-reason>${esc(camp.autopilot.off.reason)}</p>` : ''}
      ${question ? `<div class="dc-ap-question" data-needs-answer data-blocker-id="${esc(question.id)}"><strong>Needs your answer</strong>
        <p>${esc(question.question)}</p>
        ${question.answers.map((a) => `<button type="button" class="btn-secondary" data-answer-id="${esc(a.id)}">${esc(a.label)}</button>`).join('')}</div>` : ''}
      ${pickable(camp) ? '<div data-ap-project></div>' : `<p class="dc-ap-note" data-launch-project-ro>Project: ${esc(project ? project.name : 'none')}</p>`}
      ${fieldsHTML(form)}
      <p class="dc-ap-note" data-ap-budget>${esc(budgetLine(camp))}</p>
      ${need ? `<p class="dc-ap-note" data-ap-need>${esc(need)} ${project ? '<button type="button" class="btn-secondary" data-ap-brief>Open Brief</button>' : ''}</p>` : ''}
      ${errorHTML(form)}
      <div class="dc-ap-actions"><button type="button" class="btn-add" data-ap-preview ${demo || need || form.busy ? 'disabled' : ''}>Preview</button></div>`;
  }

  // A listed waiting post may be past the preview's 14 days, so read it from the store.
  function versionInfo(form, versionId) {
    const row = form.preview.versions.find((r) => r.version_id === versionId);
    if (row) return { account: row.account_id, text: row.text, when: row.scheduled_at };
    for (const family of store().state().families) {
      const version = (family.versions || []).find((v) => v.id === versionId);
      if (version) return { account: version.channelId, text: version.body || family.body || family.title, when: version.scheduledAt };
    }
    return { account: '', text: versionId, when: null };
  }

  function rowHTML(account, when, text, note) {
    return `<li><span class="dc-ap-row-head"><strong>${esc(accountName(account))}</strong>
        <span>${esc(when ? marks().whenText(when) : 'No time set')}</span></span>
      <span class="dc-ap-row-text">${esc(text || 'No text yet')}</span>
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
    r.via === 'per_post' ? 'You already approved this one.' : '')).join('') || '<li>No posts.</li>'}</ul></section>
      <section data-ap-waits><h4>Would wait for you (${waits.length})</h4>
        <ul class="dc-ap-list">${waits.map((r) => rowHTML(r.account_id, r.scheduled_at, r.text,
    r.status === 'manual' ? 'You post this one by hand.' : r.reason)).join('') || '<li>No posts.</li>'}</ul></section>
      ${waiting.length ? `<section class="dc-ap-include" data-ap-waiting>
        <label><input type="checkbox" data-ap-include ${form.include ? 'checked' : ''} ${form.busy ? 'disabled' : ''}>
          <span>Also send the ${posts(waiting.length)} already waiting</span></label>
        <ul class="dc-ap-list">${waiting.map((id) => {
    const info = versionInfo(form, id);
    return rowHTML(info.account, info.when, info.text, '');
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
  function onHTML(camp, form) {
    const state = camp.autopilot;
    const view = marks().view(camp.id);
    const rows = marks().forCampaign(camp.id);
    const next = rows.filter((r) => r.status === 'will_send').sort((a, b) => a.send_at.localeCompare(b.send_at)).slice(0, 3);
    const waits = rows.filter((r) => r.in_queue).length;
    const agent = kit().resolveDeskAgent(state.agent).name || 'Your Desk agent';
    const lead = camp.state === 'paused' ? 'The campaign is paused: nothing is sent until you resume.'
      : 'Posts inside these limits go out at their time without asking.';
    return `<p class="dc-ap-lead" data-ap-state="on"><strong>On.</strong> ${lead}</p>
      <p class="dc-ap-note" data-ap-by>Turned on by ${state.by === 'human' ? 'you' : esc(state.by)}, ${esc(marks().whenText(state.at))}. ${esc(agent)} drafts.</p>
      <p data-ap-week>${view?.per_week != null ? `This week: ${view.weekly_count} of ${posts(view.per_week)}.` : 'This week: reading.'}</p>
      <section data-ap-next><h4>Next sends</h4><ul class="dc-ap-list">${next.map((r) =>
    rowHTML(r.account_id, r.send_at, firstLine(r.text), '')).join('') || '<li>Nothing is scheduled to go out.</li>'}</ul></section>
      ${waits ? `<p data-ap-waits-count>${posts(waits)} ${waits === 1 ? 'waits' : 'wait'} for you. <button type="button" class="btn-secondary" data-ap-review>Open To review</button></p>` : ''}
      ${form.sentBack ? `<section class="dc-ap-note" data-ap-sent-back role="status">${form.sentBack.length
    ? `Saved. ${posts(form.sentBack.length)} now ${form.sentBack.length === 1 ? 'waits' : 'wait'} for you:<ul class="dc-ap-list">${form.sentBack.map((r) =>
      rowHTML(r.account_id, r.scheduled_at, firstLine(r.text), r.reason)).join('')}</ul>`
    : 'Saved. No post was sent back.'}</section>` : ''}
      <h4>Limits it runs inside</h4>
      ${fieldsHTML(form)}
      <p class="dc-ap-note" data-ap-budget>${esc(budgetLine(camp))}</p>
      ${form.raise ? `<div class="dc-ap-raise" data-ap-raise role="alert">
        <p>This raises a limit (${esc(window.DeskV1LimitsDiff.text(form.raise.rows))}). Saving turns Autopilot off until you activate it again.</p>
        <button type="button" class="btn-secondary" data-ap-raise-keep>Keep the old limit</button>
        <button type="button" class="btn-add" data-ap-raise-save>Save and turn Autopilot off</button></div>` : ''}
      ${errorHTML(form)}
      <div class="dc-ap-actions"><button type="button" class="btn-secondary" data-ap-turn-off ${form.busy ? 'disabled' : ''}>Turn off</button></div>`;
  }

  // Activate and Confirm answer to a pointer only. A keyboard "click" has no
  // click count; the keys are also stopped so nothing else picks them up.
  function pointerOnly(button, act) {
    const stop = (event) => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); event.stopPropagation(); }
    };
    button.addEventListener('keydown', stop);
    button.addEventListener('keyup', stop);
    button.onclick = (event) => { if (event.detail) act(); };
  }

  function adopt(camp, server) {
    ['state', 'plan', 'approval', 'approvals', 'autopilot', 'log'].forEach((key) => {
      if (server?.[key] !== undefined) camp[key] = server[key];
    });
  }

  function confirmHTML(camp, form) {
    const body = settings(camp, form);
    const hand = body.accounts.filter(byHand);
    const waiting = form.preview.waiting.length;
    const drafts = kit().deskAgentName({ project: projectOf(camp) });
    const talking = window.DeskV1AgentBar?.agentName();
    return `<div data-ap-confirm><p>Without asking you, “${esc(camp.plan.title || 'this campaign')}” may post:</p>
      <ul>
        <li>on ${esc(body.accounts.map(accountName).join(', '))}</li>
        <li>at most ${posts(body.per_week)} a week</li>
        <li>until ${esc(longDay(body.end_date))}</li>
        <li>${body.post_cap ? `at most ${posts(body.post_cap)} in total` : 'with no cap on the total'}</li>
      </ul>
      <p>${esc(budgetLine(camp))}</p>
      ${hand.length ? `<p>${esc(hand.map(accountName).join(', '))}: you post these by hand.</p>` : ''}
      ${waiting ? `<p data-ap-confirm-waiting>${form.include
    ? `The ${posts(waiting)} already waiting ${waiting === 1 ? 'is' : 'are'} included.`
    : `The ${posts(waiting)} already waiting ${waiting === 1 ? 'stays' : 'stay'} waiting.`}</p>` : ''}
      <p data-ap-drafts>${esc(talking && talking !== drafts ? `${drafts} drafts; you are talking to ${talking}.` : `${drafts} drafts.`)}</p></div>`;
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
    pointerOnly(accept, accept.onclick);
  }

  async function activate(camp, form, body, paint) {
    form.error = '';
    try {
      const res = await window.humanProofFetch(url(camp, 'activate'), { method: 'POST', body: JSON.stringify(body) },
        { title: 'Turn on Autopilot', description: 'Re-enter your dashboard passcode to turn on Autopilot for this campaign.' });
      if (res === null) return;
      if (!res.ok) {
        form.error = res.body?.error || res.body?.message || `HTTP ${res.status}`;
        // Something moved since the preview: show the new one before asking again.
        if (res.status === 409) await readPreview(camp, form, form.error);
      } else {
        adopt(camp, res.body);
        forms.delete(camp.id);
        await marks().refresh();
      }
    } catch (e) {
      form.error = e.message || String(e);
    }
    paint();
  }

  async function readPreview(camp, form, keepError = '') {
    form.busy = true;
    try {
      form.preview = await store().api('POST', url(camp, 'preview'), settings(camp, form));
      form.error = keepError;
    } catch (e) {
      form.preview = null;
      form.error = e.message || String(e);
    } finally {
      form.busy = false;
    }
  }

  // While on, a lower limit saves at once; a higher one waits for a second press.
  function nextPlan(camp, form) {
    const body = settings(camp, form);
    const plan = camp.plan || {};
    return { ...plan, accounts: body.accounts, cadence: { ...plan.cadence, per_week: body.per_week },
      end: { ...plan.end, date: body.end_date, post_cap: body.post_cap } };
  }

  async function save(camp, form, plan, paint) {
    const previous = camp.plan;
    form.error = '';
    form.raise = null;
    form.busy = true;
    // What was covered before this save, read now: the drawer may have just opened.
    await marks().refresh();
    const before = marks().coveredIds(camp.id);
    camp.plan = plan;
    try {
      await window.deskV1PatchCampaign(camp, ['plan']);
      await marks().refresh();
      if (camp.autopilot?.enabled) {
        const still = new Set(marks().coveredIds(camp.id));
        form.sentBack = before.filter((id) => !still.has(id)).map((id) => marks().row(id)).filter(Boolean);
        form.busy = false;
      } else {
        forms.delete(camp.id);
      }
    } catch (e) {
      camp.plan = previous;
      form.busy = false;
      forms.delete(camp.id);
      formFor(camp).error = `Not saved. ${e.message || e}`;
    }
    paint();
  }

  function changedWhileOn(camp, form, paint) {
    form.sentBack = null;
    form.raise = null;
    const wrong = problems(form);
    if (wrong.length) { form.error = wrong.join(' '); paint(); return; }
    form.error = '';
    const plan = nextPlan(camp, form);
    const bounds = window.deskV1CampaignBounds;
    const rows = window.DeskV1LimitsDiff.diff(camp.approval?.bounds || bounds(camp), bounds({ ...camp, plan }), accountName);
    if (rows.length) { form.raise = { plan, rows }; paint(); return; }
    save(camp, form, plan, paint);
  }

  function turnOff(camp, paint) {
    kit().openConfirmSheet({
      title: 'Turn off Autopilot?',
      body: `“${camp.plan.title || 'This campaign'}”: every post waits for your approval again. Posts you approved yourself still go out.`,
      confirmLabel: 'Turn off',
      onConfirm: async () => {
        try {
          adopt(camp, await store().api('POST', url(camp, 'off'), {}));
          forms.delete(camp.id);
          await marks().refresh();
        } catch (e) {
          kit().toast(`Autopilot is still on: ${e.message || e}`);
        }
        paint();
      },
    });
  }

  function bind(host, camp, form, paint) {
    const on = !!camp.autopilot?.enabled;
    const edited = () => {
      if (on) { changedWhileOn(camp, form, paint); return; }
      form.preview = null;
      form.error = '';
    };
    host.querySelectorAll('[data-ap-account]').forEach((box) => box.onchange = () => {
      form.accounts = [...host.querySelectorAll('[data-ap-account]:checked')].map((b) => b.dataset.apAccount);
      edited();
    });
    host.querySelectorAll('[data-ap-field]').forEach((input) => input.onchange = () => {
      form[input.dataset.apField] = input.value;
      edited();
    });
    const preview = host.querySelector('[data-ap-preview]');
    if (preview) preview.onclick = async () => {
      const wrong = problems(form);
      if (wrong.length) { form.error = wrong.join(' '); paint(); return; }
      form.include = false;
      await readPreview(camp, form);
      paint();
    };
    const include = host.querySelector('[data-ap-include]');
    if (include) include.onchange = async () => {
      form.include = include.checked;
      const waiting = readPreview(camp, form);
      paint();
      await waiting;
      paint();
    };
    const back = host.querySelector('[data-ap-back]');
    if (back) back.onclick = () => { form.preview = null; form.include = false; form.error = ''; paint(); };
    const go = host.querySelector('[data-ap-activate]');
    if (go) pointerOnly(go, () => confirmActivate(camp, form, paint));
    const off = host.querySelector('[data-ap-turn-off]');
    if (off) off.onclick = () => turnOff(camp, paint);
    const keep = host.querySelector('[data-ap-raise-keep]');
    if (keep) keep.onclick = () => { forms.delete(camp.id); paint(); };
    const raise = host.querySelector('[data-ap-raise-save]');
    if (raise) raise.onclick = () => save(camp, form, form.raise.plan, paint);
    const review = host.querySelector('[data-ap-review]');
    if (review) review.onclick = () => window.deskV1JumpTo('home', { filter: 'review' });
    const brief = host.querySelector('[data-ap-brief]');
    if (brief) brief.onclick = () => window.deskV1GotoCampaignPanel('how', { campaignId: camp.id });
    host.querySelectorAll('[data-answer-id]').forEach((button) => button.onclick = () => {
      const question = window.deskV1CampaignPendingQuestion(camp);
      window.deskV1CampaignAnswerQuestion(camp, question, question.answers.find((a) => a.id === button.dataset.answerId), paint);
    });
  }

  function render(host, params) {
    const camp = campaignOf(params.campaignId);
    if (!camp) { host.textContent = 'Campaign not found.'; return; }
    const paint = () => {
      if (!host.isConnected || host.dataset.panel !== 'launch') return;
      render(host, params);
      const summaryEl = document.getElementById('desk-v1-camp-summary');
      if (summaryEl) window.deskV1FillCampaignSummary(summaryEl, params);
      params.onChange?.();
    };
    const form = formFor(camp);
    const on = !!camp.autopilot?.enabled;
    const over = ['completed', 'archived'].includes(camp.state);
    host.innerHTML = `<div class="dc-ap" data-ap>
      ${on ? onHTML(camp, form) : over ? `<p class="dc-ap-lead" data-ap-state="off">${OFF_LINE} This campaign is ${esc(camp.state)}.</p>`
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
      if (host.isConnected && !host.hidden && host.dataset.panel === 'launch') window.DeskV1AgentBar?.firstRun(BAR_LINE);
    });
    if (on) marks().refresh().then((changed) => { if (changed) paint(); });
  }

  // Leaving the drawer drops unsaved settings and any half-read preview.
  const reset = (campaignId) => forms.delete(campaignId);

  window.DeskV1Autopilot = { render, summary, reset };
})();
