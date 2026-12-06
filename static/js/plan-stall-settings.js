// Plan stall guard (MC-1174, mc/plan_record.py): one toggle, own file so the
// Settings drill stays a list of renderers, not a pile of row bodies.
function render(cfg, {toggle}) {
  return `<div class="settings-section" id="plan-stall-section">
    <div class="settings-section-title">Plan stall guard</div>
    <div class="settings-row"><div><div class="settings-label">Re-prompt an agent that stalls on its own plan</div>
    <div class="settings-hint">When an agent keeps a plan record, ends a turn with steps still pending and nothing running, it gets a follow-up turn asking it to dispatch the next step or say why it is blocked. Stops after two checks with no change to the plan. Does nothing for an agent that never writes a plan.</div></div>
    ${toggle('plan_stall_guard_enabled', cfg.plan_stall_guard_enabled !== false)}</div>
  </div>`;
}

window.PlanStallSettings = {render};
