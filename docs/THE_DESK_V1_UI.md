# The Desk v1 — implementation instructions

**For:** the local coding agent (Claude Code) working in `mission-control`.
**Authority:** `uploads/Clayrune_The_Desk_Specification_v1.0.docx` (copy it into the repo as `docs/THE_DESK_SPEC_v1.md`) owns behavior, permissions, lifecycles and data. **This document owns the UI and the order of work.** Where they disagree, the spec wins and you should flag the conflict.
**Design reference:** `Simplified Dashboard.dc.html`, **Turn 12** (12a–12f) plus the parts of **Turn 11** kept by Turn 12: Home + shelves (11a), and video intake (11d, with 12d's cost fixes). **Superseded, don't build:** Turn 9 (Board/Queue/Ledger, Release soft-lock, workflow chip), Turn 10's tab set and form-style composer, Turn 11's connected-graph board (11b).
**Replaces:** `THE_DESK_UI_BRIEF.md` (Turn 9). Keep that file for history, but mark it superseded at the top.

---

## 0. Before writing code (required)

1. **Map what exists** into `docs/desk_v1_gap_map.md`: `mc/desk.py`, `mc/blueprints/desk_routes.py`, `/api/desk/*`, `mc/desk_brief.py`, `desk.record_edit`, `static/js/desk.js`, `schedule-calendar.js`, the scheduler, persona/Bench store, credential service, and existing publication records. For each spec entity (§13 DAT-01), note: *exists / partial / missing*, with file + line.
2. **Don't break the current Desk.** Build v1 behind a feature flag `desk_v1` (settings, default off). Legacy views stay read-only when the flag is on (MIG-04). Only one publication worker is ever active.
3. **Theme tokens only** (`--bg`, `--surface2/3`, `--border2`, `--accent`, `--text`, `--text-dim`, `--green-text`, `--amber-text`, `--red-text`). The mockup's cream hexes are illustrative. Dark and cream themes must both pass.
4. **Reuse the chat pieces** from `docs/CONVERSATION_REDESIGN_ACTION_PLAN.md` (bubbles, typing dots, quick-reply chips, composer). Import them; don't fork.
5. **Status is glyph + word, always** (UX-01). Colour only reinforces. The fixed vocabulary is in §9.

---

## 1. Information architecture

```
Desk Home (C13a–b)
 ├─ Calendar                  → dated posts across campaigns, Week · Month · List
 ├─ Unscheduled               → undated posts grouped by campaign, with Place…
 ├─ To review / Time passed   → oldest-first lists across all dates
 ├─ Archived                  → archived and skipped posts with Restore and Delete
 ├─ Campaign rail arrows     → existing campaign page
 ├─ New post / New campaign  → calendar composer / campaign label sheet
 └─ Campaign table           → campaign status, progress and actions

Campaign drawer (11b)
 +-- Label, dates, counts and campaign lifecycle
 +-- Brief, Goal, Campaign accounts, Limits, Autopilot and Log
 +-- (talk about it in the Desk agent conversation)

Full-width review (12b)   ← from Calendar Home or Needs you
Video intake + director (11d / 12d)   ← from shelf, Add tray, or ＋ New piece
Conversation thread (12c) ← Conversations tab, or Needs you
```

- **No workflow graph is ever shown in the Desk.** Cadence is a rule chip ("≤3/wk"). If the Turn-8 builder powers the loop underneath, it stays invisible here.
- Home has three calendar views. Home → campaign → item, one level at a time. Back is always `‹ <parent name>`.
- Posting frequency, review mode, paid on/off and reply mode are **rule chips** that open a popover. They are never form fields on the page.

---

## 2. Desk Home (C13a–b)

The calendar reads campaigns, account identities and dated versions from the
existing Desk workspace. The week starts on Sunday. Week and List show the same
seven-day window, and Month shows the selected month. The campaign rail rows
include recorded dates in their tooltip and accessible name, and visibly mark
paused campaigns.

A post has one card per calendar day with the accounts posting that day. When
the versions differ, the card uses the one that needs attention first. Dates
use the configured Desk time zone. **To review** counts account versions and
**Time passed** counts posts, both after applying the campaign and account
ticks, across all dates. Both open a list ordered by date, with undated reviews
at the end. Above the review list, **Review next** picks the earliest upcoming
review among the selected accounts and campaigns, then the oldest missed review,
then an undated draft, and shows its due time when it has one.
Campaign colours are assigned across the full
workspace and shared by the rail tick, card stripe and tray group.

**More actions** on each calendar or tray card uses the same whole-post actions
as Campaign Posts. Duplicate opens a fresh draft. **Duplicate to campaign…**
includes **No campaign**. **Archived** follows the rail ticks and appears under
**Filters** on phones. It offers **Restore post** and **Delete post** for archived
and skipped posts. Restoring a skipped post returns its skipped destinations to
review with no date. Delete asks for confirmation before moving a post to Trash.

**Delete scope** (`desk-v1-post-delete-scope.js`). An entry is the post on one
day, or its undated part. With more than one entry, **Delete post** offers
**Only this one** and **All N entries** with their days. Removing some versions
archives them (the version PATCH the composer uses to drop an account); all
entries of a never-sent post move it to Trash. Sent versions are never touched.
Undo restores states but never an approval.

**Unscheduled** shows one card per post with an undated destination or no
destinations, including a **No campaign** group. It names the undated accounts
even when another account already appears on a dated card. **Review** opens
the first undated destination waiting for review.
**Place…** and drag use the same placement controls as When. A day drop uses
noon in the calendar's time zone and prefers a compatible existing destination,
with any added account restricted to the campaign's plan. The desktop tray
collapses to a count strip and remembers that state in the browser. On phones
it opens as a sheet above the agent bar. Calendar titles clamp to two lines.
Narrow day columns keep time and account marks on one line and give the status
chip its own line. The stripe identifies the campaign, which also appears with
the full post title on hover or keyboard focus.

**Moving a dated post.** A person may move an approved or scheduled version to
any future time on any day, by drag (Week, Month), **Move it** or **Date and
time**. The approval stays, the stamp's time follows, and a move to another day
confirms with **Still approved** (with Undo when the old time is still ahead). A
drop into the past opens the time sheet with that day filled. An agent, an
unattended run and the Desk chat cannot move it to another day. A published post
is never moved: dragging it to another day (or **Copy to this day** in the time
sheet) saves a copy with that version's text, account and its own media files,
unapproved, in **To review** when complete. Rule: `mc/desk_schedule_rule.py`;
calendar side: `static/js/desk-v1-calendar-resubmit.js`.

The desktop rail holds the calendar filters and links to Studio, Connections,
Engagement and the Campaign table. On a phone, the calendar stays first, with a
compact day strip and a **Filters** control. **+ Connect** beside **Accounts**
opens the existing **Add service** panel in Connections. The agent bar sits below the
scrolling calendar body at both sizes.

**Ask [name]** sits before the window controls, one per screen: route headers
and the Unscheduled tray heading do not repeat it. Overlay windows that cover
the title bar carry their own. The same filled button appears in post and
campaign rows, Unscheduled cards and held notices. Its compact
calendar version can show just the face, with the name in its accessible label.
The button sets an optional **About** context for one message. The raised
window uses the existing project conversation and stays above the bar. It
shares the bar's draft. While it is open the bar hides its field and Send, so
one message field is on screen. A sent message leaves the field at once and
shows in the conversation, marked Sending, until the server answers; a failed
or refused send puts the text back.
The desktop window remembers size and position. When it meets a primary action,
it finds room beside the action on desktop or reduces its height on a phone.

**One agent to type to.** No Desk screen has its own agent field or thread. The
bar and window are one conversation that follows the person, and its last line
is **Now on:** the screen the next message carries. A screen that needs more
than that registers a place handler on both sides:
`static/js/desk-v1-agent-places.js` with `desk-v1-agent-place-<screen>.js`, and
`mc/desk_agent_places.py` with `desk_agent_place_<screen>.py`. A handler adds
data to the turn and returns what the page applies through that screen's own
applier. Storyboard: a change is one undoable scene command. Article: a rewrite
waits for **Accept proposal**. Review: the instruction waits for **Send to the
writer**. Campaign needs no handler. The sample board (no live Desk) keeps its
simulated campaign and review boxes.

Post cards and Unscheduled post titles open the composer over the calendar.
Video posts open there too. `desk-v1-composer-version-text.js` edits one
account's text at a time and saves it on that version (video posts, and any post
where an account has its own wording). `desk-v1-composer-film.js` shows the film
read only with **Open storyboard**; the film is changed only in the Studio, and
Back returns to the composer. Articles and images open their piece pages.
The header **New post** starts undated. Day **New post** starts at noon on that
day in the calendar time zone. The editor is full width on phones with a
scrolling body and pinned save and review actions.

