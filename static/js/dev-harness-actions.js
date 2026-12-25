// Developer harness panel (DH-M6): the requests that change something or start a job.
//
// Each takes the `session` of the panel that was open when the person pressed the
// button. After every await it checks session.alive(): an answer for a project
// that is no longer on screen is dropped, never painted.

import { parseCommands, isDirty, sourcesDigest } from './dev-harness-model.js';

export const api = (pid, tail) =>
  `${API_BASE}/api/project/${encodeURIComponent(pid)}/dev-harness${tail}`;

export async function request(url, body) {
  const res = await fetch(url, body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(plainError(res.status, data));
  return data;
}

const ERRORS = {
  tool_unavailable: 'A check program in the commands was not found on this computer.',
  invalid_native_plan: 'The check commands were refused. Compare them with the format in the User Guide.',
  coverage_required_unmeasurable: 'A coverage check cannot be Required yet. Mark it "warning".',
  landing_busy: 'A merge is running in this project. Try again when it finishes.',
  invalid_run_request: 'The run was refused. Reload the panel and try again.',
};

function plainError(status, data) {
  const code = data && (data.error || data.code);
  if (status === 409 && !ERRORS[code]) return 'This changed since you opened it. Reload and try again.';
  return ERRORS[code] || (data && data.message) || code || `Request failed (${status}).`;
}

// What Activate would send. Building it may ask the server to inspect the
// commands, which runs nothing and approves nothing.
export async function prepare(session) {
  const state = session.state;
  const o = state.overview;
  const mode = state.mode;
  if (mode === 'enforce' && o.mode === 'enforce' && !o.drift && !isDirty(o, state.draft)) {
    throw new Error('It is already on with exactly this setup. There is nothing to change.');
  }
  if (mode === 'enforce' && (isDirty(o, state.draft) || !o.evidence_id)) {
    throw new Error(o.evidence_id
      ? 'Save your changes in Preview and run the checks again before Enforce.'
      : 'Enforce needs a passing check run of the saved setup first.');
  }
  let draft = null;
  let digest = null;
  let commands = [];
  const unchanged = o.revision && !o.drift && !isDirty(o, state.draft);
  if (unchanged) {
    draft = {
      profile: o.policy.profile, practices: o.policy.practices,
      digests: o.policy.digests, native_checks: o.policy.native_checks,
    };
    digest = o.native_plan_digest;
    commands = o.commands ? o.commands.steps.map((s) => s.launcher.concat(s.command_args || [])) : [];
  } else {
    const digests = {};
    const sources = sourcesDigest(o);
    if (sources) digests.sources = sources;
    draft = {
      profile: state.draft.profile, practices: state.draft.practices, digests, native_checks: {},
    };
    // Switching off must work even when an approved tool has since changed.
    const parsed = mode === 'off' && o.drift ? null : parseCommands(state.draft.commandsText);
    if (parsed) {
      const plan = await request(api(session.pid, '/native-plan'), {
        expected_revision: o.revision,
        draft: { ...draft, native_checks: parsed.native_checks },
        steps: parsed.steps, groups: parsed.groups,
      });
      draft = {
        profile: plan.policy.profile, practices: plan.policy.practices,
        digests: plan.policy.digests, native_checks: plan.policy.native_checks,
      };
      digest = plan.native_plan_digest;
      commands = plan.commands;
    }
  }
  const review = await request(api(session.pid, '/review'),
    { draft, mode, native_plan_digest: digest });
  return { draft, mode, digest, commands, review, evidence: o.evidence_id, ack: false };
}

// The only path to a changed state, and it goes through the passcode prompt.
export async function activate(session, pending) {
  const out = await humanProofFetch(api(session.pid, '/activate'), {
    method: 'POST',
    body: JSON.stringify({
      expected_revision: pending.review.revision, draft: pending.draft, mode: pending.mode,
      evidence_id: pending.mode === 'enforce' ? pending.evidence : null,
      acknowledged_losses: pending.review.protection_losses,
      native_plan_digest: pending.digest,
      acknowledged_native_losses: pending.review.native_losses,
    }),
  }, {
    title: `Activate: ${pending.mode}`,
    description: 'Enter your dashboard passcode. Only a person can change what this project enforces.',
  });
  if (out === null) return null;
  if (!out.ok) throw new Error(plainError(out.status, out.body));
  return out.body;
}

export async function startRun(session) {
  const o = session.state.overview;
  return request(api(session.pid, '/preview'), {
    session_id: session.state.chat, expected_revision: o.revision,
    native_plan_digest: o.native_plan_digest,
    purpose: o.mode === 'preview' ? 'activation_measurement' : 'observation',
  });
}

// Uses the existing Git import for staging, then asks for the plan.
export async function fetchPlan(session) {
  const source = session.state.overview.guidance.selected[0];
  const out = await humanProofFetch(API_BASE + '/api/skills/import/git', {
    method: 'POST',
    body: JSON.stringify({ url: source.origin, ref: source.pin, scope: 'global', auto_install: false }),
  }, {
    title: 'Download guidance',
    description: 'Enter your dashboard passcode to download the pinned source. Nothing is installed yet.',
  });
  if (out === null) return null;
  if (!out.ok || !out.body.staging_id) throw new Error(plainError(out.status, out.body));
  if (!session.alive()) return null;
  const draft = session.state.draft;
  return request(api(session.pid, '/install-plan'), {
    draft: { profile: draft.profile, practices: draft.practices },
    staging_id: out.body.staging_id,
  });
}

export async function install(session) {
  const out = await humanProofFetch(api(session.pid, '/install'), {
    method: 'POST',
    body: JSON.stringify({
      plan_digest: session.state.install.plan_digest, session_id: session.state.chat,
    }),
  }, { title: 'Install guidance', description: 'Enter your dashboard passcode to install the plan shown.' });
  if (out === null) return null;
  if (!out.ok) throw new Error(plainError(out.status, out.body));
  return out.body;
}
