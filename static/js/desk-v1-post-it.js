// The one button on a post that needs the person: Post it (MC-1301 unit 2A, docs/desk_v1/FIRE_AND_FORGET_PLAN.md).
//
// It rearranges a review screen that is already painted and wired, and presses the buttons that are on it:
//   result()  the publishing task of a post a person puts out. Post it either fills the post in (Instagram,
//             YouTube, LinkedIn) or copies the text and opens the network's page; then "I posted it" confirms.
//   rail()    a website post that is due (its Publish now), and a post that was held or refused (the reason
//             and the action that resolves it).
// Everything else on the screen is kept, folded away underneath. Nothing here sends, approves or checks a
// passcode, and the person always presses the network's own final button.
// Window-bridged module, no `import` (ground rule 1).
(function () {
  const NAMES = { x: 'X', linkedin: 'LinkedIn', instagram: 'Instagram', youtube: 'YouTube', tiktok: 'TikTok', blog: 'your blog' };
  const FILLS = new Set(['instagram', 'youtube']);
  const pressed = new Set();                       // version ids the person has pressed Post it on
  const KEY = 'desk-post-it-pressed';
  try { JSON.parse(sessionStorage.getItem(KEY) || '[]').forEach((id) => pressed.add(id)); } catch (_) {}
  function _remember(id) {
    pressed.add(id);
    try { sessionStorage.setItem(KEY, JSON.stringify([...pressed].slice(-50))); } catch (_) {}
  }

  const esc = (s) => window.esc(String(s == null ? '' : s));
  const nameOf = (platform) => NAMES[platform]
    || (platform ? platform.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()) : 'the site');

  // How this account's post gets out, from what the server says about it (`account.posting`).
  function route(channel) {
    const mode = channel?.posting?.mode;
    if (channel?.account_kind === 'own_website' && channel.platform === 'blog' && mode !== 'read_only') return 'publish_now';
    const fills = channel?.capability === 'assisted' ? FILLS.has(channel.platform) : !!channel?.fill_in;
    if (fills && mode !== 'read_only') return 'fill';
    return 'by_hand';
  }

  function _webAddress(value) {
    const text = String(value || '').trim();
    if (!/^https?:\/\//i.test(text)) return '';
    try {
      const url = new URL(text);
      return url.hostname && !url.username && !url.password ? url.href : '';
    } catch (_) { return ''; }
  }

  // The network's post page, or the account's own page when no post page is known.
  function page(task, channel) {
    const known = window.DeskV1PublishingTasks.destination(task, channel)?.[0];
    return known || _webAddress(channel?.identity) || _webAddress(channel?.browser_setup?.url);
  }

  async function _copy(text, area) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {                                  // no clipboard over plain http on a LAN address
      if (!area) return false;
      area.focus();
      area.select();
      try { return document.execCommand('copy'); } catch (__) { return false; }
    }
  }

  function _hint(how, platform, url, task, files) {
    const name = nameOf(platform);
    if (how === 'fill') return `Clayrune fills in the post on ${name} and stops. You press the last button.`;
    const add = files ? ' Add the file below to the post.' : '';
    if (!url) return `Copies the text. Open ${name} and paste it into a new post.${add}`;
    if (platform === 'x' && task.share_url) return `Opens X with the text already in it. Press Post there.${add}`;
    return `Copies the text and opens ${name}. Paste it there and post it.${add}`;
  }

  function _fold(label) {
    const details = document.createElement('details');
    details.className = 'desk-v1-postit-more';
    details.dataset.postItMore = '';
    details.innerHTML = `<summary>${esc(label)}</summary>`;
    return details;
  }

  // A by-hand account that is filled in (LinkedIn): when the fill-in stops, the way it was posted before
  // is on the card again: copy the text and open the page. The files stay listed under it.
  function _fallback(fillBox, card, task, channel, area) {
    const url = page(task, channel);
    if (!url) return;
    const link = document.createElement('a');
    link.className = 'desk-v1-conn-btn desk-v1-conn-btn-inline desk-v1-postit-byhand';
    link.dataset.postItByhand = '';
    link.hidden = true;
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = `Copy the text and open ${nameOf(task.platform)}`;
    link.addEventListener('click', async () => {
      const ok = await _copy(task.copy_text || '', area);
      card.querySelector('[data-post-it-status]').textContent = ok ? 'Text copied.'
        : 'Could not copy the text. Copy it from the box below.';
    });
    card.append(link);
    fillBox.addEventListener('desk-fill-failed', () => { link.hidden = false; });
  }

  // The publishing task on the answer view.
  function result(el, family, version, channel) {
    const box = el.querySelector('[data-review-task]');
    const tasks = window.DeskV1PublishingTasks;
    if (!box || !tasks.pending(version) || !window.DeskV1Store.live() || box.querySelector('[data-post-it]')) return;
    const task = version.manual;
    const fillBox = box.querySelector('[data-assisted-post]');
    const fillButton = fillBox?.querySelector('[data-assisted-fill]');
    const how = route(channel) === 'fill' && fillButton ? 'fill' : 'by_hand';
    const url = how === 'by_hand' ? page(task, channel) : '';
    const files = [...box.querySelectorAll('[data-task-file]')];
    const area = box.querySelector('[data-task-text]');
    const confirm = box.querySelector('[data-task-confirm]');

    const card = document.createElement('div');
    card.className = 'desk-v1-postit';
    card.dataset.postIt = version.id;
    card.dataset.postItRoute = how;
    const go = url
      ? `<a class="desk-v1-review-primary desk-v1-postit-go" data-post-it-go href="${esc(url)}" target="_blank" rel="noopener noreferrer">Post it</a>`
      : '<button type="button" class="desk-v1-review-primary desk-v1-postit-go" data-post-it-go>Post it</button>';
    card.innerHTML = `${go}
      <p class="desk-v1-postit-hint">${esc(_hint(how, task.platform, url, task, files.length))}</p>
      <p class="desk-v1-postit-status" role="status" aria-live="polite" data-post-it-status></p>`;

    const more = _fold('See the text and other options');
    const after = document.createElement('div');   // "I posted it", once Post it has been pressed
    after.dataset.postItAfter = '';
    for (const node of [...box.children]) {
      if (node !== fillBox && node !== confirm && !node.matches('[data-task-file]') && !node.matches('[data-task-title]')) more.append(node);
    }
    box.append(card);
    if (how === 'fill') {
      fillButton.classList.add('desk-v1-postit-proxied');
      box.append(fillBox);
      if (channel.fill_in) _fallback(fillBox, card, task, channel, area);
    } else if (fillBox) more.append(fillBox);
    files.forEach((file) => box.append(file));
    box.append(after, more);
    const reveal = () => { if (confirm) after.append(confirm); };
    if (confirm) (pressed.has(version.id) ? after : more).append(confirm);

    card.querySelector('[data-post-it-go]').addEventListener('click', async () => {
      const status = card.querySelector('[data-post-it-status]');
      _remember(version.id);
      reveal();
      if (how === 'fill') { fillButton.click(); return; }
      if (await _copy(task.copy_text || '', area)) { status.textContent = 'Text copied.'; return; }
      more.open = true;
      area?.focus();
      area?.select();
      status.textContent = 'Could not copy the text. Copy it from the box below.';
    });
  }

  // The review view: a due website post, or one that was held or refused.
  function rail(el, family, version, channel) {
    const review = el.querySelector('.desk-v1-review');
    const actions = review?.querySelector('.desk-v1-review-actions');
    if (!actions || !window.DeskV1Store.live() || review.querySelector('[data-post-it]')) return;
    // A publish attempt that just failed already has its own message and button at the top.
    if (review.querySelector('[data-publish-error]')) return;
    const how = route(channel);
    const due = how === 'publish_now' && version.state === 'needs_review'
      && !!version.publishAt && Date.parse(version.publishAt) <= Date.now();
    const stuck = version.state === 'held' || version.state === 'failed';
    if (!due && !stuck) return;
    const ready = (sel) => actions.querySelector(`${sel}:not([disabled])`);
    const target = due ? ready('[data-publish-now]')
      : ready('[data-publish-fix]') || ready('[data-act-primary]') || ready('[data-publish-now]');
    if (!target) return;

    const card = document.createElement('div');
    card.className = 'desk-v1-postit';
    card.dataset.postIt = version.id;
    card.dataset.postItRoute = how;
    const notice = stuck ? review.querySelector('[data-review-held], [data-review-failed]') : null;
    card.innerHTML = `${notice ? '' : `<p class="desk-v1-postit-title">${due ? 'This post is due.' : 'This post did not go out.'}</p>`}
      <button type="button" class="desk-v1-review-primary desk-v1-postit-go" data-post-it-go>${esc(due ? 'Post it' : target.textContent.trim())}</button>
      ${due ? '<p class="desk-v1-postit-hint">Puts it on your website now. You will be asked for your passcode.</p>' : ''}`;
    if (notice) card.prepend(notice);
    // The repair steps (sign in again, raise the budget) paint into this slot: keep it in sight.
    const step = actions.querySelector('[data-publish-step]');
    if (step) card.append(step);
    target.classList.add('desk-v1-postit-proxied');
    const more = _fold('Other actions');
    actions.before(more);
    more.append(actions);
    review.querySelector('.desk-v1-review-layout').before(card);
    card.querySelector('[data-post-it-go]').addEventListener('click', () => target.click());
  }

  window.DeskV1PostIt = Object.freeze({ route, page, result, rail });
})();
