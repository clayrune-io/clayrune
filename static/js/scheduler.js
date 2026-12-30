// ── Scheduler ─────────────────────────────────────────────────────────────

let schedulerEditId = null; // null = adding new, string = editing existing

// Master kill-switch mirror (config key `scheduler_paused`). Cached so the
// card list can label rows "paused" instead of showing a next-run time that
// will never fire. Re-read from /api/config whenever the modal opens.
let _schedPaused = false;

async function openScheduler() {
  window.GroupedSideMenu?.detachSubmenuScreen('__scheduler');
  const modalId = '__scheduler';
  if (openModals.has(modalId)) {
    const entry = openModals.get(modalId);
    if (entry.minimized) restoreModal(modalId);
    focusModal(modalId);
    return;
  }

  const win = document.createElement('div');
  win.className = 'modal-window';
  win.dataset.modalId = modalId;
  const content = document.createElement('div');
  content.className = 'modal-content';
  _clampModalSize(content, 700);
  content.innerHTML = `
    <div class="modal-header" style="display:flex;align-items:center;justify-content:space-between;padding:16px 24px 12px 28px">
      <span style="font-size:16px;font-weight:700;color:var(--text)">Scheduled Tasks</span>
      <div class="modal-window-controls" style="position:static;display:flex;gap:4px">
        <button class="modal-minimize" onclick="minimizeModal('${modalId}')" title="Minimize">&#x2015;</button>
        <button class="modal-close" onclick="closeModalById('${modalId}')" title="Close">&#10005;</button>
      </div>
    </div>
    <div class="scheduler-body">
    <div class="scheduler-section" style="padding-top:4px;padding-bottom:0">
      <div id="scheduler-pause-bar"></div>
    </div>
    <div class="scheduler-section" id="automation-suggestion-section" style="padding-top:12px;display:none">
      <div style="margin-bottom:12px">
        <span style="font-size:13px;font-weight:700;color:var(--text)">Suggested Automations
          <span class="memory-hint" style="margin:0;font-weight:normal;display:block">Jobs proposed from work you keep dispatching by hand. Nothing runs until you accept it; dismissing one retires it for good.</span></span>
      </div>
      <div id="automation-suggestion-list"></div>
    </div>
    <div class="scheduler-section" style="padding-top:12px">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px">
        <span style="font-size:13px;font-weight:700;color:var(--text)">Autonomous Stewards
          <span class="memory-hint" style="margin:0;font-weight:normal;display:block">Fire-and-forget agents that set their own next steps and ask before anything irreversible.</span></span>
        <button class="btn-add" style="padding:6px 14px;font-size:12px;flex-shrink:0" onclick="showStewardForm()">+ New Steward</button>
      </div>
      <div id="steward-form-area"></div>
      <div id="steward-list"><div class="schedule-empty">Loading…</div></div>
    </div>
    <div class="scheduler-section" style="padding-top:20px;margin-top:8px;border-top:1px solid var(--border)">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px">
        <span style="font-size:13px;font-weight:700;color:var(--text)">Scheduled Tasks
          <span class="memory-hint" style="margin:0;font-weight:normal;display:block">Dispatch an agent with a fixed prompt at set times.</span></span>
        <span style="display:flex;gap:6px;flex-shrink:0">
          <button class="btn-header-action" style="padding:6px 12px;font-size:12px"
                  onclick="openSchedulerCalendar()" title="See these runs on a calendar">Calendar &#8599;</button>
          <button class="btn-add" style="padding:6px 14px;font-size:12px" onclick="showScheduleForm()">+ Add Schedule</button>
        </span>
      </div>
      <div id="schedule-form-area"></div>
      <div id="schedule-list"><div class="schedule-empty">Loading...</div></div>
    </div>
    </div>`;
  win.appendChild(content);
  document.getElementById('modal-layer').appendChild(win);

  const z = nextModalZ++;
  win.style.zIndex = z;
  openModals.set(modalId, { projectId: null, element: win, minimized: false, zIndex: z });
  centerModalElement(win);
  focusModal(modalId);

  // Pause state first: both lists below label their rows from it.
  await refreshSchedulerPause();
  if (window.renderStewards) window.renderStewards();
  await refreshScheduleList();
  // Last, and never blocking: the suggestion queue is the least urgent thing in
  // this modal, and its section stays hidden when there is nothing pending.
  if (window.refreshAutomationSuggestions) window.refreshAutomationSuggestions();
}

// ── Master kill-switch ─────────────────────────────────────────────────────
// One switch that stops EVERY scheduled dispatch — schedules and stewards, at
// any hour — without touching the per-schedule enable flags, so turning it
// back on restores exactly what was running before. Manual dispatch and
// "Run Now" are unaffected: explicitly-invoked agents always run.

async function refreshSchedulerPause() {
  try {
    const cfg = await (await fetch(API_BASE + '/api/config')).json();
    _schedPaused = !!cfg.scheduler_paused;
    try { _globalConfig.scheduler_paused = _schedPaused; } catch(_) {}
  } catch(e) { /* keep the last known value */ }
  renderSchedulerPause();
}

