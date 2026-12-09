// Under the Autopilot block: the dates that hold a campaign's posts whether
// Autopilot is on or off. A campaign started under the old flow still has a
// term, and Renew lives here; a passed plan end date says so and links to the
// field that fixes it. Renewing is the person's passcode-gated action.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const dayOf = (iso) => new Date(`${String(iso).slice(0, 10)}T00:00:00`);
  const longDay = (iso) => (iso ? new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' }).format(dayOf(iso)) : 'no end');
  const termEnded = (camp) => !!camp.term?.ends && dayOf(camp.term.ends).getTime() <= Date.now();
  // The server counts a term's end day as a day that still posts: it holds from the
  // end of that day, in UTC (mc/desk_autopilot.py _end_refusal).
  const today = () => new Date().toISOString().slice(0, 10);
  const endDay = (camp) => String(camp.term?.ends || '').slice(0, 10);
  const over = (camp) => !!endDay(camp) && endDay(camp) < today();
  const lastDay = (camp) => !!endDay(camp) && endDay(camp) === today();

  // The next term as the old Launch page drew it: it starts where this one ends
  // and runs to the goal deadline or the longest term. Live, the server's own
  // answer replaces it.
  function nextTerm(camp) {
    const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    const starts = dayOf(camp.term.ends);
    const ends = new Date(starts);
    ends.setDate(ends.getDate() + window.DeskV1Kit.MAX_TERM_DAYS);
    const deadline = camp.goal?.deadline ? dayOf(camp.goal.deadline) : null;
    const last = deadline && deadline < ends ? deadline : ends;
    if (!(last > starts)) return null;
    return { index: (camp.term.index || 1) + 1, starts: iso(starts), ends: iso(last), post_cap: camp.term.post_cap ?? null };
  }

  // The server refuses to renew over limits raised since the last approval, so
  // those are named first and approved by the same confirmed action.
  function renew(camp, paint) {
    const raised = window.DeskV1LimitsDiff.raised(camp).filter((row) => row.key !== 'term_ends');
    // A campaign approved before approvals were kept has none on file: the server
    // will not renew it until its limits are approved, so that is done first, here,
    // by the same passcode-protected action a raised limit uses.
    const unapproved = !camp.approval?.bounds;
    const next = nextTerm(camp);
    if (!next) { window.DeskV1Kit.toast('The goal deadline has passed, so there is no next term to renew.'); return; }
    const go = () => {
      const before = { term: camp.term, terms: camp.terms, approval: camp.approval, approvals: camp.approvals };
      window.DeskV1Store.write({
        label: `Renewed “${camp.plan.title || 'this campaign'}”: term ${next.index}`,
        irreversible: true,
        apply: () => {
          camp.terms = (before.terms?.length ? before.terms : [before.term]).concat([next]);
          camp.term = next;
          const bounds = window.deskV1CampaignBounds(camp);
          camp.approval = { bounds, bounds_hash: window.DeskV1Kit.computeBoundsHash(bounds), at: new Date().toISOString(), term: next.index };
          camp.approvals = (before.approvals || (before.approval ? [before.approval] : [])).concat([camp.approval]);
          paint();
        },
        unapply: () => Object.assign(camp, before),
        repaint: paint,
        request: async () => {
          // The bounds already saved are what is approved: resubmitting the plan would let
          // the server repair a shorter term before the first passcode is accepted.
          if (raised.length || unapproved) await window.deskV1CampaignAction(camp, 'approve');
          const out = await window.deskV1CampaignAction(camp, 'renew');
          paint();
          return out;
        },
      });
    };
    if (!raised.length && !unapproved) { go(); return; }
    window.DeskV1Kit.openConfirmSheet({
      title: `Renew “${camp.plan.title || 'this campaign'}”?`,
      body: raised.length
        ? `Limits were raised since you last approved them: ${window.DeskV1LimitsDiff.text(raised)}. Renewing approves them too.`
        : 'None of this campaign’s limits have been approved yet. Renewing approves its current limits too.',
      confirmLabel: 'Renew term',
      onConfirm: go,
    });
  }

  function mount(host, camp, paint) {
    if (!host) return;
    const ended = window.DeskV1CampaignEnded.endedOn(camp);
    const open = !['completed', 'archived'].includes(camp.state);
    const term = open && ['active', 'paused'].includes(camp.state) ? camp.term : null;
    if (!open || (!term && !ended)) { host.innerHTML = ''; return; }
    const due = termEnded(camp);
    const termHTML = !term ? '' : `<p class="dc-ap-note" data-launch-term>Term ${esc(term.index || 1)}: ${esc(longDay(term.starts))} to ${esc(longDay(term.ends))}</p>
      ${ended ? '' : camp.autopilot?.enabled
    ? `<p class="dc-ap-note" data-ap-renew-note>${over(camp) ? 'This term has ended, so posts wait. ' : lastDay(camp) ? 'Today is the last day of this term: posts go out through the end of today. ' : ''}Turn Autopilot off to renew a term.</p>`
    : `<div class="dc-ap-actions"><button type="button" class="btn-secondary" data-renew-term ${due ? '' : 'disabled'}>Renew term</button></div>
        ${due ? (lastDay(camp) ? '<p class="dc-ap-note" data-ap-last-day>Today is the last day of this term: posts go out through the end of today.</p>' : '')
    : `<p class="dc-ap-note">Renew opens when this term ends, ${esc(longDay(term.ends))}.</p>`}`}`;
    host.innerHTML = `${ended ? `<p class="dc-ap-note" data-launch-ended>${esc(window.DeskV1CampaignEnded.message(ended))}</p>
      <div class="dc-ap-actions">${window.DeskV1CampaignEnded.buttonHTML(camp.id)}</div>` : ''}${termHTML}`;
    window.DeskV1CampaignEnded.bind(host);
    const button = host.querySelector('[data-renew-term]');
    if (button && !button.disabled) button.onclick = () => renew(camp, paint);
  }

  window.DeskV1CampaignTerm = { mount };
})();
