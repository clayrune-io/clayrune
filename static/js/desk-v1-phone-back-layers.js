// What the phone's Back puts away before it steps a Desk page.
//
// desk-v1-phone-back.js keeps the stack and asks these in order; each answer is
// the control the person would have used, so Back never does more than that
// control (a passcode prompt is cancelled, never confirmed). Without these a
// Back with one of them open closed the whole Desk.
(function () {
  const back = window.DeskV1PhoneBack;
  if (!back) return;
  const press = (selector) => {
    const button = document.querySelector(selector);
    return button ? () => button.click() : null;
  };

  // The agent's chat window floats above everything else on the page and is
  // not a registered window: it is in the page only while it is open.
  back.layer(() => press('.desk-v1-agent-window [data-chat-close]'));

  // The library picker (Pick from library) is an overlay over the page and
  // anything that opened it, so it is asked before them.
  back.layer(() => press('[data-lp] [data-lp-close]'));

  // Over the Desk page, innermost first: the Expand dialog, then the small
  // sheets and popovers that hang off the calendar, then the Unscheduled sheet
  // they sit on.
  back.layer(() => press('dialog[data-story-dialog][open] [data-story-close]'));
  back.layer(() => press('dialog[data-composer-media-picker][open] [data-cm-close]'));
  back.layer(() => press('dialog[data-what-add-modal][open] [data-what-modal-close]'));
  back.layer(() => document.querySelector('[data-cal-detail]') && (() => window.DeskV1CalendarDetail.close()));
  back.layer(() => press('[data-cal-preview] [data-cal-preview-close]'));
  back.layer(() => press('[data-cal-tray-picker] [data-cal-tray-cancel]'));
  back.layer(() => press('.dc-tray[data-sheet] [data-home-tray-close]'));

  // The passcode prompt is a window opened over the Desk. Back cancels it.
  back.windowLayer((id) => (id.startsWith('__human-proof-') ? () => window._hpCancel(id) : null));
})();
