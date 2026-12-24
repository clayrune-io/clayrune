// MC-1105: "How you sign in" on a SAVED social account, as a section of Permissions.
// The draft never writes. Review's Save sends only the method, behind its own
// passcode check, with the revision read when Edit was opened.
import { SigninMethod } from './desk-v1-connect-signin-method.js';

const P = window.DeskV1ConnectPermissionsStep;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fresh = () => ({ id:'', value:'', original:'', revision:'', loading:false, error:'', account:null });
let S = fresh(), seq = 0;
const url = id => `/api/desk/connect/signin-method/${encodeURIComponent(id)}`;
const account = c => c.api.ctx?.channels?.().find(a => a.id === c.target?.account?.id);

function matches(c) {
  if (!window.DeskV1Store?.live() || c.api.sel.type !== 'account' || c.api.sel.variant === 'saved-site') return false;
  const ch = account(c);
  return !!ch && ch.platform !== 'blog';
}
function load(c) {
  const n = ++seq;
  S.loading = true; S.error = '';
  c.api.ctx.api('GET', url(S.id)).then(got => {
    if (n !== seq) return;
    S.value = S.original = got.signin_method; S.revision = got.revision;
  }).catch(e => { if (n === seq) S.error = e.message || 'The server did not answer.'; })
    .finally(() => { if (n === seq) { S.loading = false; c.api.repaint(); } });
}
function init(c) {
  const ch = account(c);
  if (S.id === ch.id) return;
  S = fresh(); S.id = ch.id; S.account = ch;
  load(c);
}
function html(c) {
  if (!matches(c)) return '';
  init(c);
  const body = S.loading ? '<p role="status">Loading how you sign in…</p>'
    : S.error ? `<p role="alert">How you sign in could not be read. ${esc(S.error)} <button type="button" class="desk-v1-conn-btn" data-signin-retry>Try again</button></p>`
    : `${SigninMethod.html(S.value)}<p class="desk-v1-cfw-fact-text">This records how you sign in to this account. It does not sign you in or out.</p>`;
  return `<div class="desk-v1-cfw-group" data-signin-method-setting>${body}</div>`;
}
function bind(root, c) {
  if (!matches(c)) return;
  SigninMethod.bind(root.querySelector('[data-signin-method-setting]') || root, value => { S.value = value; });
  root.querySelector('[data-signin-retry]')?.addEventListener('click', () => { load(c); c.api.repaint(); });
}
function summary() {
  if (!S.revision) return { lines:[], pending:false };
  return { pending:S.value !== S.original, lines:[`How you sign in: ${SigninMethod.labels[S.value]}`] };
}
async function apply(id) {
  const current = S;
  if (current.id !== id || !current.revision || current.value === current.original) return { status:'unchanged' };
  try {
    const res = await window.humanProofFetch(url(id),
      { method:'POST', body:JSON.stringify({ signin_method:current.value, revision:current.revision }) },
      { title:'Change how you sign in', description:`Re-enter your dashboard passcode to change how you sign in to ${current.account.label || current.account.identity} to: ${SigninMethod.labels[current.value]}.` });
    if (res === null) return { status:'cancelled' };
    if (!res.ok) return { status:'failed', error:res.body?.error || res.body?.message || `HTTP ${res.status}` };
    current.original = current.value; current.revision = res.body.revision;
    current.account.signin_method = current.value;
    if (current.account.browser_setup) current.account.browser_setup.signin_method = current.value;
    return { status:'saved' };
  } catch (e) { return { status:'failed', error:e.message || 'The change could not be saved.' }; }
}

P?.registerSection({ matches, html, bind, problem:() => '', summary, apply,
  discard:() => { seq++; S = fresh(); },
  outcome:r => r.status === 'saved' ? 'How you sign in is saved.' : r.status === 'failed' ? `How you sign in was not changed: ${r.error}` : r.status === 'cancelled' ? 'How you sign in is unchanged: the passcode was not entered.' : '',
});