The **For** line sets project ownership before first save. It takes the
campaign's project, the agent bar selection, or the last project used, in that
order. A one-project workspace uses that project automatically. The composer
then shows numbered Accounts, Text, Media and Campaign sections, followed by
When. Accounts are the workspace's connected accounts and any existing
destinations on the post. Campaign uses the same colours as the calendar.
Selecting a campaign on an unsaved post changes its project. Changing project
clears an incompatible campaign. After saving, the project is fixed.

Calendar cards show up to two missing fields and the number of additional
fields. The composer lists them all and links to their inputs. Ask opens the
existing Desk chat with an editable message about the post. Text uses the
existing Unsaved and Undo flow. A time proposal fills the time field when the
person chooses it. The date and account are selected in the composer.

The Media section can use a prompt from Desk chat or one entered by the person.
The in-place Studio panel uses the same quote, passcode and spend limits as
Studio. The file attaches on success and stays in Studio after Undo. Adding or
removing media withdraws the approval of affected post versions.

**No campaign** in the rail filters standalone posts across days, attention and
Unscheduled. A standalone post is released by its own approval, with the
account checks and no campaign limits or cadence.

On an empty calendar, **+ Connect** opens Add service in Connections. **Done**
refreshes the account list and returns to the calendar when a posting account
is available. The account is ticked and the next action is **+ New post**, which
opens today's composer with **No campaign** selected. On a phone, Back from
Connections also returns to the calendar. The agent bar repeats the next step
as plain guidance. Both prompts go away when the workspace has a post or a
held time, regardless of the date range and account filters.

