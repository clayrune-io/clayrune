import { composerTarget, openPracticeTimeline, timelinePane, timelineShows, viewTarget, workTarget } from './conversation-view.js';
import { firstShown } from './practice-chats.js';

const REF = 'project:helper';
const phone = () => window.innerWidth <= 960;
const example = 'Plan my next step.';

export const practiceThread = P => P.mainAgent.sessions().find(chat => chat.ref === REF && chat.conversation === 'thread');
export const practiceThreadMain = P => P.mainAgent.sessions().find(chat => chat.ref === REF && chat.seeded);

export function prepareMoreThreads({ P, step }) {
  const thread = step.id === 'switch' && practiceThread(P);
  openPracticeTimeline(P, REF, 'Robin', thread ? { session: thread.sid, native_id: thread.csid } : null);
}

export function resolveMoreThreads(ctx, win, blocked) {
  const { P, step, dom } = ctx;
  const pane = timelinePane(win);
  if (step.id === 'second') {
    const saved = practiceThread(P);
    if (saved) return viewTarget(ctx, firstShown(win.element, dom, `.timeline-card[data-thread="${saved.sid}"]`));
    if (pane && !pane.main && !pane.view.sid) return composerTarget(ctx, pane, example);
    return viewTarget(ctx, firstShown(win.element, dom, '.timeline-main [data-new]'));
  }
  if (step.id === 'switch') {
    return viewTarget(ctx, firstShown(win.element, dom, '.timeline-side [data-back]'));
  }
  const thread = practiceThread(P);
  if (!thread) return { error: 'missing' };
  if (!phone() && !blocked) {
    const pop = firstShown(win.element, dom, '.btn-popout-window');
    if (pop) return viewTarget(ctx, pop);
    const work = workTarget(ctx, win, thread.sid);
    if (work) return work;
  }
  return viewTarget(ctx, firstShown(win.element, dom, `.timeline-card[data-thread="${thread.sid}"]`));
}

export function verifyMoreThreads({ P, step, S }, win, blocked) {
  const thread = practiceThread(P), main = practiceThreadMain(P);
  if (!thread || !main) return null;
  if (step.id === 'second' && timelineShows(win, thread.sid)) {
    return { ok: true, evidence: { session: thread.sid, name: 'Robin', run: S.runId } };
  }
  if (step.id === 'switch' && timelineShows(win, main.sid)) {
    return { ok: true, evidence: { session: main.sid, name: 'Robin', other: thread.sid } };
  }
  if (step.id !== 'popout') return null;
  if (P.popoutShown(S.runId) === thread.sid) return { ok: true, evidence: { window: thread.sid, run: S.runId } };
  if ((phone() || blocked) && (timelineShows(win, thread.sid) || activeAgentTab[P.PID] === thread.sid)) {
    return { ok: true, evidence: { session: thread.sid, no_window: phone() ? 'phone' : 'blocked' } };
  }
  return null;
}
