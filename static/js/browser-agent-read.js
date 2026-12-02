// ── Agent access control for saved browser profiles ──────────────────────────
// The chip on each saved login lists the sites an unattended agent can use
// through that profile. Access starts off. The write path remains human-only
// (the dashboard passcode is retyped through humanProofFetch; an agent's PUT gets a 403).
//
// browser-pane.js calls bpAgentReadLoad() when it renders the menu, draws bpAgentReadChip()
// on each saved-login row and wires a click to bpAgentReadEdit(name, redraw). ES module → shared via
// window.* (discovery_es_module_cross_boundary_globals).

let _bpArPolicies = {};
let _bpOperateEnabled = false;
const _bpOperateOff = 'Unattended browser operate is switched off in Settings.';

const _bpArEsc = (s) => (typeof esc === 'function' ? esc(String(s)) :
  String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'));

async function bpAgentReadLoad() {
  try {
    const r = await fetch((window.API_BASE || '') + '/api/browser/agent-read');
    const data = await r.json();
    _bpArPolicies = data.profiles || {};
    _bpOperateEnabled = data.unattended_operate_enabled === true;
  } catch (e) { _bpArPolicies = {}; _bpOperateEnabled = false; }
  return _bpArPolicies;
}

function bpAgentReadChip(name) {
  const p = _bpArPolicies[name] || {};
  return ['read', 'operate'].map(kind => {
    const domains = kind === 'read' ? (p.enabled && p.domains || []) : (p.operate_domains || []);
    const switchedOff = kind === 'operate' && !_bpOperateEnabled;
    const on = !switchedOff && domains.length > 0;
    const label = kind === 'read' ? 'Agent read' : 'Agent operate';
    const title = switchedOff ? _bpOperateOff : label + (on ? ': ' + domains.join(', ') : ' is off');
    return `<button type="button" data-agentread="${_bpArEsc(name)}" data-agent-access="${kind}"
    title="${_bpArEsc(title)}" aria-label="${_bpArEsc(title)}"
    style="font-size:10px;padding:0 5px;border:1px solid ${on ? '#4a6a4a' : '#4a4a4a'};border-radius:99px;
    background:transparent;color:${on ? '#9ecb9e' : '#aaa'};cursor:pointer;flex:0 0 auto">${label}: ${switchedOff ? 'off in Settings' : on ? domains.length : 'off'}</button>`;
  }).join('');
}

function _bpArDomainError(entry) {
  // Match normalize_domain's treatment of leading wildcards and edge dots.
  const domain = entry.replace(/^\*\./, '').replace(/^\.+|\.+$/g, '');
  const labels = domain.split('.');
  const bareDomainError = `${entry} is not a bare domain. Enter just the domain, such as linkedin.com (no https://, path or port).`;
  const address = domain.replace(/^\[(.*)\]$/, '$1');
  const ipv4 = /^(?:[0-9]+\.){3}[0-9]+$/.test(address);
  const ipv6 = address.split(':').length > 2 && /^[a-f0-9:.]+(?:%[a-z0-9_.-]+)?$/i.test(address);
  const validLabels = !/\s/.test(domain) &&
    labels.every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(label));
  if (ipv4 || ipv6 || (labels.length === 1 && validLabels)) {
    return `${entry} is an IP address or local name. Agents can only be given web domains such as linkedin.com; local addresses are not allowed.`;
  }
  if (!validLabels || domain.length > 253 || /^[0-9]+$/.test(labels[labels.length - 1])) {
    return bareDomainError;
  }
  return '';
}

async function bpAgentReadEdit(name, onDone, kind = 'read') {
  const operate = kind === 'operate';
  const cur = (_bpArPolicies[name] || {})[operate ? 'operate_domains' : 'domains'] || [];
  const permission = operate ? 'click, type and navigate on these sites' : 'request filtered answers about these sites';
  const message =
    (operate && !_bpOperateEnabled ? _bpOperateOff + '\n\n' : '') +
    `Unattended agents may ${permission} through "${name}".\n\n` +
    'Enter allowed domains separated by commas. Leave empty to switch this permission off.';
  let typed = cur.join(', ');
  let domains;
  while (true) {
    typed = prompt(message, typed);
    if (typed === null) return;
    domains = typed.split(',').map(s => s.trim()).filter(Boolean);
    const errors = domains.map(_bpArDomainError).filter(Boolean);
    if (!errors.length) break;
    alert(errors.join('\n\n'));
  }
  try {
    const url = (window.API_BASE || '') + '/api/browser/profiles/' + encodeURIComponent(name) + '/agent-' + kind;
    const options = { method: 'PUT', body: JSON.stringify(operate ? { domains } : { enabled: domains.length > 0, domains }) };
    let res;
    if (operate && domains.length === 0) {
      const response = await fetch(url, { ...options, headers: { 'Content-Type': 'application/json' } });
      res = { ok: response.ok, status: response.status, body: await response.json() };
    } else {
      if (typeof window.humanProofFetch !== 'function') throw new Error('the passcode prompt is not available');
      res = await window.humanProofFetch(url, options,
        { title: operate ? 'Agent operate' : 'Agent read', description: domains.length
          ? `Re-enter your dashboard passcode to let unattended agents ${permission} (${domains.join(', ')}) through "${name}".`
          : `Re-enter your dashboard passcode to turn off this permission through "${name}".` });
    }
    if (res === null) return;                      // passcode prompt cancelled; nothing was sent
    if (!res.ok) throw new Error((res.body && (res.body.message || res.body.error)) || ('HTTP ' + res.status));
  } catch (e) { alert('Could not save it: ' + e.message); }
  await bpAgentReadLoad();
  if (typeof onDone === 'function') onDone();
}

window.bpAgentReadLoad = bpAgentReadLoad;
window.bpAgentReadChip = bpAgentReadChip;
window.bpAgentReadEdit = bpAgentReadEdit;
