const messages = {
  navigation_blocked: 'Page load blocked',
  navigation_failed: 'Page could not load',
  navigation_http_error: 'Site answered with an error',
  http_signin_human_only: 'Only a person can answer this site’s sign-in',
  popup_blocked: 'Popup outside approved sites was closed',
  popup_closed: 'Browser pane closed a popup',
  popup_ended_lease: 'Agent tab ended because its popup closed',
};

export function makeActionNoticeLine(screenBox) {
  const line = document.createElement('div');
  line.dataset.bp = 'action-notice';
  line.setAttribute('role', 'status');
  line.style.cssText = 'flex:0 0 auto;padding:5px 10px;background:#302820;color:#ffdfae;' +
    'font:13px/1.4 system-ui,sans-serif;white-space:nowrap;overflow:hidden;text-overflow:ellipsis';
  line.hidden = true;
  screenBox.before(line);

  const queue = [];
  let showing = false;
  function showNext() {
    if (!line.isConnected || !queue.length) {
      showing = false;
      line.hidden = true;
      return;
    }
    showing = true;
    line.textContent = queue.shift();
    line.title = line.textContent;
    line.hidden = false;
    setTimeout(showNext, 6500);
  }

  return notice => {
    if (!Object.hasOwn(messages, notice.kind)) return;
    const text = notice.host ? `${messages[notice.kind]} (${notice.host})` : messages[notice.kind];
    if ((showing && text === line.textContent) || queue.includes(text)) return;
    if (queue.length >= 8) queue.shift();
    queue.push(text);
    if (!showing) showNext();
  };
}
