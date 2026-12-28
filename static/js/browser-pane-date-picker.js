const labels = {
  date: 'Date', time: 'Time', 'datetime-local': 'Date and time', month: 'Month', week: 'Week',
};
const css = `
  dialog[data-bp="date-picker"] {
    box-sizing: border-box; width: min(392px, calc(100vw - 24px)); max-height: calc(100dvh - 24px);
    padding: 16px; border: 1px solid #826753; border-radius: 12px; background: #28231f;
    color: #fff4e7; box-shadow: 0 14px 48px #0007; font: inherit; color-scheme: dark;
  }
  .bp-date-fields { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 14px; }
  .bp-date-fields label { display: grid; gap: 4px; flex: 1 1 auto; font-size: .9em; }
  .bp-date-fields input {
    box-sizing: border-box; min-width: 0; width: 100%; min-height: 44px; padding: 7px 9px;
    border: 1px solid #826753; border-radius: 6px; background: #1d1916; color: inherit; font: inherit;
  }
  .bp-date-heading, .bp-date-footer { display: flex; gap: 8px; align-items: center; }
  .bp-date-heading { justify-content: space-between; margin-bottom: 4px; }
  .bp-date-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 2px; }
  .bp-date-grid span { text-align: center; font-size: .75em; color: #edc5a3; padding: 5px 0; }
  .bp-date-grid button, .bp-date-heading button {
    min-height: 40px; padding: 0; border: 1px solid transparent; border-radius: 6px;
    background: transparent; color: inherit; font: inherit; cursor: pointer;
  }
  .bp-date-heading button { min-width: 44px; }
  .bp-date-grid button[aria-pressed="true"] { background: #5d3b2b; border-color: #f1af83; }
  .bp-date-grid button:disabled, .bp-date-heading button:disabled { opacity: .43; cursor: default; }
  .bp-date-grid button:hover:not(:disabled), .bp-date-heading button:hover:not(:disabled) { background: #584235; }
  .bp-date-footer { flex-wrap: wrap; justify-content: flex-end; margin-top: 14px; }
  .bp-date-footer button { min-height: 44px; padding-inline: 12px; }
  .bp-date-error { margin: 10px 0 0; color: #ffb9a7; font-size: .86em; }
`;

function element(tag, attributes, content) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, value);
  if (content) el.textContent = content;
  return el;
}

function utc(y, m, d) {
  const value = new Date(0);
  value.setUTCFullYear(y, m, d);
  return value;
}

function isoDay(date) {
  return [date.getUTCFullYear().toString().padStart(4, '0'),
    String(date.getUTCMonth() + 1).padStart(2, '0'), String(date.getUTCDate()).padStart(2, '0')].join('-');
}

function calendar(input, selectable) {
  const options = { timeZone: 'UTC' };
  const monthFormat = new Intl.DateTimeFormat(undefined, { ...options, month: 'long', year: 'numeric' });
  const weekFormat = new Intl.DateTimeFormat(undefined, { ...options, weekday: 'short' });
  const dayFormat = new Intl.DateTimeFormat(undefined, { ...options, dateStyle: 'full' });
  const numberFormat = new Intl.NumberFormat();
  const section = element('section', { 'aria-label': 'Calendar' });
  const heading = element('div', { class: 'bp-date-heading' });
  const prev = element('button', { type: 'button', 'aria-label': 'Previous month' }, '‹');
  const next = element('button', { type: 'button', 'aria-label': 'Next month' }, '›');
  const title = element('strong', { 'aria-live': 'polite' });
  const grid = element('div', { class: 'bp-date-grid' });
  heading.append(prev, title, next);
  section.append(heading, grid);
  const today = new Date();
  let year, month;

  function show() {
    const first = utc(year, month, 1);
    const count = utc(year, month + 1, 0).getUTCDate();
    const min = input.min?.split('-').slice(0, 2).join('-');
    const max = input.max?.split('-').slice(0, 2).join('-');
    // Compare numeric month indices so years above 9999 sort correctly.
    const index = s => { const [y, m] = s.split('-').map(Number); return y * 12 + m - 1; };
    prev.disabled = year * 12 + month <= (min ? index(min) : 12);
    next.disabled = year * 12 + month >= (max ? index(max) : 275760 * 12 + 8);
    title.textContent = monthFormat.format(first);
    grid.replaceChildren();
    for (let i = 0; i < 7; i++) grid.append(element('span', {}, weekFormat.format(utc(2024, 0, 7 + i))));
    for (let i = 0; i < first.getUTCDay(); i++) grid.append(element('span', {}));
    for (let i = 1; i <= count; i++) {
      const date = utc(year, month, i);
      if (!Number.isFinite(+date)) break;
      const value = isoDay(date);
      const button = element('button', { type: 'button', 'aria-label': dayFormat.format(date),
        'aria-pressed': String(input.value === value), 'data-date': value }, numberFormat.format(i));
      button.disabled = !selectable(value);
      button.addEventListener('click', () => {
        input.value = value;
        input.dispatchEvent(new Event('input'));
        grid.querySelector('[aria-pressed="true"]')?.focus();
      });
      grid.append(button);
    }
  }

  function selectMonth() {
    const now = isoDay(today);
    const basis = input.value || (input.min && now < input.min ? input.min :
      input.max && now > input.max ? input.max : now);
    const [y, m] = basis.split('-').map(Number);
    year = y;
    month = m - 1;
    show();
  }

  function move(offset) {
    const position = year * 12 + month + offset;
    year = Math.floor(position / 12);
    month = position % 12;
    show();
  }
  prev.addEventListener('click', () => move(-1));
  next.addEventListener('click', () => move(1));
  input.addEventListener('input', selectMonth);
  selectMonth();
  return section;
}