**To review** (`desk-v1-review-queue.js`) is one card per version in
`needs_review`: account, time, campaign or **No campaign**, the text, its
attachments, **Review** and **Approve**. Text past three lines is clamped, and
**Approve** stays off until **Show the whole post** is used. **Approve** uses the per-version approve
route. **Approve all** opens a confirm sheet (`desk-v1-review-confirm.js`) that
lists every version whole (account, time, campaign, full text, attachments),
takes one passcode and calls
`/api/desk/review/approve-all` with what it listed (at most 50). Each row then
reports approved, changed since you looked, or refused with the reason. Cards
the review screen would not approve are disabled with the reason.

Every screen with a control that approves post text shows that text character for
character before the control can be pressed: the card, the confirm sheet, the
review screen and video review (`desk-v1-literal-body.js`, live mode), and the
project and all-projects Social drafts (`white-space: pre-wrap`). A formatted or
platform-styled view may sit beside the literal text, never instead of it.
On the review screen the post, the literal block and the attachments are one
column, and the literal block is never narrower than the post.
`tools/smoke/desk-v1-approval-literal.mjs` has one row per screen; a new approve
control gets a row there. It also fails a text box with no height, one too narrow
to read, one inside a tiny scrolling box, and one that cannot be scrolled to.

Every approve request names a digest (`approvalDigest` on each version, built by
`mc/desk_release_stamp.shown_parts`): effective text, account, where that account
posts (`mc/desk_sign_in.py`: platform, handle, browser profile or credential
name), time, campaign, and ordered attachment ids with each file's content hash. No digest is a 400; a
stale one is a 409 with nothing stamped. The stamp records it, and the tick,
publisher and assisted posting refuse a version the stamp no longer covers.
A page sends only the digest that came with the data it painted: nothing is read
again between painting and sending, and a confirm sheet closes if the cards
repaint with a change. `desk-v1-approval.js` moves the on-screen digest forward
only after the person's own save, and only when the screen matches the server.
`desk-v1-approval-media.js` draws each attachment (picture, or video poster) with
its file name on the card, the confirm sheet and the review screen, and refuses
the approval while one has not been drawn. Cards also show, for X accounts
Clayrune sends itself, the per-post price.

The Campaign table remains available at the `campaigns` route. To restore it as
the default, point the `home` route's renderer in
`static/js/desk-v1-shell.js` to `window.deskV1RenderHome`.

