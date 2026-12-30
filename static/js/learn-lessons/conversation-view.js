import { openTimeline, resetTimeline, timelineEnabled } from '../agent-timeline.js';
import { inPane } from './in-pane.js';

export const threaded = timelineEnabled;
export const viewCopy = (classic, timeline) => threaded() ? timeline : classic;

export function openPracticeTimeline(P, ref, name, focus = null) {
  resetTimeline(P.PID);
  delete agentConvNew[P.PID];
  return openTimeline(P.PID, ref, name, topic =>
    window.openConversation(P.PID, topic.native_id, topic.session, topic.live, true), focus);
}

export function timelinePane(win, kind = 'current') {
  const host = win?.element.querySelector('mc-agent-timeline');
  if (!host) return null;
  if (kind === 'main') return host.main;
  if (kind === 'thread') return host.thread;
  if (host.directory) return null;
  return host.thread || host.main;
}

export function timelineShows(win, sid) {
  const pane = timelinePane(win);
  return pane?.view.loaded && pane.topic?.session === sid && pane.node.getClientRects().length > 0;
}

export function viewTarget(ctx, el) {
  return el ? { ...inPane(el, ctx.S.runId + ':' + ctx.step.id), direct: true } : { error: 'missing' };
}

export function composerTarget(ctx, pane, sample) {
  if (!pane?.composer.available) return { error: 'missing' };
  const { input, form } = pane.composer;
  if (!pane.view.learnExample && !input.value) {
    pane.view.learnExample = true;
    input.value = sample;
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }
  return viewTarget(ctx, input.value.trim() ? form.querySelector('[type="submit"]') : input);
}

export function workTarget(ctx, win, sid) {
  if (!timelineShows(win, sid)) return null;
  return viewTarget(ctx, timelinePane(win).node.querySelector('[data-work]'));
}
