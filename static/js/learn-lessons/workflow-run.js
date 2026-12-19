// ── Learn lesson: Run a workflow (workflow-run-v1) ───────────────────────────
// docs/LEARN_CURRICULUM.md row 11. The second Workflows lesson: build a two-step
// workflow, run it, read what a step produced, answer an approval, and put it on
// a schedule. One lesson, one file (contract: registry.js). Its runs and its
// schedule come from learn-practice-workflow-run.js; nothing reaches a server.
//
// Today's real path, and what the copy claims:
//   - a line only sets the order; text moves to a later agent step only where
//     its prompt carries {{steps.X.output}}, which "+ Insert a result" writes
//     (workflow-builder.js _wfInsertOptions; mc/workflows.py render_template)
//   - the approval panel shows what the step before it produced without any
//     slot (workflow-run-panel.js _approvalHTML)
//   - a branch out of an approval gate is taken only when its name matches the
//     answer; the other is skipped, and with nothing wired the run just ends
//     (mc/workflows.py _edge_state, _propagate_skips)
//   - Save, answering and Cancel ask for the dashboard passcode; Run now does
//     not ask (workflow_routes.py run_workflow, workflow_human_gate.py)
//   - a real agent step is a real chat in its project and uses the allowance
//     (mc/workflows.py _dispatch_step); one live run per workflow
//     (start_run); a scheduled time that finds one live is skipped
//     (scheduler_routes.py _scheduler_loop)
//   - a waiting gate emails the operator if mail is set up
//     (mc/workflows.py _notify_approval_waiting)
//
// Evidence: the builder's definition and the practice store. Never a click.

import { inPane } from './in-pane.js';
import { wfDef, surfaceFront, openSurface } from './workflows.js';

export const WORKFLOW_RUN_ID = 'workflow-run-v1';

const LIVE = ['running', 'waiting'];
const APPROVAL_NOTICE = 'That row is your answer. Open the other one to read what the agent wrote.';

let _used = false;

const _modal = (id) => (typeof openModals !== 'undefined' ? openModals.get(id) : null);
const _wf = () => { const m = window._wfLearn && window._wfLearn.state(); return m ? m.wf : null; };

// ── What the definition holds ────────────────────────────────────────────────
const _nodes = (def) => (def && def.nodes) || [];
const _agents = (def) => _nodes(def).filter((n) => n.type === 'agent');
const _written = (def) => _agents(def).find((n) => String(n.prompt || '').trim() && n.project_id) || null;
const _gates = (def) => _nodes(def).filter((n) => n.type === 'approval');

// Does some chain of lines lead from `from` to `to`?
function _reaches(def, from, to) {
  const seen = new Set(), queue = [from];
  while (queue.length) {
    const at = queue.shift();
    for (const e of (def.edges || [])) {
      if (e.from !== at || seen.has(e.to)) continue;
      if (e.to === to) return true;
      seen.add(e.to);
      queue.push(e.to);
    }
  }
  return false;
}

// {agent, gate} for a definition with an approval gate after a written agent step.
function _pair(def) {
  for (const gate of _gates(def)) {
    const agent = _agents(def).find((a) => String(a.prompt || '').trim() && a.project_id && _reaches(def, a.name, gate.name));
    if (agent) return { agent, gate };
  }
  return null;
}

// The newest saved practice workflow with that shape.
function _saved({ S, P }) {
  return P.workflows(S.runId).filter((w) => _pair(w))
    .sort((a, b) => b.seq - a.seq)[0] || null;
}

const _runs = (ctx) => {
  const wf = _saved(ctx);
  return wf ? ctx.P.workflowRun.runs(ctx.S.runId).filter((r) => r.workflow_id === wf.id) : [];
};
// The approval steps of a run that have been answered.
const _answers = (run) => (run.definition.nodes || []).filter((n) => n.type === 'approval')
  .map((n) => run.steps[n.name]).filter((s) => s && s.status === 'completed' && s.chosen_when);
const _answered = (ctx) => _runs(ctx).slice().reverse().find((r) => _answers(r).length) || null;
const _finished = (ctx) => _runs(ctx).slice().reverse()
  .find((r) => !LIVE.includes(r.status) && _answers(r).length) || null;

