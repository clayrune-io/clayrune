import { missing, savedWhen } from './desk-v1-post-missing.js';
import { ask, register } from './desk-v1-post-fill.js';
import { firstEmpty, select, textFor } from './desk-v1-composer-version-text.js';

const targets = {
  account: '[data-composer-channel]:not([disabled])',
  text: '[data-composer-text]', 'text limit': '[data-composer-text]',
  media: '[data-composer-add-media]:not(:disabled), [data-render-kind]:not(:disabled), [data-composer-storyboard]',
  date: '[data-composer-day]:not(:disabled)', time: '[data-composer-hour]:not(:disabled)',
};
const guidance = {
  text: 'This post has no text yet.', account: 'Choose an account for this post.',
  date: 'Choose a date for this post.', time: 'This post has no time yet.',
  media: 'This post needs a picture or video.', 'text limit': 'This post is over the account’s text limit.',
};

function field(root, key, versionId) {
  let node = [...root.querySelectorAll(targets[key])].find((item) => item.getClientRects().length);
  if (!node && key === 'account') node = root.querySelector('[data-composer-channels]');
  if (!node && key === 'media') node = root.querySelector('[data-composer-media-section]');
  if (!node && ['date', 'time'].includes(key)) {
    const when = root.querySelector('[data-composer-when]');
    if (when.getAttribute('aria-expanded') !== 'true') when.click();
    const inputs = [...root.querySelectorAll('[data-composer-time]:not(:disabled)')];
    node = inputs.find((input) => input.dataset.composerTime === versionId) || inputs[0] || when;
  }
  if (!node) return null;
  if (!node.matches('button, input, textarea')) node.tabIndex = -1;
  node.scrollIntoView({ block: 'nearest' });
  node.focus({ preventScroll: true });
  return node;
}

export function mountMissing(root, draft, accounts, paint) {
  const box = document.createElement('section');
  box.className = 'desk-v1-composer-missing';
  box.dataset.composerMissing = '';
  box.setAttribute('aria-label', 'Missing from this post');
  root.querySelector('.desk-v1-composer-sheet').prepend(box);
  let previous;
  const read = () => {
    const selected = accounts().filter(({ id }) => draft.selected.has(id));
    const dates = window.DeskV1CalendarDates;
    const versions = window.DeskV1ComposerChannels.versions(draft.fam);
    return [...new Set((selected.length ? selected : [undefined]).flatMap((account) => {
      const version = versions.find((item) => item.channelId === account?.id);
      const when = savedWhen(version, version && dates.versionWhen(version));
      return missing({ body: textFor(draft, account?.id), account, assets: draft.fam?.assets,
        day: when.day || (draft.newDate && draft.day), hour: when.hour || (draft.newDate && draft.hour) });
    }))];
  };
  const name = () => window.DeskV1AgentBar.agentName(draft.fam?.projectId || draft.projectId) || 'the Desk agent';
  const focus = (key) => {
    if (key === 'text') select(root, draft, firstEmpty(draft, accounts().filter(({ id }) => draft.selected.has(id))));
    return field(root, key, window.DeskV1ComposerChannels.versions(draft.fam).find((version) =>
      draft.selected.has(version.channelId) && !savedWhen(version, window.DeskV1CalendarDates.versionWhen(version)).hour)?.id);
  };
  const canAsk = (key) => !window.DeskV1Store.demo() && !!draft.projectId && !draft.fam?.archivedAt
    && ((key === 'time' && !draft.slot) || (key === 'media' && window.DeskV1ComposerRender.canAsk(root))
      || (!draft.locked && (key === 'text' || key === 'text limit')));
  register(root, draft, ({ field: key, value }) => {
    if (key !== 'time') return window.DeskV1ComposerRender.apply(root, key === 'video_prompt' ? 'video' : 'image', value);
    if (draft.slot || !/^([01]\d|2[0-3]):[0-5]\d$/.test(value)) return false;
    const control = focus('time');
    if (control?.matches('[data-composer-hour]') && !control.disabled) {
      control.value = value;
      control.dispatchEvent(new Event('input', { bubbles: true }));
      return true;
    }
    if (control?.matches('[data-composer-time]') && control.value) {
      control.value = `${control.value.slice(0, 10)}T${value}`;
      return true;
    }
    window.DeskV1Kit.toast('Choose a date in When, then use the suggested time.');
    return true;
  });
  function update() {
    const fields = read();
    const agent = name();
    const key = JSON.stringify([fields, agent, fields.map(canAsk)]);
    window.DeskV1AgentBar.guidance(draft.id, guidance[fields[0]] || '');
    if (key === previous) return;
    previous = key;
    box.hidden = !fields.length;
    const label = document.createElement('strong');
    label.textContent = 'Missing:';
    const list = document.createElement('ul');
    for (const fieldName of fields) {
      const item = document.createElement('li');
      const link = document.createElement('a');
      link.href = '#';
      link.textContent = fieldName;
      link.onclick = (event) => { event.preventDefault(); focus(fieldName); };
      item.append(link);
      if (canAsk(fieldName)) {
        const button = document.createElement('button');
        button.className = 'btn-secondary';
        button.type = 'button';
        button.textContent = `Ask ${agent} to fill this`;
        button.setAttribute('aria-label', `Ask ${agent} to fill ${fieldName}`);
        button.onclick = () => {
          if (fieldName === 'media') window.DeskV1ComposerRender.ask(root, button);
          else ask(button, draft, fieldName, paint);
        };
        item.append(button);
      }
      list.append(item);
    }
    box.replaceChildren(label, list);
  }
  root.addEventListener('desk-agent-label', update);
  return update;
}