function renderSchedulerPause() {
  const el = document.getElementById('scheduler-pause-bar');
  if (!el) return;
  const border = _schedPaused ? 'var(--amber)' : 'var(--border)';
  const bg = _schedPaused ? 'var(--amber-dim)' : 'transparent';
  const title = _schedPaused ? 'All scheduled runs are PAUSED' : 'Scheduled runs are active';
  const hint = _schedPaused
    ? 'Nothing dispatches on a schedule — no tasks, no stewards, at any hour. Only agents you start yourself run. Individual schedules keep their settings and resume as they were.'
    : 'Turn this on to stop every scheduled task and steward at once, without disabling them one by one.';
  el.innerHTML = `<div style="display:flex;align-items:center;gap:14px;justify-content:space-between;
        padding:10px 14px;border:1px solid ${border};background:${bg};border-radius:10px">
      <span style="min-width:0">
        <span style="font-size:13px;font-weight:700;color:${_schedPaused ? 'var(--amber-text)' : 'var(--text)'}">${esc(title)}</span>
        <span class="memory-hint" style="margin:2px 0 0;font-weight:normal;display:block">${esc(hint)}</span>
      </span>
      <div class="schedule-toggle ${_schedPaused ? 'on' : ''}" style="flex-shrink:0"
           onclick="toggleSchedulerPause()"
           title="${_schedPaused ? 'Resume scheduled runs' : 'Pause all scheduled runs'}"></div>
    </div>`;
}

async function toggleSchedulerPause() {
  const next = !_schedPaused;
  // MC-995: PUT /api/config is human-only-gated server-side now, so the
  // optimistic flip has to wait for the passcode modal before it can be
  // "instant" — flipping first and showing the modal after would let a
  // cancelled/wrong-passcode attempt leave the switch showing a state the
  // server never accepted.
  const result = await humanProofFetch(API_BASE + '/api/config', {
    method: 'PUT',
    body: JSON.stringify({ scheduler_paused: next }),
  }, {
    title: next ? 'Pause scheduler' : 'Resume scheduler',
    description: `Re-enter your dashboard passcode to ${next ? 'pause' : 'resume'} all scheduled runs.`,
  });
  if (result === null) return; // cancelled — leave state untouched
  if (!result.ok) {
    showToast('Failed to change scheduler state', 4000);
    return;
  }
  _schedPaused = next;
  renderSchedulerPause();
  try { _globalConfig.scheduler_paused = next; } catch(_) {}
  showToast(next ? 'All scheduled runs paused' : 'Scheduled runs resumed');
  refreshScheduleList();
  // The kill-switch decides whether ANY chip on the calendar can fire, so the
  // grid has to repaint with it — a stale grid would contradict its own banner.
  if (window.renderScheduleCalendar) window.renderScheduleCalendar();
  if (window.renderStewards) window.renderStewards();
  if (window.refreshScheduleBanner) window.refreshScheduleBanner();
}

// The project's own accent, so a row here, its block on the calendar, the
// project's tile and its room on the Floor are all one colour. See
// _scalProjectColor — same rule, same fallback.
function _schedProjectColor(projectId) {
  let projects = [];
  try { projects = (typeof allProjects === 'undefined') ? [] : (allProjects || []); } catch (e) {}
  const p = projects.find(x => x && x.id === projectId);
  return (p && p.modal_color && p.modal_color.color) || 'var(--accent)';
}

