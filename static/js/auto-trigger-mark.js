// "No person started this chat": the one table of automation trigger types, and
// the clock drawn in front of such a chat's title.
//
// `trigger_type` is what the server stamped when the chat was started. A chat a
// person typed ('manual') or one agent dispatched for another ('dispatch',
// hivemind workers) is not listed here and gets no mark. Backlog runs, position
// reviews and the other timed jobs arrive as 'schedule'; so does a steward
// cycle, which is told apart by its marker only to word the tooltip.
//
// `skipDefaultResume`: a new message must not continue this chat unless the
// person picks it (getDefaultResumeId, conversation.js). False for 'workflow'
// because that list never held it.
//
// ES-module cross-boundary rule: conversation.js and triggered-collapse.js
// reach this through window.

const AUTO_TRIGGER_ICON = '⏰';

const _AUTO = {
  'schedule':     { by: 'a schedule',       skipDefaultResume: true },
  'steward':      { by: 'the steward',      skipDefaultResume: true },
  'night-review': { by: 'the night review', skipDefaultResume: true },
  'workflow':     { by: 'a workflow',       skipDefaultResume: false },
};

const _entry = (t) => (Object.prototype.hasOwnProperty.call(_AUTO, t) ? _AUTO[t] : null);

function skipsDefaultResume(triggerType) {
  const e = _entry(triggerType || '');
  return !!(e && e.skipDefaultResume);
}

// `c` is a /conversations row (trigger_type) or an agentHistory entry
// (triggerType). A running chat whose row has no trigger yet reads the live
// status cache.
function _triggerOf(c) {
  const own = c.trigger_type || c.triggerType;
  if (own) return own;
  const live = typeof agentStatusCache !== 'undefined' && agentStatusCache[c.mc_session_id || c.sessionId || ''];
  return (live && live.triggerType) || '';
}

// → "Started by …" or '' when a person (or another agent) started the chat.
function autoStartedBy(c) {
  const e = c && _entry(_triggerOf(c));
  if (!e) return '';
  const steward = window._isStewardConvo && window._isStewardConvo(
    { steward: c.steward, first_user: c.first_user || c.task, label: c.label });
  return `Started by ${steward ? _AUTO.steward.by : e.by}`;
}

// The words come from the table above, so there is nothing to escape.
function autoTriggerMarkHTML(c) {
  const words = autoStartedBy(c);
  return words
    ? `<span class="auto-mark" role="img" aria-label="${words}" title="${words}">${AUTO_TRIGGER_ICON}</span>`
    : '';
}

window.AUTO_TRIGGER_ICON = AUTO_TRIGGER_ICON;
window.skipsDefaultResume = skipsDefaultResume;
window.autoStartedBy = autoStartedBy;
window.autoTriggerMarkHTML = autoTriggerMarkHTML;