function controls(data, form) {
  const validator = element('input', { type: data.type });
  for (const name of ['min', 'max', 'step']) {
    if (data[name]) validator.setAttribute(name, data[name]);
  }
  validator.setAttribute('value', data.base);
  validator.required = true;
  const fields = element('div', { class: 'bp-date-fields' });
  const primary = element('input', { type: data.type === 'datetime-local' ? 'date' : data.type });
  const addField = (input, label) => {
    const wrapper = element('label', {}, label);
    wrapper.append(input);
    fields.append(wrapper);
  };
  addField(primary, labels[primary.type]);
  let time;
  if (data.type === 'datetime-local') {
    time = element('input', { type: 'time' });
    addField(time, 'Time');
    [primary.value, time.value = ''] = data.value.split('T');
  } else {
    primary.value = data.value;
  }
  // In the dashboard editor, min/max/step are checked together on Apply.
  // The original value attribute matters when it gives the site's step base.
  if (primary.type === 'date') {
    const original = primary.value;
    for (const bound of ['min', 'max']) {
      primary.value = time ? data[bound].split(/[T ]/)[0] : data[bound];
      primary[bound] = primary.value;
    }
    primary.value = original;
  }
  const clock = time || (data.type === 'time' ? primary : null);
  if (clock) {
    const second = /:\d{2}:\d{2}/;
    const fraction = /:\d{2}\.\d+/;
    const step = Number(data.step) || 60;
    const values = [data.value, data.min, data.max, data.base];
    clock.step = String(step % 1 || values.some(v => fraction.test(v)) ? 0.001 :
      step % 60 || values.some(v => second.test(v)) ? 1 : 60);
  }
  const valid = value => {
    validator.value = value;
    return validator.checkValidity();
  };
  const read = () => time ? (primary.value && time.value ? primary.value + 'T' + time.value : '') : primary.value;
  if (primary.type === 'date') {
    const canSelect = value => {
      if (!time) return valid(value);
      const candidate = value.split('-').map(Number);
      const n = +utc(candidate[0], candidate[1] - 1, candidate[2]);
      const limit = text => {
        const [y, m, d] = text.split('T')[0].split('-').map(Number);
        return +utc(y, m - 1, d);
      };
      return (!primary.min || n >= limit(primary.min)) && (!primary.max || n <= limit(primary.max));
    };
    form.append(calendar(primary, canSelect));
  }
  form.append(fields);
  return { primary, read, valid, message: () => validator.validationMessage };
}

export function makeDatePicker(win, keyboard, sessionId) {
  let dialog;
  let current;
  let pending;

  function close() {
    const wasOpen = dialog?.open;
    dialog?.remove();
    dialog = null;
    current = null;
    if (wasOpen && keyboard.isConnected) keyboard.focus({ preventScroll: true });
  }

  function failure(data) {
    if (!data || data.id !== pending) return;
    pending = null;
    window.showToast?.('The page did not accept the date or time. Check the field and try again.');
  }

  function render(data) {
    if (current && current === data?.id) return;
    close();
    if (!data) return;
    current = data.id;
    dialog = element('dialog', { 'data-bp': 'date-picker', 'aria-label': 'Choose ' + labels[data.type].toLowerCase() });
    const form = element('form', { novalidate: '' });
    const fields = controls(data, form);
    const error = element('p', { class: 'bp-date-error', role: 'alert', hidden: '' });
    const footer = element('div', { class: 'bp-date-footer' });
    const cancel = element('button', { type: 'button', class: 'btn-secondary' }, 'Cancel');
    const clear = element('button', { type: 'button', class: 'btn-secondary' }, 'Clear');
    const apply = element('button', { type: 'submit', class: 'btn-add' }, 'Apply');
    footer.append(cancel);
    if (!data.required) footer.append(clear);
    footer.append(apply);
    form.append(error, footer);
    dialog.append(element('style', {}, css), form);
    win.append(dialog);
    let answering = false;
    async function answer(action, value) {
      if (current !== data.id || answering) return;
      answering = true;
      error.hidden = true;
      dialog.setAttribute('aria-busy', 'true');
      if (action === 'apply') pending = data.id;
      try {
        const response = await fetch((window.API_BASE || '') + '/api/browser/date-picker', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_id: sessionId(), target_id: data.target_id, id: data.id, action, value }),
        });
        if (response.ok || current !== data.id) return;
        if (response.status === 409) {
          close();
          window.showToast?.('The page’s date or time field changed. Open it again.');
          return;
        }
        error.textContent = response.status === 400 ? 'The page requires a different date or time.' :
          'The choice did not reach the browser pane.';
      } catch {
        if (current !== data.id) return;
        error.textContent = 'The choice did not reach the browser pane.';
      }
      error.hidden = false;
      answering = false;
      dialog.removeAttribute('aria-busy');
    }
    form.addEventListener('input', () => { error.hidden = true; });
    form.addEventListener('submit', event => {
      event.preventDefault();
      const value = fields.read();
      if (fields.valid(value)) answer('apply', value);
      else {
        error.textContent = fields.message();
        error.hidden = false;
      }
    });
    cancel.addEventListener('click', () => answer('cancel'));
    clear.addEventListener('click', () => answer('apply', ''));
    dialog.addEventListener('cancel', event => { event.preventDefault(); answer('cancel'); });
    dialog.showModal();
    // Keep the soft keyboard tucked away until the user chooses to type.
    (dialog.querySelector('[aria-pressed="true"]:not(:disabled)') || cancel).focus();
  }
  return { render, failure };
}
