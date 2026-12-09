# Desk redesign: hand test list (2026-12-09)

For Ron. Master `bd19afdc`. Sources: `docs/THE_DESK_V1_UI.md` and the CHANGELOG
entries of 2026-12-07 to 2026-12-09 (units 11b, 11c-1, 11c-2, 12 / To review,
14a, 14b, 15A, 15B, 15C, 16, 17, 18). Button names are the ones those documents
use; if a screen reads differently, the screen is what to report.

**Before you start**
- Restart :5199 first (Dave does this): units 14a, 15A and 17 have server parts the running server must have, and 15A only runs at start-up. Then hard-reload the Desk tab (a restart does not reload an open tab).
- Use the live Desk, not the sample board. Demo data cannot preview or activate Autopilot.
- Desktop = 1440 px wide. Phone = the phone, or the browser at 390 px with touch.
- Do not press Activate/Confirm with a real campaign you do not want sending: Autopilot sends without a per-post tap once on.

## A. Start-up and carry-over (15A) - desktop, once
1. After the restart, look in `data/` next to `desk.json`. **Expect** one file `desk.json.pre-autopilot-<time>`.
2. Open the Desk, open each campaign. **Expect** Autopilot **Off** on all, including ones you approved before; dates, posts, texts and approvals as before; a paused campaign still paused.
3. Restart again. **Expect** no second `pre-autopilot` file.

## B. Calendar Home (C13a/b, 11a, 15B)
4. Open the Desk. **Expect** the calendar (Week default), campaign ticks in the rail, week starting Sunday. Switch Week / Month / List. **Expect** the same posts in each, dates in your Desk time zone.
5. Rail: untick a campaign, tick **No campaign**. **Expect** cards appear/disappear; stripe colour matches the tick colour.
6. Hover a card, then tab to it. **Expect** the full title and campaign.
7. Card **More actions**: Duplicate, Skip, Archive, Delete. **Expect** Duplicate opens a fresh draft; **Duplicate to campaign...** lists **No campaign**; Delete asks first.
8. **Archived** in the rail. **Expect** archived and skipped posts; **Restore post** returns a skipped post to review with no date; **Delete post** asks, then moves to Trash.
9. Phone: open the Desk. **Expect** calendar first, a day strip, a **Filters** control holding campaigns, accounts and Archived.
10. Fresh install only (skip on your real store): empty calendar shows **+ Connect**, then **+ New post** opens today's composer with **No campaign**. Cannot be walked on your real store.

## C. Unscheduled tray (C13b, 11c)
11. Desktop: **Unscheduled** tray, collapse it, reload. **Expect** it stays collapsed as a count strip.
12. Drag an Unscheduled card to a day. **Expect** the card moves as a block (type, title, picture, where it lands); a toast with Undo; a noon time on that day.
13. Same card: **Place...**. **Expect** the same placement controls as When.
14. Card with a missing field. **Expect** up to two missing fields named, "+N" for more; **Review** shows on a draft waiting for review.
15. Phone: tap the count chip. **Expect** the tray opens as a sheet above the agent bar; long-press drag a card to a day and it drops.
16. Largest text size in the browser (zoom 200%). **Expect** an Unscheduled title stays inside its card.

## D. New campaign and campaign drawer (11b, 11c-1)
17. Rail **+ New campaign**. **Expect** one small sheet: name, colour, optional start/end dates, project. Create. **Expect** you stay on the calendar with it ticked; nothing approved or scheduled.
18. Open that campaign from its rail arrow. **Expect** desktop: a drawer over the calendar; label with a colour dot; Brief, Goal, Accounts, Limits, Autopilot, Log. Change the colour via the dot (ten colours). **Expect** the rail tick and card stripes change.
19. **Show only this on the calendar**, then **Restore campaign filters**. **Expect** only that campaign ticked, then your earlier ticks back.
20. Close with the X, with Desk Back. **Expect** both step back to the calendar.
21. Phone: open a campaign. **Expect** it fills the Desk body (no drawer); phone Back returns to the calendar.
22. Open the campaign's Brief and Goal. **Expect** a reading with an inline editor.

## E. Autopilot (14a server, 14b block) - the part to test slowest
23. Campaign drawer, Autopilot **Off**. **Expect** settings, then **Preview**. Press Preview. **Expect** a 14-day preview of what would go out and what would wait for you. Nothing is sent.
24. **Activate**, **Confirm**, passcode. **Expect** you cannot do Activate/Confirm from the keyboard or an agent (pointer only). Use a throwaway campaign.
25. Autopilot **On**. **Expect** who activated and when, the week's count, the next three sends, **Turn off**, and the limits.
26. Raise a limit. **Expect** you are told before it saves that Autopilot will turn off; a second press confirms the raise.
27. Edit two limits quickly in a row. **Expect** they save one at a time, in order; an earlier reduction is not undone by a later save.
28. Block the network briefly (devtools offline) and save a limit. **Expect** after about 20 s: "The server did not confirm the save in time..."; a further edit while that save is out reads "Not saved: an earlier save is still not confirmed. Wait a moment and save again, or reload the Desk."; after it settles, "Not saved: an earlier change was not confirmed, so this one was not sent. Save it again."
29. Calendar cards of an Autopilot campaign. **Expect** each says when Autopilot sends it, or why it waits; the rail marks campaigns on Autopilot; **To review** lists the ones that wait.
30. Campaign **Log**. **Expect** an entry for who activated the grant and when.
31. A campaign whose end date is near or passed. **Expect** the end-date notice and **Renew term** under the Autopilot block; after the end date no post is released.
32. **Start campaign** and the campaign Approval page are gone.
33. Phone: repeat 23, 25, 26. **Expect** the block readable, nothing under the agent bar, Back from the passcode prompt cancels it (nothing is confirmed).