async function refreshScheduleList() {
  const container = document.getElementById('schedule-list');
  if (!container) return;
  try {
    const res = await fetch(API_BASE + '/api/schedules');
    const allSchedules = await res.json();
    // Steward-managed schedules are surfaced as steward cards above, not as raw
    // rows here — hide them so the list stays user-authored schedules only.
    // Steward roles get their own cards (steward-role-editor.js) for the same reason.
    const schedules = allSchedules.filter(s => !s.steward && !('steward_role' in s));
    if (!schedules.length) {
      container.innerHTML = '<div class="schedule-empty">No scheduled tasks yet. Click "+ Add Schedule" to create one.</div>';
      return;
    }
    container.innerHTML = schedules.map(s => {
      const enabledClass = s.enabled ? 'on' : '';
      const cardClass = (s.enabled ? '' : ' disabled') + (s.last_error ? ' sched-failed' : '');
      const desc = scheduleDescription(s);
      const lastRun = s.last_run ? timeAgoShort(s.last_run) : 'never';
      // A timer fire that failed to dispatch never produces a run, so nothing
      // else on this card would otherwise show it happened.
      const errorLine = s.last_error
        ? `<div class="schedule-card-error" title="${esc(s.last_error)}">
             &#9888; Failed ${s.last_error_at && typeof timeAgoShort === 'function' ? timeAgoShort(s.last_error_at) : ''}: ${esc(s.last_error)}
           </div>`
        : '';
      // A switched-off row says since when and why; a re-enabled one says what
      // the pause skipped for two weeks after. Otherwise a week of missed slots
      // reads as a healthy card with no error (2026-10-24).
      const ago = (iso) => iso && typeof timeAgoShort === 'function' ? timeAgoShort(iso) : '';
      const lp = s.last_pause;
      const pauseLine = !s.enabled && s.disabled_at
        ? `<div class="schedule-card-error sched-pause-line" title="${esc(s.disabled_reason || '')}">
             Disabled ${ago(s.disabled_at)}${s.disabled_reason ? ': ' + esc(s.disabled_reason) : ''}
           </div>`
        : (s.enabled && lp && lp.missed_slots && (Date.now() - new Date(lp.to).getTime()) < 14 * 864e5)
          ? `<div class="schedule-card-error sched-pause-line" title="${esc(`Disabled ${lp.from} to ${lp.to}${lp.reason ? ' (' + lp.reason + ')' : ''}`)}">
               Skipped ${lp.missed_slots} run${lp.missed_slots === 1 ? '' : 's'} while disabled (re-enabled ${ago(lp.to)})
             </div>`
          : '';
      const nextRun = _schedPaused && s.enabled
        ? 'paused'   // the master switch is on — a next-run time would be a lie
        : (s.next_run ? formatScheduleTime(s.next_run) : (s.enabled ? 'calculating...' : 'disabled'));
      const descLine = s.description
        ? `<div class="schedule-card-desc" title="${esc(s.description)}" style="font-size:11px;color:var(--text-muted);margin:2px 0 4px;font-style:italic;overflow:hidden;text-overflow:ellipsis;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical">${esc(s.description)}</div>`
        : '';
      const continueBadge = (s.continue_session === false)
        ? `<span title="Each run starts a fresh session" style="color:var(--text-muted)">Fresh each run</span>`
        : `<span title="Resumes from previous run so the agent remembers prior work" style="color:var(--accent)">Continues prior session</span>`;
      // Who runs it. An inherited persona is marked as such: it changes when
      // someone edits the project, and a row that looks pinned but isn't is
      // the kind of surprise that only shows up in a transcript.
      const cd = s.character_display;
      const agentPill = cd
        ? `<span class="sched-who${cd.inherited ? ' inherited' : ''}${cd.missing ? ' missing' : ''}"
             title="${esc(cd.missing ? `Persona "${cd.name}" no longer exists — this runs with no persona`
                        : cd.inherited ? `Inherited from the project's default persona`
                        : `Runs as ${cd.name}`)}"
             >${window.avatarHTML(cd.avatar, 16)}<span>${esc(cd.name)}</span>${
               cd.missing ? '<span class="sched-who-tag">missing</span>'
               : cd.inherited ? '<span class="sched-who-tag">default</span>' : ''}</span>`
        : '';
      // A workflow-invoking schedule has no task/persona/continue-session of
      // its own -- those live per-step inside the workflow. Show what it DOES
      // point at instead, with the same missing-badge convention agentPill
      // already uses (MC-871 Q4).
      const wd = s.workflow_display;
      const targetLine = wd
        ? `<div class="schedule-card-task" title="${esc(wd.name)}">
             <span class="sched-who${wd.missing ? ' missing' : ''}" title="${esc(wd.missing
               ? `Workflow "${wd.name}" no longer exists — this schedule can never fire`
               : `Runs the "${wd.name}" workflow`)}">&#x1F500; ${esc(wd.name)}${
               wd.missing ? '<span class="sched-who-tag">missing</span>' : ''}</span>
           </div>`
        : `<div class="schedule-card-task" title="${esc(s.task)}">${esc(s.task)}</div>`;
      const rc = s.run_condition;
      const condBadge = rc
        ? `<span title="Fires only when the ${esc(rc.engine || "agent's engine")} weekly window resets within ${esc(rc.lead_hours)}h and usage is below ${esc(rc.ceiling_percent)}%. Other ticks are skipped; see Runs." style="color:var(--accent)">&#x23F3; Leftover allowance only (&le;${esc(rc.lead_hours)}h to reset, &lt;${esc(rc.ceiling_percent)}% used)</span>`
        : '';
      return `<div class="schedule-card-wrap">
        <div class="schedule-card${cardClass}">
          <div class="schedule-card-body">
            <div class="schedule-card-project" style="color:${_schedProjectColor(s.project_id)}">${
              esc(s.project_name || s.project_id)}${agentPill}</div>
            ${descLine}
            ${targetLine}
            ${errorLine}${pauseLine}
            <div class="schedule-card-meta">
              <span>${desc}</span>
              <span>Last: ${lastRun}</span>
              <span>Next: ${nextRun}</span>
              ${wd ? '' : continueBadge}
              ${condBadge}
            </div>
          </div>
          <div class="schedule-card-actions">
            <div class="schedule-toggle ${enabledClass}" onclick="toggleScheduleEnabled('${esc(s.id)}', ${!s.enabled})" title="${s.enabled ? 'Disable' : 'Enable'}"></div>
            <button class="btn-header-action" style="padding:3px 8px;font-size:11px" onclick="toggleScheduleRuns('${esc(s.id)}','${window.jsAttr(s.project_id || '')}')" title="Show past runs">Runs</button>
            <button class="btn-header-action" style="padding:3px 8px;font-size:11px" onclick="editSchedule('${esc(s.id)}')">Edit</button>
            <button class="btn-header-action" style="padding:3px 8px;font-size:11px;color:var(--red-text);border-color:var(--red)" onclick="deleteSchedule('${esc(s.id)}')">Del</button>
            <button class="btn-header-action" style="padding:3px 8px;font-size:11px;color:var(--accent);border-color:var(--accent)" onclick="runScheduleNow('${esc(s.id)}')" title="Dispatch this task now">&#x25B6; Run Now</button>
          </div>
        </div>
        <div class="runs-panel" id="schedule-runs-${esc(s.id)}" style="display:none"></div>
      </div>`;
    }).join('');
  } catch(e) {
    container.innerHTML = '<div class="schedule-empty">Failed to load schedules.</div>';
  }
}