const _schedule = (ctx, wf) => wf && ctx.P.workflowRun.schedules(ctx.S.runId)
  .find((s) => s.workflow_id === wf.id && s.enabled !== false) || null;

// ── Targets ──────────────────────────────────────────────────────────────────
const _nodeEl = (dom, name) => dom.q(`#wfb-canvas-viewport .wfb-node[data-name="${CSS.escape(name)}"]`);

function _resolveAdd({ at, dom, def }) {
  const pop = dom.q('#wfb-port-popover');
  if (!_agents(def).length) {
    if (pop) return at(dom.q('.wfb-popover-person', pop), pop);
    if (dom.q('#wfb-inspector.wfb-inspector-open')) return at(dom.q('.wfb-inspector-close'));
    return at(dom.q('.wfb-trigger-box .wfb-port-plus'));
  }
  const agent = _written(def) || _agents(def)[0];
  const box = dom.q('#wfb-inspector.wfb-inspector-open');
  const prompt = box && dom.q('.wfb-prompt', box);
  if (prompt) return at(prompt.value.trim() ? dom.q('.wfb-inspector-close', box) : prompt, box);
  if (box) return at(dom.q('.wfb-inspector-close', box), box);
  const card = _nodeEl(dom, agent.name);
  return at(card && card.querySelector('.wfb-node-head'));
}

function _resolveGate({ at, dom, def }) {
  if (dom.q('#wfb-inspector.wfb-inspector-open')) return at(dom.q('.wfb-inspector-close'));
  const pop = dom.q('#wfb-port-popover');
  if (pop) return at(dom.q('.wfb-popover-row[onclick*="approval"]', pop), pop);
  const agent = _written(def);
  const from = agent && _nodeEl(dom, agent.name);
  if (!from) return { error: 'missing' };
  const gate = _gates(def).find((g) => !(def.edges || []).some((e) => e.to === g.name));
  const to = gate && _nodeEl(dom, gate.name);
  const port = from.querySelector('.wfb-port-out');
  if (to && port) return { el: port, cue: port, dest: to.querySelector('.wfb-port-in') || to, instant: true, direct: true };
  return at(from.querySelector('.wfb-port-plus'));
}

function _resolveSave({ at, dom }) {
  if (dom.q('#wfb-inspector.wfb-inspector-open')) return at(dom.q('.wfb-inspector-close'));
  const name = dom.q('#wfb-name');
  return at(name && !name.value.trim() ? name : dom.q('.wfb-toolbar .btn-sched-save'));
}

function _resolveRun({ at, dom }) {
  if (dom.q('#wfb-inspector.wfb-inspector-open')) return at(dom.q('.wfb-inspector-close'));
  return at(dom.q('.wfb-toolbar button[onclick="_wfRunNow()"]'));
}

// The run strip while a step is working: something to watch, not to press.
function _waiting(dom) {
  const strip = dom.q('#wfb-live-run-slot .wfb-live-run');
  return strip ? { el: strip, direct: true, still: true } : { error: 'missing' };
}

function _resolveAnswer({ S, dom, key }) {
  const box = dom.q('#wfb-live-run-slot .wfrp-approval');
  if (!box) return _waiting(dom);
  const options = box.querySelector('.wfrp-options');
  return options ? { ...inPane(options, key), around: box, keep: box, direct: true } : { error: 'missing' };
}

function _resolveOpen(ctx) {
  const { dom, key } = ctx;
  if (dom.q('#wfb-inspector.wfb-inspector-open')) {
    const close = dom.q('.wfb-inspector-close');
    return close ? { el: close, cue: close, direct: true } : { error: 'missing' };
  }
  const run = _finished(ctx);
  const box = dom.q('#wfb-live-run-slot .wfrp-last');
  if (!box || !run) return _waiting(dom);
  const agent = (run.definition.nodes || []).find((n) => n.type === 'agent');
  const row = agent && dom.q(`summary[data-wfrp-key="${CSS.escape(`${run.id}:step:${agent.name}:sum`)}"]`, box);
  return row ? { ...inPane(row, key), around: box, keep: box, direct: true } : { error: 'missing' };
}

