// Developer harness panel (DH-M6): what the saved state means. No DOM, no network.
//
// The server owns every rule. This module only turns one `overview` answer into
// an editable draft and one next step. A wrong guess here costs a refusal from
// the server, never a gate that opens.

const INPUT_FIELDS = ['id', 'recipe_id', 'launcher', 'targets', 'configs', 'tool_roots',
  'command_args', 'coverage', 'timeout_seconds'];

export const MODE_WORDS = {
  off: 'Off', preview: 'Preview (blocks nothing)', enforce: 'Enforce (failing changes are held)',
};

const clone = (v) => JSON.parse(JSON.stringify(v));

export function commandsText(overview) {
  const c = overview.commands;
  if (!c) return '';
  const steps = c.steps.map((step) => Object.fromEntries(INPUT_FIELDS.map((k) => [k, step[k]])));
  return JSON.stringify({ native_checks: c.native_checks, steps, groups: c.groups }, null, 2);
}

export function makeDraft(overview) {
  return {
    profile: overview.policy.profile,
    practices: clone(overview.policy.practices),
    commandsText: commandsText(overview),
  };
}

export function profileDraft(catalogue, profile, draft) {
  const practices = clone(catalogue.profiles[profile].practices);
  for (const [id, selection] of Object.entries(practices)) {
    selection.caps = (draft.practices[id] && draft.practices[id].caps) || {};
  }
  return { ...draft, profile, practices };
}

// Returns null when nothing is entered. Throws a plain sentence when unreadable.
export function parseCommands(text) {
  if (!String(text || '').trim()) return null;
  let value;
  try { value = JSON.parse(text); } catch (_) {
    throw new Error('The check commands are not readable. They must be JSON; see the User Guide.');
  }
  const shaped = value && typeof value === 'object' && !Array.isArray(value)
    && value.native_checks && typeof value.native_checks === 'object'
    && Array.isArray(value.steps) && Array.isArray(value.groups);
  if (!shaped) throw new Error('The check commands need three parts: native_checks, steps and groups.');
  return value;
}

// The record of the guidance on disk. The saved one stays until a newer one is verified.
export function sourcesDigest(overview) {
  return (overview.guidance && overview.guidance.installed_digest)
    || overview.policy.digests.sources || null;
}

export function isDirty(overview, draft) {
  if (!overview.revision) return true;
  const saved = makeDraft(overview);
  return JSON.stringify(saved) !== JSON.stringify(draft)
    || sourcesDigest(overview) !== (overview.policy.digests.sources || null);
}

// A required practice can only be enforced when both of its checks are delivered.
export function cannotEnforce(catalogue, practices) {
  return Object.keys(practices).filter((id) => {
    const s = practices[id];
    const d = catalogue.practices[id].delivered_coverage;
    return s.enabled && s.severity === 'required'
      && !(d.deterministic === 'native_command' && d.reviewer === 'independent_verdict');
  });
}

function hasRequiredCommand(draft) {
  try {
    const value = parseCommands(draft.commandsText);
    return !!value && Object.values(value.native_checks)
      .some((c) => c && c.enabled && c.severity === 'required');
  } catch (_) { return false; }
}

const step = (code, section, text) => ({ code, section, text });

export function nextStep(overview, catalogue, draft) {
  const pre = overview.prerequisites;
  if (!pre.folder) {
    return step('folder', null, 'Give this project a code folder (project menu, Edit Profile), then open this panel again.');
  }
  if (!pre.git) {
    return step('git', null, 'Make the code folder a git repository (run "git init" there and commit once). Without git, changes cannot be compared or held.');
  }
  if (!overview.revision) {
    return step('start', 'setup', 'Pick a profile below, choose Preview and press Activate. Preview blocks nothing.');
  }
  if (overview.drift) {
    return step('drift', 'commands', 'An approved check, config file or tool has changed. Press Activate to check the commands and approve them again.');
  }
  if (overview.mode === 'off') {
    return step('off', 'setup', 'It is switched off. To try it without blocking anything, choose Preview and press Activate.');
  }
  if (overview.mode === 'enforce') {
    return step('on', 'runs', 'It is on. A change that fails a required check is held. Recent results are below.');
  }
  if (overview.guidance && overview.guidance.selected.length && !overview.guidance.installed_digest) {
    return step('guidance', 'guidance', 'Install the written guidance your agents will follow.');
  }
  if (cannotEnforce(catalogue, draft.practices).length) {
    return step('narrow', 'setup', 'Some practices are marked Required but cannot be enforced yet. Set them to Warning, then press Activate.');
  }
  if (!hasRequiredCommand(draft)) {
    return step('commands', 'commands', 'Tell it which check commands to run, with at least one marked required, then press Activate.');
  }
  if (isDirty(overview, draft)) {
    return step('save', 'setup', 'You have changes that are not saved. Press Activate to save them in Preview.');
  }
  if (!overview.evidence_id) {
    if (!overview.chats.length) {
      return step('chat', 'runs', 'Open a chat in this project (send any message), so the check run has somewhere to report.');
    }
    const last = overview.runs.find((r) => r.revision === overview.revision);
    return step('measure', 'runs', last && last.status !== 'pending' && last.status !== 'pass'
      ? 'The last run did not pass. Fix what it names, then run the checks again.'
      : 'Run the checks once. A passing run is needed before Enforce.');
  }
  return step('ready', 'setup', 'Everything needed is in place. Choose Enforce and press Activate.');
}