---

## 3. Campaign drawer (11b)

The Desk stack keeps the campaign route. Calendar Home is visible behind the
drawer at desktop widths and the campaign fills the Desk body on phones.
The close button, Desk Back and phone Back step to the previous route.

On a phone, the phone's Back puts away whatever is open over the page before it
steps a route: a confirm sheet, a post's More menu, the New post and New campaign
sheets, the Date and time sheet, a post's preview, the Unscheduled sheet, the
Expand dialog, the Add media picker, the Add a piece dialog, the agent chat
window and the passcode prompt. Backing out of the passcode prompt cancels it.
`desk-v1-phone-back.js` keeps the history entries; each of those registers
through `desk-v1-phone-back-layers.js`. `tools/smoke/desk-v1-phone-pass.mjs`
opens every route, sheet, menu and window at 390 px and checks that nothing
runs off the screen, sits under the agent bar or keyboard, or scrolls sideways,
then presses Back on the ones that stack.

The label shows the campaign name and a colour dot that opens the ten-colour
picker. Its dates and post counts describe the campaign as a whole. **Show only this on the
calendar** sets the campaign ticks on the existing Home route. **Restore
campaign filters** restores the previous selection. Account filters remain
independent.

Brief and Goal show a reading with an inline editor. Campaign account
selection, voices, limits, term renewal and lifecycle use their existing write
paths. Posts default to per-post review, including on new labels.
The Autopilot drawer and review marks use the server contract. **Log** shows
campaign events, including who activated the grant for an Autopilot send and
when. [Desk Autopilot contract](DESK_AUTOPILOT_CONTRACT.md)

**Autopilot block** (`desk-v1-autopilot.js`, `desk-v1-autopilot.css`). It
replaces Start and the Approval page. Off: settings, then Preview, then Activate,
Confirm and the passcode. Activate and Confirm take a pointer only. On: who and
when, the week's count, the next three sends, Turn off, and the limits, where a
raise waits for a second press. No Ask button acts on it; the agent bar only
says where the switch is. Demo data cannot preview or activate.

- `desk-v1-autopilot-marks.js` reads `GET /api/desk/review` and draws the card
  line, the rail mark, the limits-raised banner and the To review reasons.
- `desk-v1-campaign-term.js` keeps the end-date notice and Renew term under the
  block.
- `desk-v1-limits-diff.js` names what a change raises, for the block and the
  Limits editor (parity test: `tests/test_desk_reapproval_parity.py`).

Calendar Home owns suggestions and reservations across Week, Month and List.
Dated suggestions appear on the proposed day and undated suggestions appear in
**Unscheduled**. Campaign and account ticks govern visibility. Acceptance
materializes a draft and its missing fields appear on the card. A date without
an account remains a draft planning date until the composer saves it to a
version. Account advice stays in agent chat.

From a day's **+** menu, **Hold a time** writes the campaign's existing
`when.slots` through its v1 PATCH. The optional `channelId` records the chosen
account. Opening a held time pre-fills the composer, whose save stores the
version's date and the slot's `filled` reference. Proposed slots offer Accept
and Dismiss. Held and filled slots can be removed from their chips.

**+ New post** opens the Post composer or the existing Article, Video or Image
sources. The source screen carries the chosen day, project and campaign.
**Start from an existing post** is part of the composer.

Screenshots:
[Desktop](desk_v1/screens/campaign-drawer-1440.png) and
[phone](desk_v1/screens/campaign-drawer-390.png).

---

## 4. Full-width review (frame 12b)

Opens **full width** (replaces the page; no drawer over an inactive board). Header: `‹ <campaign>` · kind + `n of m to review` · `👁 Review | ✎ Edit text` · `Show changes ✓` · `‹ ›` (steps through needs-you items).

**Body** (reading width about 640px for articles; large player for video):
- The complete item (CNT-02): headings, links, images, embedded media.
- `Show changes` highlights additions and deletions since the user last reviewed (CNT-04).
- **Edit text** mode makes the body editable in place, with autosave and conflict handling if another editor changed the revision.
- **Selecting any passage** (in either mode) shows a floating toolbar **below the selection**: `Ask Posy ▾` · `✎ Edit` · `💬 Comment`. `Ask Posy ▾` offers "Shorter · Less technical · Rephrase · Custom…", scoped to the selection.
- Paragraph comments are anchored; Posy answers in a thread next to them.