function _resolveSchedule({ at, dom, def, key }) {
  if (dom.q('#wfb-inspector.wfb-inspector-open')) return at(dom.q('.wfb-inspector-close'));
  const save = dom.q('.wfb-toolbar .btn-sched-save');
  const pop = dom.q('#wfb-trigger-popover');
  const scheduled = def.trigger && def.trigger.type === 'schedule';
  if (pop && !scheduled) return at(dom.q('input[type="checkbox"]', pop), pop);
  // Update is in the toolbar, above the Trigger: on a phone it has usually
  // scrolled out of the window by now.
  if (scheduled && save) {
    const target = { ...inPane(save, key), direct: true };
    // Not `keep: pop`: on a phone that docks the card at the top, on Update.
    return pop ? { ...target, around: pop } : target;
  }
  return at(dom.q('.wfb-trigger-box .wfb-trigger-box-head'));
}

const RESOLVE = {
  add: _resolveAdd, gate: _resolveGate, save: _resolveSave, run: _resolveRun,
  answer: _resolveAnswer, open: _resolveOpen, schedule: _resolveSchedule,
};

function resolveStep(ctx) {
  const { S, P, step: st, dom } = ctx;
  if (!_modal(P.PID)) return { error: 'missing' };
  const def = wfDef(P);
  if (!def) {
    const btn = dom.only(`#wfb-clayrune-section-${P.PID} .wfb-tab-new`);
    return btn && !btn.dup ? { el: btn, cue: btn, direct: true } : { error: 'missing' };
  }
  const at = (el, around) => (el ? { el, cue: el, around, direct: true } : { error: 'missing' });
  return RESOLVE[st.id]({ ...ctx, at, def, key: S.runId + ':' + st.id });
}

// ── Preparation ──────────────────────────────────────────────────────────────
// Navigation and fixtures only. After a reload the canvas is gone, so the saved
// practice workflow is opened again; before one is saved, a blank canvas.
async function prepare(ctx) {
  const { P, step: st } = ctx;
  if (window._wfLearn) window._wfLearn.park(P.PID);
  if (!_used) {
    _used = true;
    // A canvas left by another practice lesson is not this one's.
    if (_modal(P.PID)) closeModalById(P.PID);
    if (window._wfLearn) window._wfLearn.discard(P.PID);
  }
  P.workflowRun.arm();
  // The step card's project list and the floor's bench must be practice ones.
  if (typeof window.fetchProjects === 'function') await window.fetchProjects();
  await openSurface(ctx);
  const saved = _saved(ctx);
  if (typeof window.openWorkflowBuilder !== 'function') return;
  if (!wfDef(P)) {
    if (saved) await window.openWorkflowBuilder(saved.id, P.PID);
    else if (st.id !== 'add') await window.openWorkflowBuilder(null, P.PID, 'a new workflow');
  }
}

// Which earlier step a step needs finished, when what it depends on is gone.
function prereqRewind(ctx) {
  const { P, step: st } = ctx;
  const id = st.id, def = wfDef(P);
  if (id === 'add') return -1;
  if (id === 'gate') return def && _written(def) ? -1 : 0;
  if (id === 'save') {
    if (!def || !_written(def)) return 0;
    return _pair(def) ? -1 : 1;
  }
  if (!_saved(ctx)) return def && _written(def) ? (_pair(def) ? 2 : 1) : 0;
  if (id === 'run' || id === 'schedule') return -1;
  if (id === 'answer') return _runs(ctx).some((r) => LIVE.includes(r.status) || _answers(r).length) ? -1 : 3;
  if (_finished(ctx)) return -1;
  return _runs(ctx).some((r) => LIVE.includes(r.status)) ? -1 : 3;
}