async function runScheduleNow(scheduleId) {
  try {
    const res = await fetch(API_BASE + `/api/schedule/${encodeURIComponent(scheduleId)}/run-now`, { method: 'POST' });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      showToast('Run failed: ' + (data.error || res.statusText), 6000);
      return;
    }
    showToast('Schedule dispatched', 3000);
    // Refresh list to update the "Last:" timestamp
    refreshScheduleList();
  } catch(e) {
    showToast('Run failed: ' + e.message, 6000);
  }
}

async function toggleScheduleRuns(scheduleId, projectId) {
  const panel = document.getElementById('schedule-runs-' + scheduleId);
  if (!panel) return;
  if (panel.style.display === 'block') {
    panel.style.display = 'none';
    return;
  }
  panel.style.display = 'block';
  await loadScheduleRunsPage(scheduleId, projectId, 0);
}

async function loadScheduleRunsPage(scheduleId, projectId, offset) {
  const panel = document.getElementById('schedule-runs-' + scheduleId);
  if (!panel) return;
  panel.innerHTML = '<div class="runs-empty">Loading runs...</div>';
  try {
    const limit = 50;
    const url = `${API_BASE}/api/schedule/${encodeURIComponent(scheduleId)}/runs?limit=${limit}&offset=${offset}`;
    const res = await fetch(url);
    if (!res.ok) {
      panel.innerHTML = '<div class="runs-empty">Failed to load runs.</div>';
      return;
    }
    const data = await res.json();
    const runs = data.runs || [];
    const total = data.total || 0;
    const pageFnTemplate = `loadScheduleRunsPage('${esc(scheduleId)}','${window.jsAttr(projectId)}',$OFFSET)`;
    // A workflow-invoking schedule's runs are workflow run records, not
    // agent_log entries (MC-871 Q4) -- different shape, different renderer.
    const rows = data.kind === 'workflow' ? renderWorkflowRunRows(runs) : renderRunRows(runs, projectId);
    panel.innerHTML = _renderScheduleSkipRows(data.skips) + rows
                    + renderRunsPagination(total, data.offset || 0, data.limit || limit, pageFnTemplate);
  } catch(e) {
    panel.innerHTML = '<div class="runs-empty">Failed to load runs.</div>';
  }
}

// Ticks a run condition skipped. No agent ran, so these are not agent_log rows;
// /runs returns them as `skips` (newest first) and they sit above the real runs.
function _renderScheduleSkipRows(skips) {
  if (!skips || !skips.length) return '';
  return skips.slice(0, 10).map(k => `<div class="run-row sched-skip-row" style="cursor:default;opacity:.8" title="${esc(k.reason)}">
      <span class="run-row-ts">${esc(typeof timeAgoShort === 'function' ? timeAgoShort(k.ts) : k.ts)}</span>
      <span class="run-row-status">&#x23ED;</span>
      <span class="run-row-summary">Skipped &mdash; ${esc(k.reason)}</span>
    </div>`).join('');
}

