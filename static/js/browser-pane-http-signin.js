// The pane owns this prompt. Its values never enter the site's DOM or input API.
export function makeHttpSignIn(win, keyboard, sessionId) {
  let dialog;
  let current;

  function close() {
    if (dialog) {
      for (const input of dialog.querySelectorAll('input')) input.value = '';
      dialog.remove();
      if (keyboard.isConnected) keyboard.focus({ preventScroll: true });
    }
    dialog = null;
    current = null;
  }

  return data => {
    if (current && data?.id === current) return;
    close();
    if (!data) return;
    current = data.id;
    dialog = document.createElement('dialog');
    dialog.dataset.bp = 'http-signin';
    dialog.setAttribute('aria-labelledby', 'bp-http-signin-title');
    dialog.style.cssText = 'box-sizing:border-box;width:min(430px,calc(100vw - 24px));padding:18px;' +
      'border:1px solid #826753;border-radius:12px;background:#28231f;color:#fff4e7;box-shadow:0 14px 48px #0007;' +
      'max-height:calc(100dvh - 24px);overflow:auto;font:inherit';
    const heading = document.createElement('h2');
    heading.id = 'bp-http-signin-title';
    heading.textContent = 'Site sign-in';
    heading.style.cssText = 'margin:0 0 6px;font-size:18px';
    const site = document.createElement('p');
    site.textContent = data.origin;
    site.style.cssText = 'margin:0 0 16px;color:#edc5a3;overflow-wrap:anywhere;font-size:14px';
    const form = document.createElement('form');
    form.autocomplete = 'off';
    dialog.append(heading, site, form);
    if (data.message) {
      const message = document.createElement('p');
      message.setAttribute('role', 'status');
      message.textContent = data.message;
      form.append(message);
    }

    function field(label, type) {
      const wrapper = document.createElement('label');
      wrapper.textContent = label;
      wrapper.style.cssText = 'display:grid;gap:4px;margin:0 0 12px';
      const input = document.createElement('input');
      input.type = type;
      input.autocomplete = 'off';
      input.autocapitalize = 'off';
      input.spellcheck = false;
      input.maxLength = 2048;
      input.style.cssText = 'box-sizing:border-box;width:100%;min-height:44px;padding:6px 9px;' +
        'border:1px solid #826753;border-radius:6px;background:#1a1714;color:inherit;font:inherit;font-size:16px';
      wrapper.append(input);
      form.append(wrapper);
      return input;
    }

    let username;
    let password;
    if (data.retryable) {
      username = field('Username', 'text');
      password = field('Password', 'password');
    } else {
      const detail = document.createElement('p');
      detail.textContent = 'This request can’t be repeated from the prompt. Open the site in a new tab to sign in, then retry the original action.';
      form.append(detail);
    }
    const actions = document.createElement('div');
    actions.style.cssText = 'display:flex;justify-content:end;gap:8px';
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'btn-secondary';
    cancel.textContent = 'Cancel';
    cancel.style.minHeight = '44px';
    actions.append(cancel);
    if (data.retryable) {
      const submit = document.createElement('button');
      submit.type = 'submit';
      submit.className = 'btn-add';
      submit.textContent = 'Sign in';
      submit.style.minHeight = '44px';
      actions.append(submit);
    }
    form.append(actions);
    win.append(dialog);

    async function send(action) {
      if (current !== data.id) return;
      const body = JSON.stringify({ session_id: sessionId(), target_id: data.target_id, id: data.id, action,
        ...(action === 'submit' && { username: username.value, password: password.value }) });
      close();
      try {
        const result = await fetch((window.API_BASE || '') + '/api/browser/http-signin', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body,
        });
        if (!result.ok) window.showToast?.('This site’s sign-in prompt changed. Open the site again.');
      } catch {
        window.showToast?.('The sign-in did not reach the browser pane.');
      }
    }

    cancel.addEventListener('click', () => send('cancel'));
    dialog.addEventListener('cancel', event => { event.preventDefault(); send('cancel'); });
    form.addEventListener('submit', event => { event.preventDefault(); if (data.retryable) send('submit'); });
    dialog.showModal();
    (username || cancel).focus();
  };
}