// ── Evidence ─────────────────────────────────────────────────────────────────
function verify(ctx) {
  const { S, P, step: st } = ctx;
  const done = (evidence) => ({ ok: true, evidence: { ...evidence, run: S.runId } });
  const def = wfDef(P), model = _wf();

  if (st.id === 'add') {
    const agent = def && _written(def);
    // Read once the panel is closed: typing reaches the definition then.
    return agent && !model.inspectorOpen ? done({ step: agent.name }) : null;
  }
  if (st.id === 'gate') {
    const pair = def && _pair(def);
    return pair ? done({ step: pair.gate.name }) : null;
  }
  if (st.id === 'save') {
    const wf = _saved(ctx);
    return wf && Date.parse(wf.saved_at) >= S.stepStartedMs - 1 ? done({ workflow: wf.id }) : null;
  }
  if (st.id === 'run') {
    const run = _runs(ctx).find((r) => LIVE.includes(r.status) || _answers(r).length);
    return run ? done({ workflowRun: run.id }) : null;
  }
  if (st.id === 'answer') {
    const run = _answered(ctx);
    return run ? done({ workflowRun: run.id, answer: _answers(run)[0].chosen_when }) : null;
  }
  if (st.id === 'open') {
    const run = _finished(ctx);
    const agent = run && (run.definition.nodes || []).find((n) => n.type === 'agent');
    const open = model && model.runUi && model.runUi.open;
    return agent && open && open[`${run.id}:step:${agent.name}`] ? done({ opened: agent.name }) : null;
  }
  const wf = _saved(ctx);
  const sched = wf && wf.trigger && wf.trigger.type === 'schedule' && _schedule(ctx, wf);
  return sched ? done({ schedule: sched.id }) : null;
}

// ── Explicit controls, for gestures and rows a keyboard cannot reach ─────────
// Each presses the same real controls the pointer would.
function fallback(ctx) {
  const { P, step: st, dom } = ctx;
  const def = wfDef(P);
  if (!def) {
    // The canvas is closed, or still opening: the button must not do nothing.
    const btn = dom.only(`#wfb-clayrune-section-${P.PID} .wfb-tab-new`);
    if (btn && !btn.dup) btn.click();
    return;
  }
  if (st.id === 'add') {
    if (_agents(def).length) { window._wfOpenInspector(_agents(def)[0].name); return; }
    let person = dom.q('#wfb-port-popover .wfb-popover-person');
    if (!person) {
      const plus = dom.q('.wfb-trigger-box .wfb-port-plus');
      if (plus) plus.click();
      person = dom.q('#wfb-port-popover .wfb-popover-person');
    }
    if (person) person.click();
  } else if (st.id === 'gate') {
    const agent = _written(def), card = agent && _nodeEl(dom, agent.name);
    const plus = card && card.querySelector('.wfb-port-plus');
    if (!plus || _pair(def)) return;
    if (!dom.q('#wfb-port-popover')) plus.click();
    const row = dom.q('#wfb-port-popover .wfb-popover-row[onclick*="approval"]');
    if (row) row.click();
  } else if (st.id === 'schedule') {
    const box = dom.q('.wfb-trigger-box');
    if (box && !dom.q('#wfb-trigger-popover')) window._wfOpenTriggerPopover(box);
  }
}

// A tip when the wrong row is open on the reading step.
function watchTick(ctx) {
  const { S, step: st, renderBubble } = ctx;
  let notice = '';
  if (st.id === 'open') {
    const run = _finished(ctx), model = _wf();
    const open = (model && model.runUi && model.runUi.open) || {};
    const gate = run && (run.definition.nodes || []).find((n) => n.type === 'approval');
    if (gate && open[`${run.id}:step:${gate.name}`]) notice = APPROVAL_NOTICE;
  }
  if (notice) {
    S.own = notice;
    if (S.notice !== notice) { S.notice = notice; renderBubble(true); }
  } else if (S.own === APPROVAL_NOTICE && S.notice === S.own) {
    S.own = ''; S.notice = ''; renderBubble(true);
  }
}

function cleanup({ P }) {
  if (!_used) return;
  _used = false;
  for (const id of ['wfb-port-popover', 'wfb-trigger-popover']) {
    const el = document.getElementById(id);
    if (el) el.remove();
  }
  if (window._wfLearn) { window._wfLearn.discard(P.PID); window._wfLearn.unpark(); }
}

