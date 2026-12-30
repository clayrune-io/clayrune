import { interrupt, interruptButtonHTML, stopButtonHTML } from './send-intent.js';

export const runControlsHTML = '<div class="timeline-run-controls"><div data-run-actions hidden></div></div>';

export function mountRunControls(composer) {
  const actions = composer.form.querySelector('[data-run-actions]');
  const phone = matchMedia('(max-width: 960px)');
  actions.innerHTML = stopButtonHTML();
  actions.firstElementChild.onclick = () => {
    const topic = composer.topic;
    if (topic?.working && topic.session) void window.stopAgent(composer.state.project, topic.session);
  };
  return () => {
    const topic = composer.topic;
    actions.hidden = !(topic?.working && topic.session);
    if (actions.hidden) return;
    if (actions.dataset.mobile !== String(phone.matches)) {
      actions.querySelector('.btn-interrupt-send')?.remove();
      actions.insertAdjacentHTML('beforeend', interruptButtonHTML('', '', 'running', phone.matches, false));
      actions.lastElementChild.onclick = () => void composer.send('', interrupt);
      actions.dataset.mobile = String(phone.matches);
    }
    actions.lastElementChild.disabled = !!composer.view.sending;
  };
}