## F. To review queue (C12) and approval
34. Open **To review**. **Expect** one card per account version waiting: account, time, campaign or **No campaign**, text, attachments, **Review**, **Approve**; oldest first; **Review next** shows the due time.
35. A card with long text. **Expect** text clamped at three lines and **Approve** off until **Show the whole post**.
36. **Approve** one card. **Expect** it leaves the queue and the post shows Approved.
37. **Approve all**. **Expect** a confirm sheet listing every post whole (account, time, campaign, full text, pictures/video), one passcode, at most 50; each row reports approved, changed since you looked, or refused with the reason. For X accounts the sheet shows the total price.
38. Edit a post in another tab while the sheet is open. **Expect** the sheet closes when the cards repaint with the change; approving afterwards is refused as "changed since you looked"; nothing is approved or sent.
39. Full-width review: **Exact text you are approving** box, with links, tags and line breaks as stored. Video review: press play if the poster stays blank; a video not yet drawn cannot be approved.
40. Phone: Approve all sheet. **Expect** fits at 390 px with the passcode field above the keyboard.

## G. Composer and video post (C11, 18, B4, 11c)
41. Header **New post**. **Expect** undated. A day's **+**/New post starts at noon that day. Numbered Accounts, Text, Media, Campaign, then When; **For** line sets the project; Campaign optional.
42. Save with no campaign; try to schedule it. **Expect** a no-campaign post can be scheduled after its own approval (no cadence or limits).
43. A video post card. **Expect** it opens in the composer; each account has its own text; a card saying text is missing opens on the empty field. The film shows read only with **Open storyboard**; Back returns to the composer.
44. **Delete post** on a post on the calendar on several days. **Expect** **Only this one** or **All N entries** (with the days); published entries stay; Undo restores without the approval.
45. Missing fields: **Ask** next to a missing field. **Expect** the Desk agent opens with an editable message; a text proposal lands in the editor as unsaved with **Written by** and **Undo**; leaving with unsaved agent text asks first.
46. Media section: generate a picture or render a video. **Expect** the Studio price, passcode and spend limits; the file attaches on success; Undo detaches it; changing media returns an approved version to review.
47. Phone: composer is full width, body scrolls, Save and Review pinned.

## H. Moving posts (16)
48. Drag an approved post to another future day (Week, then Month). **Expect** it stays approved; "Still approved" confirmation; Undo while the old time is still ahead.
49. **Move it** and **Date and time** on the same post. **Expect** same result.
50. Drop an approved post on a past day. **Expect** the time sheet opens with that day filled; nothing moved yet.
51. Drag a published post to another day, or **Copy to this day**. **Expect** a copy with its own media, unapproved, in To review; original stays published; Undo removes the copy.

## I. One Desk agent (B1-B4, 17, quick replies)
52. Every Desk screen has one **Ask [name]** in the window title bar (not repeated in headers or the Unscheduled heading). **Ask** on a post/row/notice sets **About**.
53. Type in the bar. **Expect** the message shows once, marked Sending..., the box empties; a failed send puts the text back.
54. Open the chat window. **Expect** the bar hides its field and Send; closing restores your draft. Resize, move and zoom it (desktop remembers size and position).
55. Conversation ends with **Now on:** and the screen. Move between screens. **Expect** the same conversation.
56. Storyboard: ask for a change. **Expect** it applies as one undoable scene command; Undo reverts. Article: a proposed rewrite waits for **Accept proposal**.
57. Review screen: ask for a change. **Expect** "Instruction for the writer: ... Nothing is sent until you press the button." Press **Send to the writer**. **Expect** "Sent. The revision lands on this version for you to review." Disconnect before pressing: "Not sent..." with **Send again**; an unconfirmed send reads "The first send could not be confirmed, so a writer may already have it... Check before you send again."
58. Quick replies row above every chat box. **Expect** tap sends; hold or right-click puts the text in the box to edit; **+** holds the overflow.

## J. Phone Back and layout (15C) - phone only
59. With each of these open, press the phone's Back and check only the top thing closes (a second Back steps a page): confirm sheet, a post's More menu, New post sheet, New campaign sheet, Date and time sheet, a post preview, the Unscheduled sheet, the storyboard Expand dialog, the Add media picker, the Add a piece dialog, the agent chat window, the passcode prompt.
60. Back from the first Desk page. **Expect** it closes the Desk.
61. Open the Date and time sheet from a post, then bring the keyboard up and rotate. **Expect** the sheet moves back into view, not under the keyboard.
62. Walk Calendar Home, a campaign, Studio, Connections, Engagement, the Campaign table at phone width. **Expect** nothing runs off the screen, sits under the agent bar, or scrolls sideways.

## K. Quick regression sweep, desktop
63. Dark and cream themes both on Calendar Home and the campaign drawer. **Expect** readable status words (glyph + word), no colour-only status.
64. No screen shows "free" or "posts automatically" while a post needs your approval.
