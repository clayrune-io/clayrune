// Agent attribution and proposal actions for backlog items. The server supplies
// `proposed_by` for agent adds. Pending proposals show Accept / Dismiss, which
// call the human-only dashboard routes (mc/blueprints/backlog_proposal_routes.py).
//
// One module for both surfaces (the project Backlog tab in render-core.js and
// the cross-project list in cross-backlog.js) so the chip, the buttons and the
// sort rule cannot drift apart. Everything is read at render/click time off
// `window.backlogProposals`; no parse-time reference to it exists elsewhere.

const PROPOSED = 'proposed';

function isProposed(item) {
  return !!item && item.status === PROPOSED;
}

// 1 for a proposal, 0 otherwise. Used AFTER the existing keys (rank, priority)
// so a proposal sorts below accepted items of the same standing.
function proposedSortKey(item) {
  return isProposed(item) ? 1 : 0;
}

function agentItemMetaHTML(projectId, item) {
  const by = item.proposed_by || {};
  const name = String(by.agent_name || '').trim();
  if (!isProposed(item)) {
    return by.kind === 'agent'
      ? `<span class="backlog-source" data-backlog-added-by>Added by ${esc(name || 'an agent')}</span>`
      : '';
  }
  const how = by.attended === false ? ' (unattended run)' : '';
  const title = `Proposed by an agent${name ? ` (${name})` : ''}${how}. Awaiting acceptance.`;
  const pid = window.jsAttr(projectId);
  const iid = esc(item.id);
  return `<span class="proposal-chip" data-proposal-chip title="${esc(title)}">Agent proposed${name ? `<span class="proposal-chip-name"> · ${esc(name)}</span>` : ''}</span>`
    + `<button class="proposal-btn proposal-accept" data-proposal-accept type="button" onclick="decideProposal(event,'${pid}','${iid}','accept')" title="Accept: it becomes an ordinary open item">Accept</button>`
    + `<button class="proposal-btn proposal-dismiss" data-proposal-dismiss type="button" onclick="decideProposal(event,'${pid}','${iid}','dismiss')" title="Dismiss: closes it as dismissed (nothing is deleted)">Dismiss</button>`;
}

async function decideProposal(e, projectId, itemId, verb) {
  if (e) { e.stopPropagation(); if (e.preventDefault) e.preventDefault(); }
  if (verb !== 'accept' && verb !== 'dismiss') return;
  let res, err = '';
  try {
    res = await fetch(API_BASE + `/api/project/${encodeURIComponent(projectId)}/backlog/${encodeURIComponent(itemId)}/${verb}`,
      { method: 'POST' });
    if (!res.ok) {
      try { err = (await res.json()).error || ''; } catch (_) {}
      err = err || `HTTP ${res.status}`;
    }
  } catch (ex) { err = ex.message || 'network error'; }
  if (err) {
    if (typeof showToast === 'function') showToast(`Could not ${verb}: ${err}`, 5000);
  }
  // Same order as backlog-actions.js: refetch this project's list, THEN the tile
  // counts, or the poll copies the stale list back over the change.
  if (typeof refreshProjectBacklog === 'function') await refreshProjectBacklog(projectId);
  if (typeof refreshSilent === 'function') await refreshSilent();
}

window.backlogProposals = { isProposed, proposedSortKey, agentItemMetaHTML };
window.decideProposal = decideProposal;
