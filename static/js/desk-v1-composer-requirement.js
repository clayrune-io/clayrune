// What still has to be chosen before the composer can save or submit.
import { accounts } from './desk-v1-composer-accounts.js';

export function requirement(draft) {
  if (!draft.projectId) return 'Choose a project to save or submit this post.';
  const slot = draft.slot;
  if (slot && (slot.campaignId !== draft.campaignId || slot.day !== draft.day || slot.hour !== draft.hour)) {
    return 'Use the reserved campaign, date and time to fill this slot.';
  }
  if (slot?.account && !accounts(draft).some((ch) => ch.id === slot.account && draft.selected.has(ch.id))) {
    return 'Select the reserved account to fill this slot.';
  }
  if (draft.newDate && draft.day) {
    if (!draft.hour) return 'Choose a time for this date.';
    if (!draft.selected.size) return 'Choose an account to keep this date, or clear the date to save it in Unscheduled.';
  }
  return '';
}
