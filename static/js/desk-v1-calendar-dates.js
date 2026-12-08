// Date placement, display, and range construction for both Desk calendars.
(function () {
  const _fx = () => window.DeskV1Store.state();

  // A version's calendar instant, in priority order: its own scheduled/
  // published field, T4's own additive fixture section (planned-only gap
  // fill, see desk-v1-fixtures.js), then T3's review-detail whenISO (the
  // same "when" the full-width review's right rail already shows — reusing
  // it here keeps the two surfaces honest about the same piece). No date
  // anywhere means no chip: never invented (MET-01's "never fake it" spirit).
  function _versionWhen(version) {
    const iso = version.publishedAt || version.publishAt
      || (_fx().calendarSchedule || {})[version.id]
      || ((_fx().reviewDetail || {})[version.id] || {}).whenISO;
    if (!iso) return null;
    const d = new Date(iso);
    return isNaN(d) ? null : d;
  }

  // ── timezone (ground rule: user_timezone, empty = host tz). Same local
  // pattern T3 established (no shared kit helper exists yet — "a later
  // ticket can promote it"; this is that later ticket needing one too, but
  // promoting it means editing desk-v1-kit.js, T0b's own hot file, which
  // this ticket's file list doesn't include — stays local here as well). ──
  function _userTz() {
    const cfg = (typeof _globalConfig !== 'undefined' && _globalConfig) || {};
    return cfg.user_timezone || undefined;
  }
  function _fmtTime(d) {
    try {
      return new Intl.DateTimeFormat(undefined, { timeZone: _userTz(), hour: 'numeric', minute: '2-digit' }).format(d);
    } catch (e) { return ''; }
  }
  // Y-M-D in the configured tz — used to decide WHICH day column an instant
  // belongs to and whether it's "today", so a chip lands on the calendar day
  // the user would actually call today even when that differs from the host
  // machine's date (A14). The grid's own week/month boundaries are still
  // walked in host-local steps (matching every other date-nav control in
  // this codebase, e.g. schedule-calendar.js's `_scalStartOfWeek`) — full
  // tz-native week arithmetic is out of scope here; only placement/labels
  // are tz-aware. Documented as a deliberate scope line, not a silent gap.
  function _dayKey(d) {
    try {
      const parts = new Intl.DateTimeFormat('en-CA', { timeZone: _userTz(), year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(d);
      const get = (t) => (parts.find((p) => p.type === t) || {}).value;
      return `${get('year')}-${get('month')}-${get('day')}`;
    } catch (e) {
      return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    }
  }
  function timeOn(day, time) {
    const local = new Date(day + 'T' + time);
    const timeZone = _userTz();
    if (!timeZone) return local;
    try {
      const format = new Intl.DateTimeFormat('en-US', { timeZone, timeZoneName: 'shortOffset' });
      const utc = new Date(day + 'T' + time + 'Z');
      const zoned = (instant) => {
        const offset = format.formatToParts(instant).find((part) => part.type === 'timeZoneName').value;
        if (offset === 'GMT') return utc;
        const [, sign, hours, minutes = '00'] = offset.match(/^GMT([+-])(\d{1,2})(?::(\d{2}))?$/);
        return new Date(`${day}T${time}:00${sign}${hours.padStart(2, '0')}:${minutes}`);
      };
      // Check the offset at the resulting instant, including DST transition days.
      return zoned(zoned(utc));
    } catch {
      return local;
    }
  }
  function _weekdayShort(d) {
    try { return new Intl.DateTimeFormat(undefined, { timeZone: _userTz(), weekday: 'short' }).format(d); }
    catch (e) { return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d.getDay()]; }
  }
  function _isWeekend(d) {
    try {
      const w = new Intl.DateTimeFormat('en-US', { timeZone: _userTz(), weekday: 'short' }).format(d);
      return w === 'Sat' || w === 'Sun';
    } catch (e) { const w = d.getDay(); return w === 0 || w === 6; }
  }

  // ── day-bucket skeleton — reuses schedule-calendar.js's `scalBuildRange`
  // (docs/desk_v1_r0_plan.md T4: "reuse helpers only ... range/label
  // (:146,:414)"). Called with an EMPTY schedules array so none of that
  // file's cron/interval/daily expansion ever runs — the schedules loop
  // (:155-202) short-circuits immediately, and what comes back is exactly
  // the `{date, items:[]}` skeleton (:147-152) this view needs, built once
  // instead of reimplemented.
  //
  // `_scalRangeLabel` (:414) and `_scalBindSwipe` (:868) are NOT reused: both
  // read/drive schedule-calendar's OWN module-level `schedCalView`/
  // `schedCalAnchor` state (`_scalBindSwipe` calls that file's `scalShift`
  // directly, hardcoded, not a caller-supplied callback), and neither is
  // exported for outside use. Calling them from here would either do nothing
  // (unexported) or silently move the unrelated Scheduled-Tasks calendar's
  // own view out from under it — a shared-state hazard, not a clean reuse.
  // This file has its own small range-label formatter and its own swipe
  // binding below, same technique, no shared state.
  function _rangeDays(st, weekStart = 1) {
    const count = st.view === 'month'
      ? new Date(st.anchor.getFullYear(), st.anchor.getMonth() + 1, 0).getDate()
      : 7;
    const start = st.view === 'month'
      ? new Date(st.anchor.getFullYear(), st.anchor.getMonth(), 1)
      : (() => { const d = new Date(st.anchor); d.setDate(d.getDate() - (d.getDay() - weekStart + 7) % 7); return d; })();
    if (typeof window.scalBuildRange === 'function') return window.scalBuildRange([], start, count).days;
    const days = [];
    for (let i = 0; i < count; i++) { const d = new Date(start); d.setDate(d.getDate() + i); days.push({ date: d, items: [] }); }
    return days;
  }
  function _rangeLabel(days, view) {
    const first = days[0].date, last = days[days.length - 1].date;
    if (view === 'month') return new Intl.DateTimeFormat(undefined, { timeZone: _userTz(), month: 'long', year: 'numeric' }).format(first);
    const optMD = { timeZone: _userTz(), month: 'short', day: 'numeric' };
    const sameMonth = _dayKey(first).slice(0, 7) === _dayKey(last).slice(0, 7);
    const a = new Intl.DateTimeFormat(undefined, optMD).format(first);
    const b = new Intl.DateTimeFormat(undefined, sameMonth ? { timeZone: _userTz(), day: 'numeric' } : optMD).format(last);
    return `${a} – ${b}`;
  }

  function _monthCellsFlat(days, weekStart = 1) {
    const first = days[0].date;
    const wd = first.getDay();
    const lead = (wd - weekStart + 7) % 7;
    const flat = new Array(lead).fill(null).concat(days);
    while (flat.length % 7 !== 0) flat.push(null);
    return flat;
  }

  window.DeskV1CalendarDates = {
    versionWhen: _versionWhen, userTz: _userTz, fmtTime: _fmtTime, dayKey: _dayKey, timeOn, noonOn: (day) => timeOn(day, '12:00'),
    weekdayShort: _weekdayShort, isWeekend: _isWeekend, rangeDays: _rangeDays,
    rangeLabel: _rangeLabel, monthCells: _monthCellsFlat,
  };
})();