**Claims** (KNW-02, CNT-07)
- Any claim without supporting evidence is marked in the text and gets an inline block bar: `⛔ No source for this.` + `Fix with Posy` · `Remove` · `Add source`.
- **Adding a source does not clear the block.** Run a validation step (the Posy reviewer role): does the source support the claim *as written*? Show the result inline:
  - Supports it → `✓ Source supports it` → block clears.
  - Partially → `⟳ Source checked` with the finding and a **proposed revision as an inline diff** (strikethrough old / highlighted new), plus `Accept → rN` · `Edit it myself` · `Remove sentence`.
  - Doesn't support it → `⛔ Source doesn't support this` + the reason.
- Accepting creates a **new revision** and invalidates any prior approval (CNT-06 binding).

**Right rail** (about 300px)
- For manual-handoff destinations, first: `✋ You publish this one. Clayrune can't post to <destination>. Approving creates a task with the text, images and link ready to paste.`
- Where · When (dropdown, user timezone) · Link · (Why: goal), kept short.
- Claims list with state glyphs.
- No agent box here: the Desk agent carries the version on screen.
- **Actions**, at the bottom:
  - Primary label depends on capability × schedule:
    - Direct publish + time set → `Approve and schedule`
    - Manual handoff → `Approve and create publishing task`
    - No time → `Approve`
  - **Disabled while any claim is blocked or a revision is waiting**, with the reason shown under the button ("Accept or edit the restore-time revision first").
  - Secondary: `Request changes` (opens the Desk agent) · `Skip` · `Archive`. `Publish now…` is a visible button beside the primary (Ron 2026-12-12, replaces the earlier `⋯` placement of CNT-05). Same gates and passcode step; when it is off the reason shows as text under the row, and when the scheduled time has passed it takes the primary style. A by-hand destination (manual or assisted) has no `Publish now…` button, and a passed time does not block its Approve: the publishing task is created due now.
- Approval binds revision + destination + link + schedule scope + policy version (§5 binding). Say this once in an ⓘ tooltip; don't print it permanently.

**Video review** uses the same layout, with a player in place of the article. The primary button is only available on a **rendered** output (MED-05). A storyboard can't be approved for publication.

---

## 5. Video intake + director (frames 11d, 12d)

**Intake sheet** (from shelf tiles, Add tray, or `＋ New piece → Video`): four tiles `✦ Create · ⬆ Upload · 🔗 Connect · ⏺ Record`, a brief field ("A 40-second install walkthrough…"), and chips for the attached material.
- Create → `Make a storyboard`. Beneath it: "**No video-generation charge yet.**" followed by AI usage cost behind ⓘ. **Never write "free"** unless the business model guarantees it.
- Upload shows processing status; validate type, size and codec before accepting (MED source handling).
- Connect first creates a reference and reports what's possible: preview / import / link only. Never fabricate a preview (U11).

**Director** (full-width page, `‹ Content`):
- A segmented control shows what's in view: `Source · Storyboard · Renders` (and `Channel exports` when more than one exists).
- The player carries a **status label whenever what's shown differs from current edits**: `Previous render · r2 · 0:48 — edits not rendered yet`.
- Scene strip: widths proportional to duration. Drag to reorder, drag an edge to trim, drop a screenshot between scenes to insert. Edited scenes show a `•`.
- The Desk agent carries the board and the selected scene (`About: scene 3`) (MED-03). Replies state which versions are affected.
- **Pending edits** card: each change plus the new total length.
- **Render card** (MED-04, ADS production costs):
  - `Rate` (unit + price) · `Estimate` (units × rate = total) · `Maximum`.
  - One line explaining what the maximum covers ("covers one retry per version if a render fails; won't exceed without asking").
  - `Video budget left` and `After, at most`, both from the campaign's production ledger.
  - Button: `Render · up to $X`. If the maximum exceeds the remaining budget, disable it and offer `Raise budget…` (goes to rules; widening needs an authorized user).
  - Below: "You watch it before anything is published."
- Rendering creates a ProductionJob with an atomic budget reservation (ADS-03). The job states are shown in the Renders tab (MED-06).

---

## 6. Conversations (frame 12c)

