// Calendar time edits use the same version write from the board and composer.
(function () {
  const { versionWhen: _versionWhen, userTz: _userTz, fmtTime: _fmtTime, dayKey: _dayKey } = window.DeskV1CalendarDates;
  const { findVersion: _findFamilyVersion } = window.DeskV1CalendarCard;
  const _fx = () => window.DeskV1Store.state();
  const _live = () => window.DeskV1Store.live();
  const _api = (...args) => window.DeskV1Store.api(...args);
  const _toast = (message) => window.DeskV1Kit.toast(message);
  const _versionUrl = (pieceId, versionId) => '/api/desk/pieces/' + encodeURIComponent(pieceId) + '/versions/' + encodeURIComponent(versionId);
  const _queuePiece = (pieceId, fn) => window.deskV1QueuePiece(pieceId, fn);

  function _approvalDayKey(version) {
    if (version.state !== 'scheduled') return null;
    const when = _versionWhen(version);
    return when ? _dayKey(when) : null;
  }

  const _SENT_STATES = ['sending', 'submitted', 'verified_published', 'you_reported', 'unknown_outcome', 'failed'];
  // Returns false only when the change was REFUSED (the caller says so); a user
  // who cancels the approval prompt chose that, so it is not a failure. Accepted
  // writes return their promise so the composer can report persistence failures.
  function _reschedule(found, newWhen, repaintCalendar) {
    const { family, version } = found;
    const live = _live();
    if (live && _SENT_STATES.includes(version.state)) {
      _toast(`"${family.title}" is already ${String(version.state).replace(/_/g, ' ')}; its time cannot be changed.`);
      return false;
    }
    const priorIso = version.publishedAt || version.publishAt || null;
    const priorSchedule = (_fx().calendarSchedule || {})[version.id];
    const priorState = version.state;
    const priorApproved = version.approved;
    const approvalKey = _approvalDayKey(version);
    // A cleared schedule no longer has an approved day to compare against.
    const movingOutsideWindow = version.state === 'scheduled' && (!approvalKey || approvalKey !== _dayKey(newWhen));

    if (movingOutsideWindow) {
      const proceed = window.confirm('Moving this needs approval again — continue?');
      if (!proceed) return true;
    }

    const label = `Moved "${family.title}" to ${_fmtTime(newWhen)} · ${new Intl.DateTimeFormat(undefined, { timeZone: _userTz(), month: 'short', day: 'numeric' }).format(newWhen)}`;
    const repaint = () => {
      repaintCalendar();
      if (typeof window.deskV1PieceRepaint === 'function') window.deskV1PieceRepaint();
    };
    // Live, the only fields sent are the time and, when it leaves its approved
    // day, `needs_review` (withdrawing the approval). It never asks for
    // `approved` or `scheduled`: the server refuses that on this route and the
    // approve route is a human action elsewhere.
    const body = { scheduled_at: newWhen.toISOString() };
    if (movingOutsideWindow) body.state = 'needs_review';
    const priorBody = { scheduled_at: live ? (version.publishAt || null) : priorIso };
    return window.DeskV1Store.write({
      label,
      apply: () => {
        const iso = newWhen.toISOString();
        if (live) version.publishAt = iso;
        else if (version.publishedAt) version.publishedAt = iso;
        else if (version.publishAt) version.publishAt = iso;
        else { window.DeskV1Store.state().calendarSchedule = window.DeskV1Store.state().calendarSchedule || {}; window.DeskV1Store.state().calendarSchedule[version.id] = iso; }
        if (movingOutsideWindow) { version.state = 'needs_review'; if (live) version.approved = null; }
        repaint();
      },
      unapply: () => {
        if (live) {
          if (priorBody.scheduled_at) version.publishAt = priorBody.scheduled_at; else delete version.publishAt;
          version.approved = priorApproved;
        } else if (version.publishedAt) version.publishedAt = priorIso;
        else if (version.publishAt) version.publishAt = priorIso;
        else if (priorSchedule !== undefined) window.DeskV1Store.state().calendarSchedule[version.id] = priorSchedule;
        else if (window.DeskV1Store.state().calendarSchedule) delete window.DeskV1Store.state().calendarSchedule[version.id];
        version.state = priorState;
      },
      repaint,
      request: () => _queuePiece(family.id, () => _api('PATCH', _versionUrl(family.id, version.id), body)),
      undoRequest: () => _queuePiece(family.id, () => _api('PATCH', _versionUrl(family.id, version.id), priorBody)),
      // A withdrawn approval cannot be restored by this route (only a human
      // approve can set it), so there is nothing honest for Undo to do.
      irreversible: movingOutsideWindow ? () => `${label}. Its approval was withdrawn; review it again before it goes out.` : undefined,
    });
  }

  // R2-7 (§4.3): the piece page's Versions rows edit a version's publish time
  // through THIS command — one value, two views — so the approval-window gate
  // and the Undo toast are the calendar's own, not a second copy. A version's
  // instant for display is `deskV1CalendarVersionWhen`.
  function deskV1CalendarRescheduleVersion(versionId, newWhen, repaint) {
    const found = _findFamilyVersion(versionId);
    if (!found) return false;
    const campaign = (_fx().campaigns || []).find((c) => c.id === found.family.campaignId);
    if (isNaN(newWhen) || (!campaign && found.family.campaignId)) return false;
    if (!campaign && !['drafting', 'needs_review'].includes(found.version.state)) return false;
    return _reschedule(found, newWhen, repaint || (() => {}));
  }
  function deskV1CalendarVersionWhen(version) { return _versionWhen(version); }

  window.deskV1CalendarRescheduleVersion = deskV1CalendarRescheduleVersion;
  window.deskV1CalendarVersionWhen = deskV1CalendarVersionWhen;
})();
