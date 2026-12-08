export function mountDate(host, draft, update) {
  host.innerHTML = `<label for="desk-composer-day">When</label>
    <div class="desk-v1-composer-date-fields">
      <input id="desk-composer-day" type="date" data-composer-day>
      <input type="time" data-composer-hour aria-label="Time of day">
    </div><p class="desk-v1-composer-hint">Draft time · ${window.esc(window.DeskV1CalendarDates.userTz() || 'device time zone')}</p>`;
  const day = host.querySelector('[data-composer-day]');
  const hour = host.querySelector('[data-composer-hour]');
  day.value = draft.day;
  hour.value = draft.hour;
  day.oninput = () => { draft.day = day.value; update(); };
  hour.oninput = () => { draft.hour = hour.value; update(); };
  return () => {
    host.hidden = !draft.newDate;
    day.disabled = draft.busy || draft.mediaBusy;
    hour.disabled = day.disabled || !draft.day;
  };
}

// Draft times are carried by versions. This runs in the existing piece queue,
// after destination creation, so a refused write can retry the remaining versions.
export async function persistDate(draft) {
  if (!draft.newDate) return;
  const store = window.DeskV1Store;
  const path = '/api/desk/pieces/' + encodeURIComponent(draft.id);
  if (!draft.day) {
    if (draft.fam.plannedAt && store.live()) await store.api('PATCH', path, { planned_at: null });
    delete draft.fam.plannedAt;
    return;
  }
  const when = draft.slot?.at ? new Date(draft.slot.at).toISOString()
    : window.DeskV1CalendarDates.timeOn(draft.day, draft.hour).toISOString();
  const versions = window.DeskV1ComposerChannels.versions(draft.fam);
  for (const version of versions) {
    if (!draft.selected.has(version.channelId) || version.publishAt === when) continue;
    if (!['drafting', 'needs_review'].includes(version.state)) continue;
    if (store.live()) {
      await store.api('PATCH', path + '/versions/' + encodeURIComponent(version.id), { scheduled_at: when });
    }
    version.publishAt = when;
  }
  if (draft.fam.plannedAt && store.live()) await store.api('PATCH', path, { planned_at: null });
  delete draft.fam.plannedAt;
}
