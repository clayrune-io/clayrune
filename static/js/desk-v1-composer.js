import './desk-v1-composer-duplicate.js';
import './desk-v1-composer-media.js';
import './desk-v1-youtube-post.js';
import './desk-v1-composer-preview.js';
import { accounts, connected, mountAccounts } from './desk-v1-composer-accounts.js';
import { mountCampaign } from './desk-v1-composer-campaign.js';
import { mountDate } from './desk-v1-composer-date.js';
import { mountFrame } from './desk-v1-composer-frame.js';
import { defaultProject, mountProject } from './desk-v1-composer-project.js';
import { mountMissing } from './desk-v1-composer-missing.js';
import { mountFilm } from './desk-v1-composer-film.js';
import { requirement } from './desk-v1-composer-requirement.js';
import { persist, removeDestination, submit } from './desk-v1-composer-save.js';
import { openReview, paintOpenReview } from './desk-v1-composer-to-review.js';
import { arrive, follow, mountVersionText, textFor, textScope } from './desk-v1-composer-version-text.js';

(function () {
  const drafts = new Map();
  const store = () => window.DeskV1Store;
  const channels = () => window.DeskV1ComposerChannels;
  const uid = () => 'fam-post-' + Date.now().toString(36) + Math.random().toString(36).slice(2);
  let mounted;

  function open(camp, fam, { calendarHome, day, hour, slotId, slotAt, slotAccount, projectId, versionId } = {}) {
    window.deskV1Nav('composer', {
      campaignId: camp?.id ?? null, projectId: fam?.projectId || camp?.projectId || projectId,
      familyId: fam?.id || uid(), calendarHome, day, hour, slotId, slotAt, slotAccount, versionId,
    });
  }
  function draft(camp, params) {
    const id = params.familyId;
    const fam = store().state().families.find((f) => f.id === id) || null;
    const destinations = () => channels().versions(fam).map((v) => v.channelId);
    let d = drafts.get(id);
    if (!d) {
      const available = channels().accounts(camp).filter(connected);
      let selected = fam ? destinations() : available.map((ch) => ch.id);
      if (params.slotId) {
        if (params.slotAccount) selected = [params.slotAccount];
        else if (selected.length !== 1) selected = [];
      }
      d = { id, fam, projectId: defaultProject(camp, fam, params.projectId),
        campaignId: fam ? fam.campaignId ?? null : camp?.id ?? null,
        text: fam?.body || '', saved: fam?.body || '', status: '',
        day: params.day || (fam?.plannedAt ? window.DeskV1CalendarDates.dayKey(new Date(fam.plannedAt)) : ''),
        hour: params.hour || (fam?.plannedAt ? window.DeskV1Slots.hour({ at: fam.plannedAt }) : (params.day ? '12:00' : '')),
        newDate: !!fam?.plannedAt || (!!params.calendarHome &&
          !channels().versions(fam).some(window.DeskV1CalendarDates.versionWhen)),
        slot: params.slotId ? { id: params.slotId, campaignId: camp?.id, account: params.slotAccount,
          day: params.day, hour: params.hour, at: params.slotAt } : null,
        selected: new Set(selected) };
      drafts.set(id, d);
    } else if (!d.busy) {
      if (d.text === d.saved) d.text = d.saved = fam?.body || '';
      d.fam = fam;
      if (fam && !d.failed) {
        d.selected = new Set(destinations());
        d.campaignId = fam.campaignId ?? null;
      }
    }
    return d;
  }
  function current(d) { return mounted?.d === d && mounted.root.isConnected ? mounted.root : null; }
  const chosen = (d) => accounts(d).filter((ch) => d.selected.has(ch.id));
  // An approved or scheduled post stays editable: saving a change returns it to review.
  const released = (d) => textScope(d).some((v) => ['approved', 'scheduled'].includes(v.state));
  const locked = (d) => !!d.fam?.archivedAt || textScope(d).some((v) => channels().sent(v));
  function nameField(root, d) {
    const host = root.querySelector('[data-composer-name]');
    if (!d.fam || host.dataset.familyId === d.id) return;
    const paint = () => {
      host.innerHTML = '<span class="desk-v1-composer-hint">Name</span>' + window.DeskV1PieceTitle.html(d.fam);
      window.DeskV1PieceTitle.bind(host, d.fam, paint);
      root.querySelector('#desk-composer-heading').textContent = d.fam.title;
    };
    host.dataset.familyId = d.id;
    paint();
  }
  function update(d) {
    const root = current(d);
    if (!root) return;
    follow(d, chosen(d));
    d.locked = locked(d);
    const versions = channels().versions(d.fam);
    if (d.fromCalendar && !d.newDate && !d.busy && !versions.some(window.DeskV1CalendarDates.versionWhen)) d.newDate = true;
    nameField(root, d);
    mounted.fields.forEach((paint) => paint());
    const status = root.querySelector('[data-composer-status]');
    status.textContent = d.busy ? d.status : window.DeskV1PostTextEdit.statusLine(d, d.status);
    status.toggleAttribute('data-failed', !!d.failed);
    const blocked = requirement(d);
    root.querySelector('[data-composer-guidance]').textContent = blocked;
    const notice = root.querySelector('[data-composer-campaign-note]');
    if (notice.textContent !== (d.campaignNotice || '')) notice.textContent = d.campaignNotice || '';
    const saveBtn = root.querySelector('[data-composer-save]');
    const inactive = !!(blocked || d.busy || d.mediaBusy || d.fam?.archivedAt);
    saveBtn.disabled = inactive || !d.text.trim() && !d.fam;
    const ack = d.ackUntil > Date.now() ? d.ack : '';
    const label = d.busy && !d.reviewing ? 'Saving\u2026' : ack === 'saved' ? 'Saved \u2713' : ack === 'failed' ? 'Not saved' : 'Save draft';
    if (saveBtn.textContent !== label) saveBtn.textContent = label;
    saveBtn.dataset.state = d.busy && !d.reviewing ? 'saving' : ack || '';
    root.querySelector('[data-composer-text]').readOnly = d.locked || !!d.reviewing || (!!d.own && !d.own.channel);
    root.querySelector('[data-composer-reuse]').disabled = d.locked || !!d.busy || !!d.mediaBusy;
    const lockedNote = root.querySelector('[data-composer-text-lock]');
    if (lockedNote) lockedNote.hidden = !d.locked;
    root.querySelector('[data-composer-text-approved]').hidden = d.locked || !released(d);
    const reviewable = [...d.selected].some((id) => !versions.some((v) => v.channelId === id && channels().sent(v)));
    root.querySelector('[data-composer-review]').disabled = inactive || !reviewable || (!d.text.trim() && !d.fam?.assets?.length);
    const when = root.querySelector('[data-composer-when]');
    when.hidden = d.newDate;
    when.disabled = d.busy || !versions.length || !!d.fam?.archivedAt;
    const size = (ch) => [...textFor(d, ch.id)].length;
    const count = root.querySelector('[data-composer-count]');
    const selected = chosen(d);
    const mediaHint = root.querySelector('[data-composer-media-hint]');
    if (mediaHint) mediaHint.textContent = selected.some((ch) => window.DeskV1MediaFormats.postMedia(ch, []).missing) ? 'required' : 'optional';
    count.textContent = selected.map((ch) => ch.platform === 'x'
      ? 'X ' + size(ch) + '/280' + (size(ch) > 280 ? ' \u00b7 over limit' : '') : (ch.label || ch.identity || ch.id) + ': ' + size(ch)).join(' \u00b7 ');
    count.toggleAttribute('data-failed', selected.some((ch) => ch.platform === 'x' && size(ch) > 280));
    const tube = selected.find((ch) => ch.platform === 'youtube');
    const described = tube ? { text: textFor(d, tube.id), fam: d.fam } : d;
    if (window.DeskV1YouTubePost.update(root, selected, described).length) root.querySelector('[data-composer-review]').disabled = true;
    paintOpenReview(root, d);
  }

  async function save(d, review, clicked) {
    if (d.busy || requirement(d) || d.fam?.archivedAt) return;
    if (review && chosen(d).some((ch) => ch.platform === 'youtube' &&
        window.DeskV1YouTubePost.errors(textFor(d, ch.id), d.fam?.assets).length)) return;
    d.busy = true; d.reviewing = !!review; d.failed = false; d.status = 'Saving\u2026'; update(d);
    let submitted;
    try {
      const version = await window.deskV1QueuePiece(d.id, async () => {
        await persist(d, review || clicked);
        if (review && d.fam) return submit(d);
      });
      d.status = version ? 'Submitted for review' : d.text !== d.saved ? 'Unsaved changes'
        : d.returned ? 'Saved. It is back in To review.' : store().live() ? 'Saved' : 'Saved in demo only';
      submitted = version;
    } catch (e) {
      d.failed = true;
      d.status = 'Save incomplete: ' + (e.message || e) + '. Your text is kept here.';
    } finally {
      d.busy = false; d.reviewing = false;
      if (clicked) {
        d.ack = d.failed ? 'failed' : 'saved'; d.ackUntil = Date.now() + 2000;
        setTimeout(() => { if (d.ackUntil <= Date.now()) update(d); }, 2050);
      }
      if (current(d) && !d.failed && d.fam) window.deskV1PatchParams({ campaignId: d.fam.campaignId, projectId: d.projectId });
      update(d);
      const schedule = current(d)?.querySelector('[data-composer-schedule]');
      if (schedule && !schedule.hidden && d.fam) window.DeskV1ComposerWhen.render(schedule, d.fam);
      // Continue into Review, unless the person left while it was saving. The status
      // is cleared so Back never shows 'Submitted' over a post approved meanwhile.
      if (submitted && !d.failed && current(d)) { d.status = ''; openReview(d, submitted); }
    }
  }

  function render(el, params) {
    const camp = store().state().campaigns.find((c) => c.id === params.campaignId);
    const d = draft(camp, params);
    d.fromCalendar = !!params.calendarHome;
    follow(d, chosen(d));
    d.locked = locked(d);
    const root = mountFrame(el, params, d, camp);
    const dirty = () => { d.status = 'Unsaved changes'; d.failed = false; d.ack = ''; update(d); };
    const scope = () => window.deskV1PatchParams({ campaignId: d.fam ? d.fam.campaignId : d.campaignId, projectId: d.projectId });
    const fields = [
      mountProject(root.querySelector('[data-composer-project-line]'), d, (id) => {
        d.projectId = id;
        d.campaignNotice = '';
        if (d.campaignId && !store().state().campaigns.some((c) => c.id === d.campaignId && c.projectId === id)) {
          d.campaignId = null; d.campaignNotice = 'Project changed. Campaign was reset to No campaign.';
        }
        scope(); dirty();
      }),
      mountCampaign(root.querySelector('[data-composer-campaign-section]'), d, (id) => {
        d.campaignId = id;
        const chosen = store().state().campaigns.find((c) => c.id === id);
        d.campaignNotice = chosen && chosen.projectId !== d.projectId ? 'Project changed to match this campaign.' : '';
        if (chosen) d.projectId = chosen.projectId;
        scope(); dirty();
      }),
      mountAccounts(root.querySelector('[data-composer-channels]'), d, async (id) => {
        const removed = d.fromCalendar && !d.selected.has(id)
          && channels().versions(d.fam).some(version => version.channelId === id);
        if (removed) {
          const status = d.status;
          d.busy = true; d.failed = false; d.status = 'Removing destination…'; d.ack = ''; update(d);
          try {
            await removeDestination(d, accounts(d).find(channel => channel.id === id), () => update(d));
            d.status = status === 'Unsaved changes' ? status : 'Destination removed';
          } catch (e) {
            d.failed = true; d.status = 'Destination was not removed: ' + e.message;
          } finally {
            d.busy = false; update(d);
          }
          return;
        }
        dirty();
        if (d.fam && !d.fromCalendar && (d.fam.campaignId ?? null) === d.campaignId) save(d, false);
      }),
      mountDate(root.querySelector('[data-composer-date]'), d, dirty),
    ];
    mounted = { root, d, fields };
    fields.push(mountVersionText(root, d, () => chosen(d), () => update(d)));
    fields.push(mountMissing(root, d, () => accounts(d), dirty));
    if (params.projectId !== d.projectId) scope();
    const input = root.querySelector('[data-composer-text]');
    input.oninput = () => {
      d.text = input.value; dirty();
      if (!d.fam && !d.fromCalendar && d.text.trim()) save(d, false);
    };
    root.querySelector('[data-composer-save]').onclick = () => save(d, false, true);
    root.querySelector('[data-composer-review]').onclick = () => save(d, true);
    root.querySelector('[data-composer-when]').onclick = (event) => {
      const host = root.querySelector('[data-composer-schedule]');
      host.hidden = !host.hidden;
      event.currentTarget.setAttribute('aria-expanded', String(!host.hidden));
      if (!host.hidden) window.DeskV1ComposerWhen.render(host, d.fam);
    };
    update(d);
    window.DeskV1ComposerPreview.mount(root, d, () => accounts(d));
    const mountMedia = d.fam?.kind === 'video' ? mountFilm : window.DeskV1ComposerMedia.mount;
    const media = mountMedia(el, d, { save: () => save(d, false), update: () => update(d) });
    fields.push(media.paint);
    window.DeskV1WhatPostReuse.bind(root, d, input, media);
    update(d);
    window.DeskV1PostTextEdit.mount(input, d.id, d, () => !!d.fam && !d.busy && !d.mediaBusy && !d.locked && !released(d));
    if (arrive(root, d, params, chosen(d)) || !d.fam && !params.calendarHome) input.focus({ preventScroll: !d.fam });
    else if (params.calendarHome) root.querySelector('[data-composer-close]').focus({ preventScroll: true });
  }
  window.DeskV1Composer = { open };
  window.deskV1RenderComposer = render;
})();
