// What a calendar drop does when it is not a plain move:
//   - a PUBLISHED post to another day: a copy that needs approval, the original stays;
//   - an approved post to a time that has passed: the reschedule sheet, to pick one.
// Also the visible confirmation, whose Undo is the command bus's own.
import { missing } from './desk-v1-post-missing.js';

(function () {
  const PUBLISHED = ['verified_published', 'you_reported', 'published'];
  const store = () => window.DeskV1Store;
  const dates = window.DeskV1CalendarDates;
  const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2);
  const piecePath = (id) => '/api/desk/pieces/' + encodeURIComponent(id);
  const pending = new Set();

  const published = (family, version) => family.kind === 'post' && PUBLISHED.includes(version.state);

  // Call straight after a successful store write: the newest command is that one.
  function confirm(message) {
    const bus = window.DeskV1Kit.commandBus;
    const command = bus.peek();
    window.DeskV1Kit.toast(message, command && { undo: () => bus._undoCmd(command) });
  }

  // `at` is the wanted instant. Gone by already: the copy keeps the day only.
  async function copy(family, version, at, repaint) {
    if (pending.has(version.id)) return { ok: false, error: 'This copy is already being made.' };
    pending.add(version.id);
    const day = dates.dayKey(at);
    const ahead = at > new Date();
    const when = ahead ? { scheduled_at: at.toISOString() } : { planned_at: dates.noonOn(day).toISOString() };
    const channel = store().state().channels.find((c) => c.id === version.channelId);
    const body = version.body || family.body || '';
    const complete = (post) => !missing({ body: post.body, account: post.versions.length ? channel : null,
      day: true, hour: ahead, assets: post.assets }).length;
    const draft = {
      id: 'fam-copy-' + uid(), campaignId: family.campaignId, projectId: family.projectId, kind: 'post',
      title: (family.title || 'Untitled post').slice(0, 193) + ' (copy)', body,
      assets: (family.assets || []).map((asset) => ({ ...asset, id: 'asset-' + uid() })),
      versions: [{ id: 'cv-' + uid(), channelId: version.channelId, state: 'drafting', revision: 0, body: '',
        format: version.format, approved: null, claimsState: {}, ...(ahead ? { publishAt: when.scheduled_at } : {}) }],
      draft: { status: 'drafting' }, ...(ahead ? {} : { plannedAt: when.planned_at }),
    };
    if (complete(draft)) { draft.versions[0].state = 'needs_review'; draft.draft = { status: 'in_review' }; }
    const label = `Copy created for ${new Intl.DateTimeFormat(undefined, { timeZone: dates.userTz() || undefined,
      weekday: 'short', month: 'short', day: 'numeric' }).format(dates.noonOn(day))}. It needs approval.`;
    const families = store().state().families;
    try {
      const result = await store().write({
        label, repaint,
        apply: () => { if (!families.includes(draft)) families.push(draft); repaint(); },
        unapply: () => { const i = families.indexOf(draft); if (i >= 0) families.splice(i, 1); },
        request: () => window.deskV1QueuePiece(family.id, async () => {
          let saved = await store().api('POST', piecePath(family.id) + '/duplicate',
            { id: draft.id, version_id: version.id, ...when });
          if (complete(saved)) {
            // The copy exists from here on: a refusal leaves it a draft, not an error.
            try {
              await store().api('PATCH', piecePath(saved.id) + '/versions/' + encodeURIComponent(saved.versions[0].id),
                { state: 'needs_review' });
              saved = await store().api('PATCH', piecePath(saved.id), { draft_status: 'in_review' });
            } catch (e) {
              window.DeskV1Kit.toast(`The copy was made as a draft; it could not be sent to review: ${e.message || e}`);
            }
          }
          Object.keys(draft).forEach((key) => { delete draft[key]; });
          Object.assign(draft, saved);
          repaint();
          return saved;
        }),
        undoRequest: () => window.deskV1QueuePiece(draft.id, () => store().api('DELETE', piecePath(draft.id) + '/duplicate')),
      });
      if (result.ok) confirm(label);
      return result;
    } finally { pending.delete(version.id); }
  }

  // True when the drop was handled here instead of as a move.
  function drop({ family, version }, chip, at, repaint) {
    if (published(family, version)) { copy(family, version, at, repaint); return true; }
    if (['approved', 'scheduled'].includes(version.state) && at <= new Date()) {
      window.DeskV1CalendarDetail.open(chip, family, version, repaint, at);
      return true;
    }
    return false;
  }

  window.DeskV1CalendarResubmit = { published, copy, drop, confirm };
})();