function scheduleDescription(s) {
  const type = s.schedule_type;
  // TZ abbr for time-of-day descriptions (daily / cron) — server interprets
  // these in the host's local zone.
  const tzAbbr = (() => {
    try {
      const m = new Date().toLocaleTimeString('en-US', { timeZoneName: 'short' }).match(/\b([A-Z]{2,5})$/);
      return m ? m[1] : '';
    } catch { return ''; }
  })();
  if (type === 'once') {
    return s.run_at ? 'Once at ' + formatScheduleTime(s.run_at) : 'Once (no time set)';
  } else if (type === 'daily' || type === 'weekly') {
    // 'weekly' is daily-restricted-to-days in the backend too — scheduler_routes
    // runs both through one branch. It had no case here at all, so every weekly
    // schedule described itself as the bare word "weekly" via the fallthrough at
    // the bottom, on EVERY surface that calls this (found 2026-09-12).
    const dayNames = ['', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
    const days = (s.days || []).map(d => dayNames[d] || '?').join(', ');
    const time = s.time || '09:00';
    const when = `${time}${tzAbbr ? ' ' + tzAbbr : ''}`;
    // A weekly schedule with no day is the backend's refuse-to-run case
    // (scheduler_routes.py:385) — say so rather than reading as a daily run.
    if (type === 'weekly') {
      return days ? `Weekly on ${days} at ${when}` : 'Weekly (no day set)';
    }
    return `Daily at ${when}${days ? ' (' + days + ')' : ''}`;
  } else if (type === 'interval') {
    const mins = s.interval_minutes || 60;
    if (mins >= 60 && mins % 60 === 0) return `Every ${mins / 60}h`;
    return `Every ${mins}m`;
  } else if (type === 'cron') {
    return `Cron: ${s.cron_expr || '?'}${tzAbbr ? ' (' + tzAbbr + ')' : ''}`;
  }
  return type;
}

function formatScheduleTime(isoStr) {
  if (!isoStr) return '—';
  try {
    const d = new Date(isoStr);
    const now = new Date();
    const diffMs = d - now;
    const diffMin = Math.round(diffMs / 60000);
    if (diffMin >= 0 && diffMin < 60) return `in ${diffMin}m`;
    if (diffMin >= 60 && diffMin < 1440) return `in ${Math.round(diffMin / 60)}h`;
    const pad = n => String(n).padStart(2, '0');
    return `${pad(d.getMonth()+1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch(e) { return isoStr.slice(0, 16); }
}
// <input type="datetime-local"> speaks LOCAL wall time with no zone attached.
// Slicing an ISO string handed it the UTC reading, so editing a one-shot showed
// a time offset from the one it would actually run at — and saving that back
// MOVED the run. Convert through the Date instead.
function _schedLocalInputValue(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '';
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

// `existing` is either a saved schedule (edit) or a DRAFT with no id — what the
// calendar hands over when you long-press a slot, so the form opens already
// pointed at that moment. Everything below therefore keys "am I editing?" off
// the id, never off the object being present.
function showScheduleForm(existing) {
  schedulerEditId = (existing && existing.id) || null;
  const area = document.getElementById('schedule-form-area');
  if (!area) return;
  const projects = allProjects.filter(p => p.project_path);
  const selPid = (existing && existing.project_id) || projects[0]?.id || '';
  const selType = (existing && existing.schedule_type) || 'daily';
  const selTime = (existing && existing.time) || '09:00';
  const selDays = existing ? (existing.days || []) : [1,2,3,4,5];
  const selInterval = (existing && existing.interval_minutes) || 60;
  const selTask = (existing && existing.task) || '';
  const selDescription = (existing && existing.description) || '';
  const selContinue = existing ? (existing.continue_session !== false) : true;
  const selRunAt = _schedLocalInputValue(existing && existing.run_at);
  const selCron = (existing && existing.cron_expr) || '';
  // once-only: new schedules default to fire-and-forget; pre-feature rows
  // (field absent) keep the old "stay disabled" behavior.
  const selDeleteAfter = existing ? !!existing.delete_after_run : true;

  const selCharacter = (existing && existing.character) || '';
  // Optional run condition (mc/schedule_conditions.py); null = fire every tick.
  const selCond = (existing && existing.run_condition) || null;

  area.innerHTML = `<div class="schedule-form">
    <label>Project</label>
    <select id="sched-project" onchange="reloadSchedCharacters()">${projects.map(p =>
      `<option value="${esc(p.id)}"${p.id === selPid ? ' selected' : ''}>${esc(p.name)}</option>`
    ).join('')}</select>
    <label>Agent <span class="memory-hint" style="margin:0;font-weight:normal">(who runs it &mdash; a persona from this project, or a global one)</span></label>
    <div class="sched-agent-row">
      <span id="sched-agent-face" class="sched-agent-face"></span>
      <select id="sched-agent"><option value="">Loading…</option></select>
    </div>
    <div id="sched-role-area"></div>
    ${window.ApiCreditsSession.scheduleSelect(existing?.billing || 'auto')}
    <label>Description <span class="memory-hint" style="margin:0;font-weight:normal">(for you &mdash; not sent to the agent)</span></label>
    <textarea id="sched-description" rows="2" placeholder="Why this schedule exists, what &ldquo;done&rdquo; looks like, etc.">${esc(selDescription)}</textarea>
    <div id="sched-task-block">
    <label>Task <span class="memory-hint" style="margin:0;font-weight:normal">(the prompt sent on every run)</span></label>
    <textarea id="sched-task" rows="2" placeholder="What should the agent do?">${esc(selTask)}</textarea>
    </div>
    <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-weight:normal">
      <input type="checkbox" id="sched-continue" ${selContinue ? 'checked' : ''} style="margin:0;width:auto">
      <span style="font-weight:600">Continue previous session</span>
      <span class="memory-hint" style="margin:0;font-weight:normal">(resume so the agent remembers prior runs)</span>
    </label>
    <label>Schedule Type</label>
    <div class="sched-type-row">
      <button class="sched-type-btn${selType==='daily'?' active':''}" onclick="setSchedType('daily')">Daily</button>
      <button class="sched-type-btn${selType==='interval'?' active':''}" onclick="setSchedType('interval')">Interval</button>
      <button class="sched-type-btn${selType==='once'?' active':''}" onclick="setSchedType('once')">Once</button>
      <button class="sched-type-btn${selType==='cron'?' active':''}" onclick="setSchedType('cron')">Cron</button>
    </div>
    <div id="sched-type-fields"></div>
    <div id="sched-condition-area">
      <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-weight:normal;margin-top:10px">
        <input type="checkbox" id="sched-cond-on" ${selCond ? 'checked' : ''} onchange="_schedSyncCondition()" style="margin:0;width:auto">
        <span style="font-weight:600">Only spend leftover weekly allowance</span>
        <span class="memory-hint" style="margin:0;font-weight:normal">(a tick that doesn't qualify is skipped and logged in Runs)</span>
      </label>
      <div id="sched-cond-fields" style="display:${selCond ? 'block' : 'none'}">
        <label>Fire only when the weekly window resets within (hours)</label>
        <input type="number" id="sched-cond-lead" value="${selCond ? selCond.lead_hours : 12}" min="0.5" max="168" step="0.5">
        <label>&hellip;and usage so far is below (%)</label>
        <input type="number" id="sched-cond-ceiling" value="${selCond ? selCond.ceiling_percent : 80}" min="1" max="100" step="1">
        <label>Whose allowance <span class="memory-hint" style="margin:0;font-weight:normal">(missing or stale usage data never fires)</span></label>
        <select id="sched-cond-engine">
          <option value=""${!selCond || !selCond.engine ? ' selected' : ''}>The engine this agent runs on</option>
          <option value="claude"${selCond && selCond.engine === 'claude' ? ' selected' : ''}>Claude</option>
          <option value="codex"${selCond && selCond.engine === 'codex' ? ' selected' : ''}>Codex</option>
        </select>
      </div>
    </div>
    <div class="sched-actions">
      <button class="btn-sched-save" onclick="saveSchedule()">${schedulerEditId ? 'Update' : 'Create'}</button>
      ${schedulerEditId ? `<button class="btn-sched-cancel" style="border-color:var(--accent);color:var(--accent)" onclick="runScheduleNow('${esc(schedulerEditId)}')">&#x25B6; Run Now</button>` : ''}
      <button class="btn-sched-cancel" onclick="hideScheduleForm()">Cancel</button>
    </div>
  </div>`;
  renderSchedTypeFields(selType, { time: selTime, days: selDays, interval_minutes: selInterval, run_at: selRunAt, cron_expr: selCron, delete_after_run: selDeleteAfter });
  reloadSchedCharacters(selCharacter);
  _schedSyncCondition();
  // Steward role section (steward-role-editor.js); a no-op until it loads.
  if (window.StewardRoleEditor) window.StewardRoleEditor.mount(existing);
  // The form sits below the Stewards section and the whole schedule list, so on
  // anything smaller than a desktop it opens off-screen and reads as "nothing
  // happened" — true for Edit from the calendar too, not just the new
  // long-press path.
  try { area.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); } catch (e) { area.scrollIntoView(); }
  setTimeout(() => document.getElementById('sched-task')?.focus(), 260);
}

function hideScheduleForm() {
  const area = document.getElementById('schedule-form-area');
  if (area) area.innerHTML = '';
  schedulerEditId = null;
  _schedCharCache.clear();
}

// ── Who runs it ─────────────────────────────────────────────────────────────
// A schedule used to be a project-level task, so it ran as whatever the project
// happened to default to. With the Floor, an agent is a thing you can point at
// — so a scheduled run names one, the same way a chat does.
//
// Cached per project because switching the Project select refetches, and a
// user comparing two projects flips back and forth.
const _schedCharCache = new Map();

async function _schedCharactersFor(pid) {
  if (_schedCharCache.has(pid)) return _schedCharCache.get(pid);
  const res = await fetch(API_BASE + '/api/characters?project_id=' + encodeURIComponent(pid));
  if (!res.ok) throw new Error('characters ' + res.status);
  const list = await res.json();
  _schedCharCache.set(pid, list);
  return list;
}

// `want` is the value to preselect. Passing nothing keeps whatever is already
// chosen — so a project change that still offers the same persona does not
// silently reset it.
async function reloadSchedCharacters(want) {
  const sel = document.getElementById('sched-agent');
  const pid = document.getElementById('sched-project')?.value || '';
  if (!sel || !pid) return;
  const target = (want === undefined) ? sel.value : (want || '');
  sel.innerHTML = '<option value="">Loading…</option>';
  let list;
  try {
    list = await _schedCharactersFor(pid);
  } catch (e) {
    // A picker that cannot list is still usable as "project default" — but say
    // so, rather than showing an empty dropdown that looks like "no personas".
    sel.innerHTML = '<option value="">Project default (persona list unavailable)</option>';
    _paintSchedAgentFace(null);
    return;
  }
  const proj = list.filter(c => c.scope === 'project');
  const glob = list.filter(c => c.scope !== 'project' && !c.shadowed_by_project);
  const label = (c) => (c.agent_name ? `${c.agent_name} — ${c.display_name || c.name}`
                                     : (c.display_name || c.name));
  const opt = (c) => {
    const v = c.scope + ':' + c.name;
    return `<option value="${esc(v)}"${v === target ? ' selected' : ''}>${esc(label(c))}</option>`;
  };
  // Naming the inherited persona matters: an unnamed "default" is the one that
  // changes under you when someone edits the project.
  const dflt = _schedProjectDefault(pid, list);
  const group = (name, rows) => rows.length
    ? `<optgroup label="${esc(name)}">${rows.map(opt).join('')}</optgroup>` : '';
  sel.innerHTML =
    `<option value=""${target ? '' : ' selected'}>${esc(dflt ? `Project default — ${label(dflt)}` : 'Project default (no persona)')}</option>`
    + group('This project', proj)
    + group('Global', glob);
  // A project-scoped pick that does not exist over here cannot be preserved.
  if (target && sel.value !== target) sel.value = '';
  sel.onchange = () => _paintSchedAgentFace(_schedCharCache.get(pid));
  _paintSchedAgentFace(list);
}

function _schedProjectDefault(pid, list) {
  const p = (allProjects || []).find(x => x.id === pid);
  const d = p && p.default_character;
  if (!d) return null;
  const [scope, name] = String(d).split(':');
  return list.find(c => c.scope === scope && c.name === name) || null;
}

function _paintSchedAgentFace(list) {
  const box = document.getElementById('sched-agent-face');
  const sel = document.getElementById('sched-agent');
  if (!box || !sel) return;
  const pid = document.getElementById('sched-project')?.value || '';
  let rec = null;
  if (list) {
    const v = sel.value;
    rec = v ? list.find(c => (c.scope + ':' + c.name) === v) : _schedProjectDefault(pid, list);
  }
  box.innerHTML = window.avatarHTML(rec && rec.avatar, 26);
}

function setSchedType(type) {
  document.querySelectorAll('.sched-type-btn').forEach(b => b.classList.toggle('active', b.textContent.toLowerCase() === type));
  renderSchedTypeFields(type);
  _schedSyncCondition();
}

// The run condition applies to repeating schedules only: a skipped one-shot
// would be consumed, so the server refuses it and the form hides the section.
function _schedSyncCondition() {
  const area = document.getElementById('sched-condition-area');
  if (!area) return;
  const type = document.querySelector('.sched-type-btn.active')?.textContent?.toLowerCase() || 'daily';
  area.style.display = type === 'once' ? 'none' : 'block';
  const fields = document.getElementById('sched-cond-fields');
  if (fields) fields.style.display = document.getElementById('sched-cond-on')?.checked ? 'block' : 'none';
}

function _schedConditionBody(type) {
  if (type === 'once' || !document.getElementById('sched-cond-on')?.checked) return null;
  return {
    type: 'spend_leftover_weekly',
    lead_hours: parseFloat(document.getElementById('sched-cond-lead')?.value) || 12,
    ceiling_percent: parseFloat(document.getElementById('sched-cond-ceiling')?.value) || 80,
    engine: document.getElementById('sched-cond-engine')?.value || '',
  };
}

function renderSchedTypeFields(type, vals) {
  const container = document.getElementById('sched-type-fields');
  if (!container) return;
  const time = vals?.time || '09:00';
  const days = vals?.days || [1,2,3,4,5];
  const interval = vals?.interval_minutes || 60;
  const runAt = vals?.run_at || '';
  const cronExpr = vals?.cron_expr || '';

  // Show the host's local timezone abbreviation in form labels — schedule
  // times are always interpreted in local time (server uses datetime.now()
  // not utc).
  const tzAbbr = (() => {
    try {
      const m = new Date().toLocaleTimeString('en-US', { timeZoneName: 'short' }).match(/\b([A-Z]{2,5})$/);
      return m ? m[1] : 'local';
    } catch { return 'local'; }
  })();

  if (type === 'daily') {
    const dayLabels = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
    container.innerHTML = `
      <label>Time (${tzAbbr})</label>
      <input type="time" id="sched-time" value="${time}">
      <label>Days</label>
      <div class="sched-days">
        ${dayLabels.map((label, i) => {
          const dayNum = i + 1;
          return `<button class="sched-day-btn${days.includes(dayNum)?' active':''}" data-day="${dayNum}" onclick="this.classList.toggle('active')">${label}</button>`;
        }).join('')}
      </div>`;
  } else if (type === 'interval') {
    container.innerHTML = `
      <label>Interval (minutes)</label>
      <input type="number" id="sched-interval" value="${interval}" min="1" step="1">`;
  } else if (type === 'once') {
    container.innerHTML = `
      <label>Run At (${tzAbbr})</label>
      <input type="datetime-local" id="sched-runat" value="${runAt}">
      <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-weight:normal;margin-top:10px">
        <input type="checkbox" id="sched-delete-after" ${vals?.delete_after_run ? 'checked' : ''} style="margin:0;width:auto">
        <span style="font-weight:600">Delete after it runs</span>
        <span class="memory-hint" style="margin:0;font-weight:normal">(fire-and-forget &mdash; don't keep as a disabled entry)</span>
      </label>`;
  } else if (type === 'cron') {
    container.innerHTML = `
      <label>Cron Expression (${tzAbbr})</label>
      <input type="text" id="sched-cron" value="${esc(cronExpr)}" placeholder="*/15 * * * *" spellcheck="false" style="font-family:var(--mono)">
      <span class="memory-hint" style="margin:4px 0 0;font-size:10px">5 fields: minute hour day-of-month month day-of-week &mdash; e.g. <code>0 9 * * 1-5</code> = weekdays 9am ${tzAbbr}</span>`;
  }
}

async function saveSchedule() {
  const pid = document.getElementById('sched-project')?.value;
  const task = document.getElementById('sched-task')?.value?.trim();
  const roleEd = window.StewardRoleEditor;
  if (!pid || (!task && !(roleEd && roleEd.active()))) { alert('Project and task are required'); return; }

  const activeType = document.querySelector('.sched-type-btn.active')?.textContent?.toLowerCase() || 'daily';
  const description = (document.getElementById('sched-description')?.value || '').trim();
  const continueSession = !!document.getElementById('sched-continue')?.checked;
  const body = {
    project_id: pid,
    task,
    description,
    continue_session: continueSession,
    billing: document.getElementById('sched-billing')?.value || 'auto',
    schedule_type: activeType,
    // Always sent, empty included: '' is a real value here (inherit the
    // project default), so an absent key could never clear a pinned persona.
    character: document.getElementById('sched-agent')?.value || '',
    // Always sent: null is what clears a condition on edit.
    run_condition: _schedConditionBody(activeType),
  };

  if (activeType === 'daily') {
    body.time = document.getElementById('sched-time')?.value || '09:00';
    body.days = [...document.querySelectorAll('.sched-day-btn.active')].map(b => parseInt(b.dataset.day));
  } else if (activeType === 'interval') {
    body.interval_minutes = parseInt(document.getElementById('sched-interval')?.value) || 60;
  } else if (activeType === 'once') {
    const val = document.getElementById('sched-runat')?.value;
    if (val) body.run_at = new Date(val).toISOString();
    body.delete_after_run = !!document.getElementById('sched-delete-after')?.checked;
  } else if (activeType === 'cron') {
    const expr = document.getElementById('sched-cron')?.value?.trim();
    if (!expr || expr.split(/\s+/).length !== 5) { alert('Cron expression must have exactly 5 fields'); return; }
    body.cron_expr = expr;
  }

  // A steward role (or detaching one) is a human-only write: the role editor
  // adds the role fields and sends it through the passcode prompt.
  if (roleEd && roleEd.handles()) {
    await roleEd.save(body, schedulerEditId, { done: async () => {
      hideScheduleForm();
      await refreshScheduleList();
      refreshScheduleBanner();
      if (window.renderStewardRoles) window.renderStewardRoles();
    } });
    return;
  }

  try {
    const url = schedulerEditId ? `${API_BASE}/api/schedules/${schedulerEditId}` : `${API_BASE}/api/schedules`;
    const method = schedulerEditId ? 'PUT' : 'POST';
    const res = await fetch(url, { method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body) });
    if (!res.ok) { const d = await res.json(); alert(d.error || 'Failed'); return; }
    hideScheduleForm();
    await refreshScheduleList();
    refreshScheduleBanner();
  } catch(e) { alert('Failed to save: ' + e.message); }
}

async function toggleScheduleEnabled(id, enabled) {
  try {
    await fetch(`${API_BASE}/api/schedules/${id}`, {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ enabled })
    });
    await refreshScheduleList();
    if (window.refreshScheduleCalendar) await window.refreshScheduleCalendar({ keepWeek: true });
    refreshScheduleBanner();
  } catch(e) {}
}

async function editSchedule(id) {
  try {
    const res = await fetch(API_BASE + '/api/schedules');
    const schedules = await res.json();
    const sched = schedules.find(s => s.id === id);
    if (!sched) return;
    // A workflow-invoking schedule has no task box to edit here -- the
    // Workflow Builder's trigger card IS the authoring face for its cadence
    // (spec Q4: "one store, two views"). Editing it here would either show a
    // blank task form or let someone type a task that never runs.
    if (sched.workflow_id) {
      if (typeof window.openWorkflowBuilder === 'function') window.openWorkflowBuilder(sched.workflow_id);
      return;
    }
    showScheduleForm(sched);
  } catch(e) {}
}

async function deleteSchedule(id) {
  if (!confirm('Delete this schedule?')) return;
  try {
    await fetch(`${API_BASE}/api/schedules/${id}`, { method: 'DELETE' });
    await refreshScheduleList();
    refreshScheduleBanner();
  } catch(e) {}
}


// ── Interop: re-expose for inline/cross-module callers. All runtime-only
//    (resolve against window at event/call time); zero parse-time references.
//    `timeAgoShort` is deliberately NOT here — it STAYS INLINE (duplicate
//    top-level decl; the inline copy wins for the agent-console + schedule-
//    banner callers, and this module's own timeAgoShort(...) calls reach it
//    through the global object). `schedulerEditId` is module-private state
//    (zero outside refs). ──
window.openScheduler = openScheduler;            // sidebarNav / palette / schedule-banner row
window.formatScheduleTime = formatScheduleTime;  // schedule-banner Next-run line
window.loadScheduleRunsPage = loadScheduleRunsPage; // pagination onclick built by inline renderRunsPagination
// region-generated on*= handler targets:
window.showScheduleForm = showScheduleForm;
window.reloadSchedCharacters = reloadSchedCharacters;   // Project select onchange
window.hideScheduleForm = hideScheduleForm;
window.setSchedType = setSchedType;
window._schedSyncCondition = _schedSyncCondition;       // run-condition checkbox onchange
window.saveSchedule = saveSchedule;
window.toggleScheduleEnabled = toggleScheduleEnabled;
window.toggleScheduleRuns = toggleScheduleRuns;
window.editSchedule = editSchedule;
window.deleteSchedule = deleteSchedule;
window.runScheduleNow = runScheduleNow;
window.toggleSchedulerPause = toggleSchedulerPause; // pause-bar toggle (generated onclick)
window.refreshSchedulerPause = refreshSchedulerPause; // settings-pane mirror re-reads it
window.refreshScheduleList = refreshScheduleList;   // repaint when a project's accent changes
// Cross-module reads for schedule-calendar.js. `_schedPaused` and
// `scheduleDescription` are MODULE-scoped to this file: another ES module
// cannot see them as bare identifiers (unlike a classic-script top-level
// `let`, which lands in the shared global lexical scope). Bridge, or the
// calendar throws ReferenceError the moment it renders.
window.getSchedulerPaused = () => _schedPaused;
window._schedProjectColor = _schedProjectColor; // automation-suggestions cards reuse the row accent
window.scheduleDescription = scheduleDescription;
