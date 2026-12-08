// Quick-reply chips: where the lists come from and go to (backlog bd2c43d4).
// The global set is a config key, written like any setting (passcode prompt);
// the project layer has its own human-only route. Shape: mc/quick_replies.py.

const _qrdBase = () => (typeof API_BASE !== 'undefined' ? API_BASE : '');
const _qrdCache = new Map();      // projectId -> { global, project, hidden }
const _qrdLoading = new Map();    // projectId -> promise
const _qrdFailedAt = new Map();   // projectId -> ms
const _qrdListeners = new Set();
const _qrdRETRY_MS = 30000;

const _qrdUrl = (pid) => `${_qrdBase()}/api/project/${encodeURIComponent(pid)}/quick-replies`;
const _qrdChanged = () => { for (const fn of _qrdListeners) fn(); };

export function onChange(fn) { _qrdListeners.add(fn); }
export function peek(pid) { return _qrdCache.get(pid) || null; }

/** The chips a project shows: global ones it has not hidden, then its own. */
export function visible(data) {
  if (!data) return [];
  const shown = data.global.filter((t) => !data.hidden.includes(t));
  return [...shown, ...data.project.filter((t) => !shown.includes(t))];
}

export function load(pid, force) {
  if (!force && _qrdCache.has(pid)) return Promise.resolve(_qrdCache.get(pid));
  if (!force && Date.now() - (_qrdFailedAt.get(pid) || 0) < _qrdRETRY_MS) return Promise.resolve(null);
  if (_qrdLoading.has(pid)) return _qrdLoading.get(pid);
  const run = fetch(_qrdUrl(pid), { cache: 'no-store' })
    .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
    .then((d) => {
      if (!Array.isArray(d.global) || !Array.isArray(d.project) || !Array.isArray(d.hidden)) {
        throw new Error('unexpected reply');
      }
      _qrdCache.set(pid, d);
      _qrdFailedAt.delete(pid);
      _qrdChanged();
      return d;
    })
    .catch((e) => {
      _qrdFailedAt.set(pid, Date.now());
      console.warn('[quick-replies] load failed:', e);
      return _qrdCache.get(pid) || null;
    })
    .finally(() => _qrdLoading.delete(pid));
  _qrdLoading.set(pid, run);
  return run;
}

/** Read every list again: after a settings save, or on return to the tab. */
export function reloadAll() {
  _qrdFailedAt.clear();
  return Promise.all([..._qrdCache.keys()].map((pid) => load(pid, true)));
}

/** `patch` is {project?, hidden?}. Throws with the server's reason. */
export async function saveProject(pid, patch) {
  const r = await fetch(_qrdUrl(pid), {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.message || d.error || `Save failed (${r.status})`);
  _qrdCache.set(pid, d);
  _qrdChanged();
  return d;
}

/** Returns false when the person cancelled the passcode prompt. */
export async function saveGlobal(list) {
  const result = await window.humanProofFetch(`${_qrdBase()}/api/config`,
    { method: 'PUT', body: JSON.stringify({ quick_replies: list }) },
    { title: 'Save quick reply', description: 'Re-enter your dashboard passcode to change the global quick replies.' });
  if (!result) return false;
  if (!result.ok) throw new Error(result.body.message || result.body.error || 'Could not save');
  await reloadAll();
  return true;
}