In the Desk agent conversation, a write or rewrite request about an existing
editable post can fill its text field. The editor scrolls the highlighted
field and its **Written by** and **Undo** controls into view. The raised chat
leaves room for the text and save controls. The chat keeps a one-line record,
and **Open the post to see it** applies a calendar card's proposal when the
editor opens. Only the editor's existing Save action persists the text.
The agent cannot change an approved or scheduled post. The person can edit it,
and saving a changed text or account removes the approval.

A tab on every campaign, also reachable from Desk Home → Needs you, and from a `Workspace ▾` scope for all campaigns.
- **Source switch at the top of the list** (a segmented control, always visible): `On our posts · n` · `Mentions · n` · `Discussions · n` (CON-01). Each has its own permissions.
- A list row shows author, platform + age, a snippet, and a reason line with glyph: `? Question · reply drafted`, `⚑ Needs you · account problem` (escalated per reply policy), or `No reply suggested`.
- The list footer states coverage gaps ("LinkedIn mentions not available ⓘ"). **An empty list must never read as "no one is talking."**
- Thread view (max-width 720px): parent post (with open-on-platform link) → comments in order → the **proposed reply as it will be sent**, headed `Replying as <identity> on <platform>`. Click the reply to edit it.
- Actions: `Send` · `Ask Posy to revise` · `Ignore` · `Assign ▾` · `✋ Take over` (right-aligned, always visible) (CON-02/03).
- Freshness shows behind ⓘ normally. If the thread changed since the draft, or context is incomplete, **show a hold bar and disable Send** (U14).
- Take over: revoke automated sending in that thread immediately, cancel queued replies, and flag any in-flight reply. Resume requires an explicit action.

---

## 7. Results (tab)

- **Goal first:** big number / target, progress, source + freshness behind ⓘ. The forecast is labelled as such: **"Projected 26 of 30 · below target"** with "estimate ⓘ" (never "on pace for").
- **Posy's read** as a bubble: what worked, and **one** proposed next experiment with one variable. `Set up experiment` · `Not now`. Accepting creates a planned piece or experiment on the Content list.
- **What went out:** per *version* rows: channel badge · title · status (`✓ Verified published` / `✋ You reported` / `⟳ Submitted · verifying` / `? Unknown outcome`) · supporting metrics · goal contribution. Missing data shows `delayed` or `n/a` — **never 0 unless it's a measured zero** (MET-01, E12).
- **Costs, kept separate:** ads · video renders · API · other. Show cost-per-outcome **only** when every category is measured (MET-02).
- **Diagnostics** (small, last): edit counts ("You edited 5 of 7 before approval"). This is a diagnostic, never a goal or gate.

---

## 8. Rules popover (from the summary bar)

Plain language, grouped. Every change shows its effect before applying. Widening authority needs an authorized user (AUT, INS-03).
- Review mode: `You approve each piece` / `Approve themes, then run` (lists the themes, accounts and windows).
- Frequency ceiling: `Up to N a week`, with an ⓘ saying it's a ceiling, not a quota.
- Channels: included / excluded accounts (e.g. "in · Ron (personal) excluded").
- Replies: `Drafts for review` / `Auto-answer verified FAQ on <account>` (off by default).
- Paid: `Off` / on → opens paid terms (§11 of spec; out of scope for R1).
- Production budget: per job and per period.

---

## 9. Vocabulary (use exactly these words)

- **Capability × permission on channel badges:**
  - `Publishes after approval` — can post, and review mode = each piece.
  - `Publishes automatically` — only when rules authorize it.
  - `✋ You publish it` — manual handoff.
  - `⚠ Held — <reason>` — disconnected, rate limited or expired.
  - **Never** "posts automatically" while review mode is on.
- **Version states:** `◇ Planned` · `✎ Drafting` · `✋ Needs review` · `⛔ Blocked` · `✓ Approved` · `✓ Scheduled` · `⟳ Sending` · `⟳ Submitted` · `✓ Verified published` · `✋ You reported` · `? Unknown outcome` · `✕ Failed` · `⚠ Held` · `Skipped` · `Archived` (LIF-01/02/03). Never use "Released".
- **Campaign states:** `◇ Proposed` · `▶ Active` · `⏸ Paused` · `✓ Completed` · `Archived` (+ `✎ Draft` = in setup; lifecycle in `THE_DESK_V1_UX_PASS.md` §1).
- **Money:** never say "free". Say "No <X> charge yet", and disclose other usage behind ⓘ.
- **Explanations** go behind ⓘ. Keep only what the current decision needs on screen.

