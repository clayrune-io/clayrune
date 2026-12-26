# Desk Autopilot server contract

Autopilot starts off everywhere, including campaigns with an old approval. A person can approve a post on its own, with or without a campaign. A new draft campaign works as an active label. Paused, completed, archived and trashed campaigns hold their posts. Both the plan's end date and a legacy term end hold posts with Autopilot on or off. A campaign restored from trash comes back with Autopilot off.

## Carry-over of an older store

The first start on a store with campaigns and no sign of Autopilot (`mc/desk_autopilot_carry_over.py`, called from `server.boot()`) writes `desk.json.pre-autopilot-<UTC time>` beside the store, byte for byte, then adds one top-level `autopilot_carry_over` record: `at`, `copy` and, per campaign, `state`, `had_approval` and `approved_at`. Nothing else is written. Autopilot is off because an old `approved` record has no `autopilot` mark; `autopilot_off` stays unset, so the campaign reads `off: null`. A store with the record, a grant or an `autopilot_off` record is left alone. If the copy or the write fails the store stays as it was and the next start tries again.

## Campaign settings

All campaign routes below start at `/api/desk/campaigns/<campaign_id>/autopilot`. Send JSON.

```json
{
  "accounts": ["ch-x"],
  "per_week": 4,
  "end_date": "2027-01-31",
  "post_cap": 10,
  "agent": "global:writer",
  "include_waiting": false
}
```

- `accounts` holds distinct workspace account IDs. `per_week` is a positive integer. `end_date` includes that UTC calendar day. Omit `post_cap` or use `null` for no total cap. `agent` must match the project's current Desk pick. `include_waiting` defaults to false.
- `POST /preview` reads a proposed grant without saving it. It returns `as_of`, `through` (exclusive, 14 days later), `waiting` (existing unapproved version IDs), `destinations` (the account identity and sign-in names the grant would cover), `confirmation` and `versions` (rows below). Use `waiting` for the include checkbox. Re-run preview when the settings or checkbox changes.
- `POST /activate` takes the same settings plus the local `passcode` and the preview's `confirmation`. A dashboard person confirms the settings and agent before submitting. Activation snapshots sign-in destinations and excludes the waiting list unless included. A stale confirmation or already enabled grant returns 409. The response is the v1 campaign, with `autopilot: {enabled, by, at, agent}`. `by` uses the existing approval actor value `human`.
- `POST /off` takes an empty body and requires a dashboard person. It returns the v1 campaign with `autopilot: {enabled: false, off: {code, reason, at}}`. A campaign that never activated has `off: null`.
- While on, save changes through the existing campaign PATCH with the full `plan` and changed `plan.accounts`, `plan.cadence.per_week`, or `plan.end` (`date`, `post_cap`). Increasing a bound stops Autopilot immediately and returns `off.code: "limits_changed"`. Reductions take effect on save. Refresh the review projection to read each affected post's reason. The current budget, minimum gap and term constraints still apply while on.

Malformed settings return 400. Missing campaigns return 404. A stale Desk agent pick or ineligible activation returns 409. Activate inherits the dashboard passcode error codes and refuses attributed agent and unattended callers. Off uses dashboard attribution without a passcode.

On the campaign PATCH, saving `how` replaces its stored fields. Removing or raising a set budget requires a dashboard person's save. An agent can keep or lower the amount. A save that removes the budget, including omission from `how`, or raises the amount returns 403 for attended and unattended agents. The error tells the agent to resend the existing budget unchanged when editing other `how` fields.

## Pictures and video

`mc/desk_autopilot_media.py` decides whether a version's files may go out under a grant. All of these must hold, otherwise the version returns to review and nothing is sent:

| Check | Code |
| --- | --- |
| The account is a direct X or LinkedIn API account | `unsupported_media` (by-hand accounts stop earlier with `manual_account`) |
| The grant was switched on with files included (it has `approved.autopilot.files`) | `activation_text_only` |
| Every file can be read | `media_unreadable` |
| A post included at activation still has exactly the files it had then | `media_changed` |
| A person saved **Pictures and video** for the account. An account with no Permissions record is refused here (per-post Approve still passes it) | `media_permission` |
| The sign-in can upload, the files are inside the platform limits, and a video post has its video (the checks Approve runs, `mc/desk_media_approval.py`) | `media_refused` |
| A person has agreed to every file's content for this campaign (below) | `media_unapproved` |

### Only files a person has agreed to

`mc/desk_autopilot_agreed.py`. A file goes out only if its SHA-256 is

- in `approved.autopilot.files` of the **current** activation, or
- in the files of a person's approval stamp that still stands on a version of the **same campaign**, sent posts included.

Path, title, asset id and who attached the file count for nothing. A stamp is written only by the passcode approve routes (approve one, Approve all); no create or patch route writes `approved`. An Autopilot release writes `version.autopilot_files`, never a stamp, so what a grant sent is not thereby agreed to. A send-back, an edit, a campaign move or a changed file ends a stamp, and it stops counting. A missing or malformed stamp and an unreadable file count as not agreed. The publisher checks again before the upload.

Anything else returns to review: "This post has a picture nobody has approved yet. Check it and approve this post." Approving it makes that file usable by later posts in the campaign. Text posts are unaffected.

`('linkedin', 'linkedin-oauth', 'publish')` has no Desk executor, so the Permissions editor cannot save **Pictures and video** for a LinkedIn page, and Autopilot sends it no file until it can.

