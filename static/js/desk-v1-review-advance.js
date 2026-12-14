// Desk v1 review: where the screen goes after a post is approved.
//
// Approving used to leave the person on the post they had just approved: either a
// small result panel with a quiet "Continue" link, or (when the Desk repainted
// while the passcode prompt was open) the approved post's old review, Approve
// button and all. Ron approved, saw the same screen, and only after a few tries
// realised it was the same post. Now a successful approve moves on:
//
//   - to the next post in the To review queue, in the order that queue shows;
//   - with none left, back to where the review was opened from;
//   - with a toast that says what was approved, when it goes out, and what is next.
//
// This file only decides where to go and says so. Approving is still the human's
// click through the passcode prompt in desk-v1-review.js; nothing here calls the
// approve route, and a refused or cancelled approve never reaches it.
(function () {
  const TOAST_KEY = 'desk-review-advance';
  // After these the person has nothing more to read on the review screen. A held,
  // failed or unknown-outcome answer is not one of them: its reason (nothing was
  // posted, check the account) is the answer, so the result panel keeps it.
  const MOVED_ON = ['scheduled', 'approved', 'submitted', 'verified_published'];

  const state = () => window.DeskV1Store.state();
  const marks = () => window.DeskV1AutopilotMarks;

  function find(versionId) {
    for (const family of (state().families || [])) {
      const version = (family.versions || []).find((row) => row.id === versionId);
      if (version) return { family, version };
    }
    return null;
  }

  // Every post the To review queue lists that the review screen can open, in the
  // order the queue shows them (by time, then creation), across all campaigns.
  function order() {
    const queue = window.DeskV1ReviewQueue;
    if (!queue || !marks()) return null;
    return queue.items(state(), { excludedCampaigns: new Set(), excludedAccounts: new Set() })
      .filter((item) => marks().reviewable(item.version)).map((item) => item.version.id);
  }

  // The queue as it stands now. Taken BEFORE the approve: afterwards the approved
  // post has left the queue and its place in it is gone.
  function snapshot() {
    try { return order() || []; } catch (e) {
      console.log(`[desk-review-advance] reading the queue failed: ${e && e.message ? e.message : e}`);
      return [];
    }
  }

  // The next post after `approvedId`: what followed it in the queue, else what was
  // before it, else anything new in the queue.
  function nextAfter(before, approvedId) {
    const left = new Set(order() || []);
    left.delete(approvedId);
    const at = before.indexOf(approvedId);
    const ring = at < 0 ? before : [...before.slice(at + 1), ...before.slice(0, at)];
    const id = ring.find((candidate) => left.has(candidate)) || [...left][0];
    return id ? find(id) : null;
  }

  function whenText(iso) {
    const cfg = (typeof _globalConfig !== 'undefined' && _globalConfig) || {};
    try {
      return new Intl.DateTimeFormat(undefined, {
        timeZone: cfg.user_timezone || undefined,
        weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
      }).format(new Date(iso));
    } catch (e) { return iso; }
  }

  // What the server stored for the approve, in the words of the toast.
  function outcome(version) {
    switch (version.state) {
      case 'scheduled': {
        const when = version.publishAt ? `scheduled ${whenText(version.publishAt)}` : 'scheduled';
        // The result panel used to carry this warning; a scheduled post that will be
        // held is not one to move away from in silence.
        const channel = (state().channels || []).find((c) => c.id === version.channelId);
        const pub = channel && channel.publish;
        return pub && pub.unattended_ok === false
          ? `${when}, but it will be HELD then: the vault entry ${pub.secret} does not allow unattended use. Allow it in the Vault, or approve this one now instead`
          : when;
      }
      case 'verified_published': return 'published';
      case 'submitted': return 'sent, awaiting confirmation';
      case 'approved': return version.manual ? 'publishing task created, your turn to post it' : 'approved, the publisher picks it up within a minute';
      default: return version.state;
    }
  }

  const titleOf = (family) => family.title || 'Untitled post';

  function say(approved, next, openTask) {
    const tail = next ? `Next: ${titleOf(next.family)}.` : 'All reviewed.';
    const message = `Approved: ${titleOf(approved.family)}, ${outcome(approved.version)}. ${tail}`;
    if (openTask && typeof window.showActionToast === 'function') {
      window.showActionToast(window.esc ? window.esc(message) : message,
        [{ label: 'Open the task', primary: true, onclick: openTask }], { key: TOAST_KEY, autoDismissMs: 20000 });
    } else if (window.DeskV1Kit) {
      window.DeskV1Kit.toast(message, { key: TOAST_KEY, durationMs: 9000 });
    }
  }

  // Called once the approve came back OK, with the queue as `snapshot()` saw it
  // before. Returns true when it took charge of the screen (moved on, went back, or
  // found the person already elsewhere) so the review must not paint over it, false
  // when the answer needs the review's own result panel.
  function moveOn(before, approvedId) {
    try {
      const approved = find(approvedId);
      if (!approved || !MOVED_ON.includes(approved.version.state)) return false;
      const here = window.DeskV1Review && window.DeskV1Review.reviewing();
      const next = nextAfter(before, approvedId);
      const task = window.DeskV1PublishingTasks.pending(approved.version)
        ? () => window.deskV1Nav('review', { campaignId: approved.family.campaignId, versionId: approvedId, resultVersionId: approvedId })
        : null;
      // Still looking at the approved post: move. Anywhere else (they stepped on, or
      // left, while the passcode prompt was open), the screen is theirs: say it, stay put.
      if (here && here.version.id === approvedId) {
        if (task) {
          window.deskV1PatchParams({ campaignId: approved.family.campaignId, versionId: approvedId, resultVersionId: approvedId });
          window.deskV1Render();
          return true;
        }
        if (next) {
          window.deskV1PatchParams({ campaignId: next.family.campaignId, versionId: next.version.id, resultVersionId: undefined });
          window.deskV1Render();
        } else {
          window.DeskV1Review.leave();
          window.deskV1Back();
        }
      }
      say(approved, next, task);
      return true;
    } catch (e) {
      console.log(`[desk-review-advance] moving on failed: ${e && e.message ? e.message : e}`);
      return false;
    }
  }

  window.DeskV1ReviewAdvance = { snapshot, moveOn };
})();