---

## 10. Drag-and-drop implementation

- Use Pointer Events, not the HTML5 DnD API (it doesn't fire on touch). Reuse the pointer state machine from `floor.js` drag-to-hire. Apply `touch-action:none` via a class **only during an active drag**.
- Drag ghost: a compact copy of the badge or thumbnail, rotated −3°, with an accent shadow. **Position it offset from the cursor so it never covers the target's result text.**
- Drop targets advertise themselves with a dashed accent border and one line of result text. Invalid targets dim and show why on hover (UX-05).
- Every drop → a command (AttachAsset, CreateContentRevision, add destination) → an optimistic UI update → a toast with Undo (reverses the command) → a screen-reader announcement.
- Keyboard: focus an item, press Enter, and pick the target from `Add to… ▾`. Focus returns to the origin afterwards.

---

## 11. Phone

- Home: the promote box with `📎 Files · 🔗 Link · 🎙 Say it` (no drag), Needs you, then campaign cards.
- Campaign: summary collapses to name + goal line + state; tabs stay; the Posy box becomes a composer docked at the bottom.
- Content cards are full width with the versions list kept. Tapping opens full-width review; actions sit in a bottom bar.
- Calendar on phone defaults to an agenda list grouped by day.
- Hit targets ≥44px.

---

## 12. Build order (maps to spec §15 releases)

**R0 — interaction validation (fixtures, flag on):**
1. Home: promote box, Needs you, campaign cards, shelves, drag + click paths, with fixtures.
2. Campaign page: summary, tabs, content list with per-version states, grouped "All content", Posy box scoping.
3. Full-width review: article + video player, edit mode, selection toolbar, claim block + source validation + revision diff, capability-aware primary button.
4. Calendar view with reschedule drag (fixture approvals).
5. Video intake + director with the cost card (simulated provider).
6. Conversations with the source switch, reply review and take over (simulated).
7. Results with honest data states.
Exit: U01–U16 pass on fixtures; five first-time users create and review a draft campaign in under 5 minutes (spec usability target, measured by testing, not assumed).

**R1 — controlled organic operation:** real project profile, durable campaigns and policy records, approvals bound to revisions, scheduler dispatch rechecks, two owned destinations, manual handoff tasks, basic metrics, replies drafted only, imported-video review. Exit: one live lifecycle verified; E01–E04, E08, E10–E13, E15 pass.

**R2+:** per the spec (continuous promotion, media generation + paid pilot, broader distribution).

---

## 13. Acceptance checks specific to this UI (in addition to spec U01–U16, E01–E15)

- [ ] No screen in the Desk renders a node graph or connecting lines.
- [ ] "All content" shows labelled groups; each specific filter shows only its items.
- [ ] A content family with 3 versions shows 3 independent states; publishing one leaves the others unchanged.
- [ ] Dropping a channel on a card adds a version; the existing versions are untouched; Undo removes it.
- [ ] Move is only reachable via ⋯ and confirms.
- [ ] Selecting text in review shows Ask Posy · Edit · Comment without covering the selection or the next line.
- [ ] Add source → validation runs → the block clears only on "supports" or on accepting a revision; the revision number increments.
- [ ] Manual destinations never show "Approve and schedule".
- [ ] Render button shows the maximum; disabled when maximum > remaining budget.
- [ ] Forecasts are labelled as estimates; missing metrics never show as 0.
- [ ] Conversations source switch is always visible; coverage gaps are printed.
- [ ] No "posts automatically" copy while review mode = each piece; no "free".
- [ ] Worker offline → a Needs you hold appears within one heartbeat interval; Home has no heartbeat chip.
- [ ] All times render in the user's configured timezone.
- [ ] Both themes pass contrast; status is readable in greyscale.

---

## 14. Decisions to confirm with Ron before R1 (from spec §17)

First two owned destinations · hosted vs always-on local worker · whether R1 sends replies or only drafts them · production budget ceilings · the conversion event for "tester signup" · retention periods · whether calendar reschedule may shift time without re-approval (decided 2026-12-08: yes, to any future time, when a person at the dashboard moves it).
