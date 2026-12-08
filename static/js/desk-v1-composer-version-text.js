// Per-account text. A video post, and any post where an account has wording of its
// own, is edited one account at a time and saved on that version. `draft.text` and
// `draft.saved` always mean the account on screen, so the count, the missing list,
// agent proposals and Save keep working on one field.
const store = () => window.DeskV1Store;
const channels = () => window.DeskV1ComposerChannels;
const postEdit = () => window.DeskV1PostTextEdit;
const RELEASED = ['approved', 'scheduled'];
const mounted = new WeakMap();

export function perAccount(draft) {
  const versions = channels().versions(draft.fam);
  return versions.length > 0 && (draft.fam.kind === 'video' || versions.some((version) => version.body));
}

const versionOn = (draft, channelId) => channels().versions(draft.fam).find((version) => version.channelId === channelId);
// What would be posted on that account today (the same rule Review and sending use).
const stored = (draft, channelId) => versionOn(draft, channelId)?.body || draft.fam?.body || '';

// The versions the text field writes to.
export const textScope = (draft) => (perAccount(draft)
  ? [versionOn(draft, draft.own?.channel)].filter(Boolean) : channels().versions(draft.fam));

export function textFor(draft, channelId) {
  if (!draft.own || !channelId || channelId === draft.own.channel) return draft.text;
  return draft.own.held.get(channelId)?.text ?? stored(draft, channelId);
}

function show(draft, channelId) {
  const own = draft.own;
  if (own.channel) own.held.set(own.channel, { text: draft.text, saved: draft.saved });
  // Text typed before the post had its first version stays on the first account.
  const typed = own.channel === undefined && draft.text !== draft.saved ? draft.text : null;
  const next = own.held.get(channelId) || { text: typed ?? stored(draft, channelId), saved: stored(draft, channelId) };
  own.held.delete(channelId);
  own.channel = channelId;
  Object.assign(draft, { text: next.text, saved: next.saved });
}

// Keeps the field on a selected account, and picks up saved text nobody has typed over.
export function follow(draft, selected) {
  if (!perAccount(draft)) {
    if (!draft.own) return;
    draft.own = null;
    if (draft.text === draft.saved) draft.text = draft.saved = draft.fam?.body || '';
    return;
  }
  draft.own ||= { channel: undefined, held: new Map() };
  if (draft.busy) return;
  for (const [id, entry] of draft.own.held) if (entry.text === entry.saved) draft.own.held.delete(id);
  const ids = selected.map((account) => account.id);
  if (!ids.includes(draft.own.channel)) show(draft, ids[0] || null);
  else if (draft.text === draft.saved) draft.text = draft.saved = stored(draft, draft.own.channel);
}

// Called in the piece queue, after the destinations exist.
export async function saveOwn(draft, explicit) {
  if (!explicit && postEdit().needsSave(draft)) return;
  const own = draft.own;
  const entries = [[own.channel, { text: draft.text, saved: draft.saved }], ...own.held];
  for (const [channelId, entry] of entries) {
    if (!channelId || entry.text === entry.saved) continue;
    const version = versionOn(draft, channelId);
    if (!version || channels().sent(version)) continue;
    const id = version.id;
    const text = entry.text;
    const previous = version.body || '';
    const released = RELEASED.includes(version.state);
    const now = () => draft.fam.versions.find((item) => item.id === id);
    const path = `/api/desk/pieces/${encodeURIComponent(draft.id)}/versions/${encodeURIComponent(id)}`;
    const result = await store().write({
      label: 'Saved post draft',
      apply: () => { now().body = text; },
      unapply: () => { now().body = previous; },
      request: () => store().api('PATCH', path, { body: text }),
      undoRequest: () => window.deskV1QueuePiece(draft.id, () => store().api('PATCH', path, { body: previous })),
    });
    if (!result.ok) throw new Error(result.error);
    // The server withdraws the approval of changed text; demo mode has no server.
    if (result.result?.versions) Object.assign(draft.fam, result.result);
    else if (released) Object.assign(now(), { state: 'needs_review', approved: null });
    if (released && now().state === 'needs_review') draft.returned = true;
    const saved = stored(draft, channelId);
    if (channelId === own.channel) draft.text = draft.saved = saved;
    else own.held.delete(channelId);
  }
}

// Puts the field on one account. Agent text nobody saved stays where it landed.
export function select(root, draft, channelId) {
  const view = mounted.get(root);
  if (!draft.own || !channelId || channelId === draft.own.channel) return true;
  if (postEdit().needsSave(draft)) {
    window.DeskV1Kit.toast('Save this text before switching accounts.');
    return false;
  }
  postEdit().saved(draft);
  show(draft, channelId);
  view.input.value = draft.text;
  view.update();
  return true;
}

export const firstEmpty = (draft, selected) => selected.find((account) => !textFor(draft, account.id).trim())?.id;

// A calendar card names the version it is about; open on it, once per visit.
// True when the text the person came for is still to be written.
export function arrive(root, draft, params, selected) {
  if (params.arrived || !draft.fam || !(params.calendarHome || params.versionId)) return false;
  params.arrived = true;
  const versions = channels().versions(draft.fam);
  const named = versions.find((version) => version.id === params.versionId);
  // One card covers every account that goes out that day: an empty one there wins.
  const day = (version) => {
    const at = window.DeskV1CalendarDates.versionWhen(version);
    return at ? window.DeskV1CalendarDates.dayKey(at) : '';
  };
  const sameDay = new Set(versions.filter((version) => named && day(version) === day(named)).map((version) => version.channelId));
  const on = (id) => selected.some((account) => account.id === id);
  const channelId = firstEmpty(draft, selected.filter((account) => sameDay.has(account.id)))
    || (on(named?.channelId) ? named.channelId : firstEmpty(draft, selected));
  if (channelId) select(root, draft, channelId);
  return !draft.text.trim() && !draft.locked;
}

export function mountVersionText(root, draft, selected, update) {
  const input = root.querySelector('[data-composer-text]');
  const bar = document.createElement('div');
  bar.className = 'desk-v1-composer-text-accounts';
  bar.setAttribute('role', 'group');
  bar.setAttribute('aria-label', 'Write the text for');
  bar.dataset.composerTextAccounts = '';
  input.before(bar);
  mounted.set(root, { input, update });
  bar.onclick = (event) => {
    const button = event.target.closest('[data-composer-text-account]');
    if (!button) return;
    select(root, draft, button.dataset.composerTextAccount);
    bar.querySelector(`[data-composer-text-account="${CSS.escape(draft.own.channel)}"]`)?.focus({ preventScroll: true });
  };
  let previous;
  return () => {
    const accounts = draft.own ? selected() : [];
    const rows = accounts.map((account) => ({ id: account.id, on: account.id === draft.own.channel,
      name: account.label || account.identity || account.platform, empty: !textFor(draft, account.id).trim() }));
    const key = JSON.stringify([!!draft.own, rows]);
    if (input.value !== draft.text) input.value = draft.text;
    if (key === previous) return;
    previous = key;
    bar.hidden = !draft.own;
    const esc = (value) => window.esc(String(value ?? ''));
    bar.innerHTML = rows.length ? `<span class="desk-v1-composer-hint">Each account has its own text.</span>${rows.map((row) =>
      `<button type="button" data-composer-text-account="${esc(row.id)}" aria-pressed="${row.on}">${esc(row.name)}${
        row.empty ? ' <small>no text</small>' : ''}</button>`).join('')}`
      : '<span class="desk-v1-composer-hint">Choose an account to write its text.</span>';
  };
}