// What the recorded answer did, said after it is given.
function _answerAck() {
  const P = window.LearnPractice;
  const runs = P ? P.workflowRun.runs() : [];
  const last = runs.slice().reverse().find((r) => _answers(r).length);
  const choice = last ? _answers(last)[0].chosen_when : '';
  if (!choice) return 'Your answer is saved.';
  const gates = last.definition.nodes.filter((n) => n.type === 'approval').map((n) => n.name);
  const ends = !(last.definition.edges || []).some((e) => gates.includes(e.from));
  return `You chose “${choice}”. Only a line from “${choice}” runs next; steps behind the other answers are `
    + `skipped. ${ends ? 'Nothing comes after the gate here, so the run ends. ' : ''}What the agent already did stays done.`;
}

export const workflowRunLesson = {
  id: WORKFLOW_RUN_ID, version: 1,
  title: 'Run a workflow',
  subtitle: 'Run it, read the results, answer an approval, and put it on a schedule.',
  meta: '7 actions · Practice only',
  chip: 'Start running practice',
  offer: 'Build a small workflow, run it, approve or reject, and put it on a timer. All in practice. Want to try?',
  done: 'A workflow runs your steps in order and stops at each approval gate until you answer. '
    + 'The last run on the canvas shows what every step produced. '
    + 'On a real project each agent step uses your allowance, and saving or answering asks for your passcode. '
    + 'A saved schedule is also listed in the Scheduler, and this practice one will never run for real.',
  backLabel: 'Back to canvas', returnLabel: 'Return to canvas', surfaceKey: 'wfrun',
  leftMsg: 'You left the canvas. Your progress is saved.',
  rewindMsg: 'That part of the practice is gone, so let’s do it again. Only practice state resets.',
  steps: [
    {
      id: 'add', short: 'Add an agent step',
      get copy() {
        return 'A workflow is a list of jobs that run in order. Press + New Workflow, then + on the Trigger, '
          + 'and pick Guide. In the box that opens, write what it should do, then close it with ✕.';
      },
      ack: 'That is one job. The project on the step is where its chat appears, and it uses your allowance.',
      nudge: true, needsSurface: true, fallback: { label: 'Add the step for me' },
    },
    {
      id: 'gate', short: 'Add an approval gate',
      copy: 'Press + on your step and pick Approval gate. The line means: wait for the step before, then go on. '
        + 'A line does not copy text into a later step. For that, use “+ Insert a result” in its prompt.',
      ack: 'The run will stop at this gate until you answer. Its two ways out are approve and reject.',
      nudge: true, needsSurface: true, fallback: { label: 'Add the gate for me' },
    },
    {
      id: 'save', short: 'Save it',
      copy: 'Name it, then press Create. A real save asks for your dashboard passcode. Saving does not run it.',
      ack: 'Saved. Now you can run it.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'run', short: 'Run it now',
      copy: 'Press Run now. It starts at once, with no second question. Only one run of a workflow can be live.',
      ack: 'It is running. The strip above the canvas says which step it is on.',
      nudge: true, needsSurface: true,
    },
    {
      id: 'answer', short: 'Read it and answer',
      copy: 'Wait a few seconds. The panel then shows what your step produced, in practice text. '
        + 'Read it and press approve or reject. A real one also emails you if mail is set up.',
      get ack() { return _answerAck(); },
      needsSurface: true,
    },
    {
      id: 'open', short: 'Read a step result',
      copy: 'The run is over and the Last run list shows every step. Press your agent step to read what it wrote.',
      ack: 'That is where results are kept. The agent’s own chat is in its project too.',
      needsSurface: true,
    },
    {
      id: 'schedule', short: 'Put it on a schedule',
      copy: 'Press Trigger, tick “Run on a schedule”, choose when, then press Update. '
        + 'While Clayrune is running it starts by itself and still waits at the gate. '
        + 'If a run is still waiting at the next time, that time is skipped.',
      ack: '',
      nudge: true, needsSurface: true, fallback: { label: 'Open the trigger for me' },
    },
  ],
  surfaceFront, openSurface, resolveStep, prepare, prereqRewind, verify, watchTick, fallback, cleanup,
};
