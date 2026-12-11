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

## Preview and To review

`GET /api/desk/review?campaign_id=<optional>` returns `{as_of, campaigns, versions}`. The campaign map adds `weekly_count` and `per_week` while on. Each version row has `piece_id`, `version_id`, `campaign_id`, `account_id`, `text`, `state`, `scheduled_at`, `status`, `via`, `send_at`, `reason`, `code`, and `in_queue`.

| Status | UI |
| --- | --- |
| `will_send`, `via: autopilot` | Show “Autopilot will send this” with `send_at`. Keep it out of the approval list. |
| `will_send`, `via: per_post` | Show the existing scheduled or approved state. |
| `waiting_for_you` | Use `in_queue` for the queue and show the server's `reason` for an exception. Approve uses the existing digest and passcode. To approve a version still in `drafting`, send it to review first. |
| `manual` | Show the existing human Share or publishing task. |

For rows from `GET /api/desk/review` with `in_queue: true` and state `approved` or `scheduled`, including rows blocked by budget, end date or Post consent, omit **Approve** because it only works from `needs_review`, `held` and `failed`.

Codes for UI lookup include `waiting_for_approval`, `turned_off`, `limits_changed`, `campaign_held`, `campaign_ended`, `excluded_at_activation`, `review_required`, `changed_after_approval`, `account_outside_grant`, `destination_changed`, `account_not_ready`, `attended_only`, `post_permission`, `manual_account`, `unsupported_media`, `missing_text`, `missing_time`, `before_activation`, `blocked_claim`, `weekly_ceiling`, `minimum_gap`, `post_cap`, `term_cap`, `term_ended`, and `campaign_budget`. Render the server text for details such as the weekly count or the affected account. `campaign_budget` also appears on the failed send when the publisher refuses the charge.

Preview and tick check the same approval, destination and cadence rules. Preview counts earlier projected sends in date order, including hand-approved posts and their expected verification reads. The ceiling uses the last seven days. A hand-approved send and its verification use the campaign budget when set and proceed outside it when unset, while paid Autopilot sends always require a set budget with room for the send. New campaigns have no budget by default. A grant never catches up a post dated before activation. A due version that fails a grant check stays in review under that grant. Preview describes eligibility from saved data. Changes after preview, platform errors and competing budget use can affect the live result.

A brand-new post the agent drafts may send under the grant. Versions added to a post with a held-back version require their own approval on any account. Copies and versions on a post moved into a campaign also require their own approval. A revision request or a person's send-back of a version already in review or approved holds every unsent version of the post for its own approval, while **Skip** applies to the selected account. The revision hold lands before dispatch, even if dispatch fails. Moving a drafting or planned version to review keeps approvals on its other accounts and holds unstamped drafts. Sending the whole post to review, or receiving a replacement text proposal in its Desk chat, also holds its unstamped draft versions. The proposed text still needs to be saved. A chat message by itself holds nothing. Use **Revise** to stop all unsent versions. These cases use `review_required`.

Only API accounts can send on Autopilot. The API publisher sends pictures and video only on a post a person approved with them (the approval binds the exact files); Autopilot sends text only. A grant cannot send an attachment as a text-only substitute. Per-post approvals keep their text, account, sign-in, time, campaign and media checks. A send under the grant adds `autopilot: {by, at, agent}` to the ledger row and an `autopilot_send` event to the campaign log. Hand-approved sends count against the campaign ceiling while on.
