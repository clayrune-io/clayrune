const sourceText = new Map([
  ['override', 'Uses a configured override for this chat.'],
  ['computed', 'Calculated from this chat’s starting size and estimated context growth.'],
  ['base', 'Uses the base setting when no override or calculated limit applies.'],
]);
const guardText = new Map([
  ['window_cap', 'Capped to fit the model’s context window.'],
  ['price_step', 'Capped at the model’s higher pricing threshold.'],
  ['fresh_floor', 'Adjusted to leave room above the chat’s starting size.'],
]);

function formatContextCount(tokens) {
  if (tokens >= 1_000_000) return (tokens / 1_000_000).toFixed(1) + 'M';
  if (tokens >= 1_000) return Math.round(tokens / 1000) + 'k';
  return String(tokens);
}

function contextMeterFields(payload) {
  return {
    contextTokens: Number.isFinite(payload.context_tokens) ? payload.context_tokens : null,
    contextWindow: Number.isFinite(payload.context_window) ? payload.context_window : null,
    contextRolloverLimit: Number.isFinite(payload.context_rollover_limit) ? payload.context_rollover_limit : null,
    contextRolloverSource: payload.context_rollover_source ?? null,
    contextRolloverGuard: payload.context_rollover_guard ?? null,
  };
}

function contextCounterHTML(session, alwaysShow) {
  const tokens = session?.contextTokens;
  if (!Number.isFinite(tokens)) {
    return alwaysShow
      ? '<span class="ctx-counter" title="Context size not yet reported for this session">&mdash;</span>'
      : '';
  }

  const limit = session.contextRolloverLimit;
  const reading = `Context size is ${tokens.toLocaleString()} tokens.`;
  if (!Number.isFinite(limit) || limit <= 0) {
    const status = limit === 0 ? 'Token-based rollover is off.' : 'Rollover limit unavailable.';
    return `<span class="ctx-counter" title="${reading} ${status}">${formatContextCount(tokens)}</span>`;
  }

  const ratio = tokens / limit;
  const color = ratio >= 1 ? ' ctx-hot' : ratio >= 0.8 ? ' ctx-warn' : '';
  const tooltip = [reading, `Rollover limit is ${limit.toLocaleString()} tokens.`,
    sourceText.get(session.contextRolloverSource), guardText.get(session.contextRolloverGuard)]
    .filter(Boolean).join(' ');
  return `<span class="ctx-counter${color}" title="${tooltip}">${formatContextCount(tokens)} / ${formatContextCount(limit)}</span>`;
}

window.contextCounterHTML = contextCounterHTML;
window.contextMeterFields = contextMeterFields;
