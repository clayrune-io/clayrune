// Which campaign limits a change raises, old -> new. The Autopilot block and the
// limit editors say this before saving, because the server turns Autopilot off
// when a limit goes up.
//
// `diff` mirrors mc/desk.py bounds_widen dimension by dimension (the server is the
// authority). tests/test_desk_reapproval_parity.py pins the two together.
(function () {
  function _idOf(a) { return typeof a === 'string' ? a : a && a.channel_id; }
  function _ms(s) { return new Date(s).getTime(); }
  function _money(n) { return `$${(Math.round(n * 100) / 100).toFixed(2).replace(/\.00$/, '')}`; }
  function _date(s) {
    const d = /^\d{4}-\d{2}-\d{2}$/.test(String(s)) ? new Date(`${s}T00:00:00`) : new Date(s);
    if (Number.isNaN(d.getTime())) return String(s);
    try { return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' }).format(d); } catch (e) { return String(s); }
  }

  // The widened limits between two bounds objects (`window.deskV1CampaignBounds`
  // shape), as rows { key, label, from, to }. `nameOf` turns an account id into
  // what the person calls it.
  function diff(prev, next, nameOf) {
    prev = prev || {}; next = next || {};
    const name = nameOf || ((id) => id);
    const rows = [];
    const prevIds = (prev.accounts || []).map(_idOf);
    const nextIds = (next.accounts || []).map(_idOf);
    if (nextIds.some((id) => !prevIds.includes(id))) {
      rows.push({ key: 'accounts', label: 'Accounts', from: prevIds.map(name).join(', ') || 'none', to: nextIds.map(name).join(', ') });
    }
    const pc = prev.cadence || {}; const nc = next.cadence || {};
    if (pc.per_week != null && (nc.per_week == null || nc.per_week > pc.per_week)) {
      rows.push({ key: 'per_week', label: 'Posts a week', from: String(pc.per_week), to: nc.per_week == null ? 'no limit' : String(nc.per_week) });
    }
    if (pc.min_gap_h && (!nc.min_gap_h || nc.min_gap_h < pc.min_gap_h)) {
      rows.push({ key: 'min_gap_h', label: 'Minimum gap', from: `${pc.min_gap_h}h`, to: nc.min_gap_h ? `${nc.min_gap_h}h` : 'no gap' });
    }
    const pe = prev.end || {}; const ne = next.end || {};
    if (pe.date && (!ne.date || _ms(ne.date) > _ms(pe.date))) {
      rows.push({ key: 'end_date', label: 'End date', from: _date(pe.date), to: ne.date ? _date(ne.date) : 'no end date' });
    }
    if (pe.post_cap != null && (ne.post_cap == null || ne.post_cap > pe.post_cap)) {
      rows.push({ key: 'post_cap', label: 'Post cap', from: String(pe.post_cap), to: ne.post_cap == null ? 'no cap' : String(ne.post_cap) });
    }
    const pt = prev.term || {}; const nt = next.term || {};
    if (pt.ends && (!nt.ends || _ms(nt.ends) > _ms(pt.ends))) {
      rows.push({ key: 'term_ends', label: 'Term ends', from: _date(pt.ends), to: nt.ends ? _date(nt.ends) : 'no end' });
    }
    const pb = prev.budget || {}; const nb = next.budget || {};
    if ((nb.amount || 0) > (pb.amount || 0)) {
      rows.push({ key: 'budget', label: 'Budget', from: _money(pb.amount || 0), to: _money(nb.amount || 0) });
    } else if (pb.source === 'own' && nb.source === 'project') {
      rows.push({ key: 'budget', label: 'Budget', from: 'this campaign\'s own', to: 'the project pool' });
    }
    return rows;
  }

  function _channelName(id) {
    const list = (window.DeskV1Store && window.DeskV1Store.state().channels) || [];
    const ch = list.find((c) => c.id === id);
    return (ch && (ch.label || ch.identity)) || id;
  }

  // What the campaign now holds against what was last saved on the server.
  function raised(camp) {
    const ap = camp && camp.approval;
    if (!ap || !ap.bounds || typeof window.deskV1CampaignBounds !== 'function') return [];
    return diff(ap.bounds, window.deskV1CampaignBounds(camp), _channelName);
  }

  const text = (rows) => rows.map((r) => `${r.label} ${r.from} to ${r.to}`).join(', ');

  // For an editor outside the Autopilot block: `next` is the campaign as it
  // would be saved, `saved` the bounds as they were just before this edit (an
  // editor that has already changed the campaign passes what it held). The server
  // measures a raise against what is saved, not against the first approval: 5 a
  // week, lowered to 1, then set to 3 is a raise. While Autopilot is on, a raise
  // asks before `go` runs.
  function guard(camp, next, go, back, saved) {
    const base = camp.autopilot?.enabled ? (saved || window.deskV1CampaignBounds(camp)) : null;
    const rows = base ? diff(base, window.deskV1CampaignBounds(next), _channelName) : [];
    if (!rows.length) return go();
    window.DeskV1Kit.openConfirmSheet({
      title: 'This turns Autopilot off',
      body: `You are raising a limit (${text(rows)}). Saving turns Autopilot off until you activate it again.`,
      confirmLabel: 'Save and turn Autopilot off',
      cancelLabel: 'Keep the old limit',
      onConfirm: go,
      onDecline: back,
    });
    // Saving a raise takes a person's click or tap (desk-v1-pointer-only.js).
    const accept = [...document.querySelectorAll('[data-confirm-accept]')].pop();
    window.DeskV1PointerOnly.bind(accept, accept.onclick);
    return undefined;
  }

  window.DeskV1LimitsDiff = { diff, raised, text, guard };
})();
