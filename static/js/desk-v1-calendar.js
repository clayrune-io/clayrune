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

  const _APPROVED_STATES = ['approved', 'scheduled'];
  const _SENT_STATES = ['sending', 'submitted', 'verified_published', 'you_reported', 'unknown_outcome', 'not_posted', 'failed'];
  // Returns false only when the change was REFUSED (the caller says so). Accepted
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
    const priorManual = version.manual;
    // A person's move keeps the approval, on any day (mc/desk_schedule_rule.py).
    const approved = _APPROVED_STATES.includes(priorState);
    const was = _versionWhen(version);
    const otherDay = approved && (!was || _dayKey(was) !== _dayKey(newWhen));
    // The server refuses a past or empty time on an approved post, so a move away
    // from one has nothing for Undo to go back to.
    const noWayBack = approved && !(was && was > new Date());

    const label = `Moved "${family.title}" to ${_fmtTime(newWhen)} · ${new Intl.DateTimeFormat(undefined, { timeZone: _userTz(), month: 'short', day: 'numeric' }).format(newWhen)}${otherDay ? '. Still approved' : ''}`;
    const repaint = () => {
      repaintCalendar();
      if (typeof window.deskV1PieceRepaint === 'function') window.deskV1PieceRepaint();
    };
    // Live, the only field sent is the time. It never asks for `approved` or
    // `scheduled`: the server refuses that on this route and sets the state itself.
    const body = { scheduled_at: newWhen.toISOString() };
    const priorBody = { scheduled_at: live ? (version.publishAt || null) : priorIso };
    // The reply carries the server's own state and stamp for the moved version.
    const send = async (patch) => {
      const saved = await _api('PATCH', _versionUrl(family.id, version.id), patch);
      const mine = saved?.versions?.find((v) => v.id === version.id);
      if (mine) Object.assign(version, { state: mine.state, approved: mine.approved, approvalDigest: mine.approvalDigest, manual: mine.manual });
    };
    const written = window.DeskV1Store.write({
      label,
      apply: () => {
        const iso = newWhen.toISOString();
        if (live) version.publishAt = iso;
        else if (version.publishedAt) version.publishedAt = iso;
        else if (version.publishAt) version.publishAt = iso;
        else { window.DeskV1Store.state().calendarSchedule = window.DeskV1Store.state().calendarSchedule || {}; window.DeskV1Store.state().calendarSchedule[version.id] = iso; }
        if (approved) { version.state = 'scheduled'; delete version.manual; }
        repaint();
      },
      unapply: () => {
        if (live) {
          if (priorBody.scheduled_at) version.publishAt = priorBody.scheduled_at; else delete version.publishAt;
          version.approved = priorApproved;
          version.manual = priorManual;
        } else if (version.publishedAt) version.publishedAt = priorIso;
        else if (version.publishAt) version.publishAt = priorIso;
        else if (priorSchedule !== undefined) window.DeskV1Store.state().calendarSchedule[version.id] = priorSchedule;
        else if (window.DeskV1Store.state().calendarSchedule) delete window.DeskV1Store.state().calendarSchedule[version.id];
        version.state = priorState;
      },
      repaint,
      request: () => _queuePiece(family.id, () => send(body)),
      undoRequest: () => _queuePiece(family.id, () => send(priorBody).then(repaint)),
      irreversible: noWayBack ? () => label : undefined,
    });
    // Moves are quiet; one that carries an approval to another day says so.
    if (otherDay && !noWayBack) written.then((r) => { if (r.ok) window.DeskV1CalendarResubmit.confirm(label); });
    return written;
  }

  // R2-7 (§4.3): the piece page's Versions rows edit a version's publish time
  // through THIS command — one value, two views — so the approved-post rule
  // and the Undo toast are the calendar's own, not a second copy. A version's
  // instant for display is `deskV1CalendarVersionWhen`.
  function deskV1CalendarRescheduleVersion(versionId, newWhen, repaint) {
    const found = _findFamilyVersion(versionId);
    if (!found) return false;
    const campaign = (_fx().campaigns || []).find((c) => c.id === found.family.campaignId);
    if (isNaN(newWhen) || (!campaign && found.family.campaignId)) return false;
    if (!campaign && !['drafting', 'needs_review', ..._APPROVED_STATES].includes(found.version.state)) return false;
    return _reschedule(found, newWhen, repaint || (() => {}));
  }
  function deskV1CalendarVersionWhen(version) { return _versionWhen(version); }

  window.deskV1CalendarRescheduleVersion = deskV1CalendarRescheduleVersion;
  window.deskV1CalendarVersionWhen = deskV1CalendarVersionWhen;
})();