`approved.autopilot.files` maps piece id to `[[asset id, SHA-256], ...]` for every already-waiting post included at activation. It is `{}` when none was included, so its presence alone says the grant covers files. A grant without the key was switched on when Autopilot sent text only: it keeps sending text and sends no file until a person turns it off and on again. Only Activate (human, passcode) writes the key.

A post drafted after activation is not in the map: its files must be agreed content (above).

When the tick releases a version it stores `version.autopilot_files` (`{activation, media}`), which no version route accepts. The publisher sends exactly those files, hashing every uploaded byte, or nothing: a change between release and send leaves the version `failed` with the reason. The person gets the usual Desk notice for a post sent back to review or failed (`mc/desk_due_notice.py`).

Preview rows, `GET /api/desk/review` rows and `waiting_media` (preview only: version id to files) list each file as `{name, kind}`, where `name` is the file's own name, not its title. Preview also returns `files`: every file the new grant would agree to, as `{name, kind, readable, src, play}`, for the thumbnails on the Confirm sheet. The preview's `confirmation` covers the files map, so a file that changes between preview and Activate makes Activate return 409. The v1 campaign's `autopilot.media` is `false` for a text-only grant.

## Known limits

- **Switching off waits for a send in progress.** `turn_off` takes the send lock, so a post whose upload has started still goes out. With video this can be minutes.
- **Extra bytes after a valid picture are uploaded as they are.** Files are checked by hash and by their leading format, not re-encoded. Platforms usually re-encode; this is not verified.

## Preview and To review

`GET /api/desk/review?campaign_id=<optional>` returns `{as_of, campaigns, versions}`. The campaign map adds `weekly_count` and `per_week` while on. Each version row has `piece_id`, `version_id`, `campaign_id`, `account_id`, `text`, `state`, `scheduled_at`, `status`, `via`, `send_at`, `reason`, `code`, `media`, and `in_queue`.

| Status | UI |
| --- | --- |
| `will_send`, `via: autopilot` | Show “Autopilot will send this” with `send_at`. Keep it out of the approval list. |
| `will_send`, `via: per_post` | Show the existing scheduled or approved state. |
| `waiting_for_you` | Use `in_queue` for the queue and show the server's `reason` for an exception. Approve uses the existing digest and passcode. To approve a version still in `drafting`, send it to review first. |
| `manual` | Show the existing human Share or publishing task. |

For rows from `GET /api/desk/review` with `in_queue: true` and state `approved` or `scheduled`, including rows blocked by budget, end date or Post consent, omit **Approve** because it only works from `needs_review`, `held` and `failed`.

Codes for UI lookup include `waiting_for_approval`, `turned_off`, `limits_changed`, `campaign_held`, `campaign_ended`, `excluded_at_activation`, `review_required`, `changed_after_approval`, `account_outside_grant`, `destination_changed`, `account_not_ready`, `attended_only`, `post_permission`, `manual_account`, `unsupported_media`, `activation_text_only`, `media_unreadable`, `media_changed`, `media_permission`, `media_refused`, `media_unapproved`, `missing_text`, `missing_time`, `before_activation`, `blocked_claim`, `weekly_ceiling`, `minimum_gap`, `post_cap`, `term_cap`, `term_ended`, and `campaign_budget`. Render the server text for details such as the weekly count or the affected account. `campaign_budget` also appears on the failed send when the publisher refuses the charge.

Preview and tick check the same approval, destination and cadence rules. Preview counts earlier projected sends in date order, including hand-approved posts and their expected verification reads. The ceiling uses the last seven days. A hand-approved send and its verification use the campaign budget when set and proceed outside it when unset, while paid Autopilot sends always require a set budget with room for the send. New campaigns have no budget by default. A grant never catches up a post dated before activation. A due version that fails a grant check stays in review under that grant. Preview describes eligibility from saved data. Changes after preview, platform errors and competing budget use can affect the live result.

A brand-new post the agent drafts may send under the grant. Versions added to a post with a held-back version require their own approval on any account. Copies and versions on a post moved into a campaign also require their own approval. A revision request or a person's send-back of a version already in review or approved holds every unsent version of the post for its own approval, while **Skip** applies to the selected account. The revision hold lands before dispatch, even if dispatch fails. Moving a drafting or planned version to review keeps approvals on its other accounts and holds unstamped drafts. Sending the whole post to review, or receiving a replacement text proposal in its Desk chat, also holds its unstamped draft versions. The proposed text still needs to be saved. A chat message by itself holds nothing. Use **Revise** to stop all unsent versions. These cases use `review_required`.

The grant refuses repeats with `already_posted`. The check scans the saved versions
on the same account across campaigns and includes archived posts. Shared video paths
and matching trimmed text count, with receipt text taking precedence where available.
Pictures may be reused. Confirmed sends take precedence over uncertain sends, then
the latest receipt wins. Deleted versions and the candidate itself are skipped.
Preview uses saved send history and the tick checks it again for each release.
Per-post approvals can still schedule a deliberate repeat.

Only API accounts can send on Autopilot; pictures and video follow the rules under **Pictures and video** below. A grant cannot send an attachment as a text-only substitute. Per-post approvals keep their text, account, sign-in, time, campaign and media checks. A send under the grant adds `autopilot: {by, at, agent}` to the ledger row and an `autopilot_send` event to the campaign log. Hand-approved sends count against the campaign ceiling while on.
