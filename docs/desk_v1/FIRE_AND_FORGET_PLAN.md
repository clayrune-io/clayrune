# Desk: fire and forget

Rule (2026-12-24): once a post is approved or covered by Autopilot, it goes out
without anyone checking on it. A network that does not allow direct posting asks
the person for one press of **Post it**. Everything that could block a post is
found and fixed while the account is being connected, for every service,
including ones Clayrune has never seen.

## What exists (2026-12-24)

- `mc/desk_tick.py` sends due X posts by itself, with video. It works.
- LinkedIn is `manual`, Instagram and YouTube are `assisted`: at the due time a
  task is written and nobody is told. Failures are silent as well.
- Autopilot refused any attachment (`unsupported_media`); changed by unit 3.
- Connect can finish while posting is still blocked. The facts are spread over
  `desk_accounts.publish_state`, `desk_connect/post_consent.py`,
  `desk_media_consent.py`, `unattended_ok`, `desk_assisted_post.ROUTES`.

## Units, in order. One builder each, merged and smoked before the next.

### Unit 1: the posting route, settled at connection time
New module `mc/desk_posting_route.py`. `route_for(account)` returns
`{mode, blockers}` for ANY account and never raises:
- `mode`: `automatic` (API or website, goes out unattended), `post_it` (a person
  presses once), `read_only` (the person chose not to post here).
- `blockers`: `[{code, text, fix}]`, where `fix` names an existing Connect step.
  Covers: sign-in missing or expired, vault locked, Post not allowed, pictures
  and video not allowed, vault entry attended-only, website setup incomplete.
- It composes the existing checks listed above. It must not re-implement them,
  open a credential, or contact a network.
- A service with no API route and no fill-in route is `post_it`, not an error.
  There is no "unsupported" outcome for a postable account.
Connect's Result screen and each Connections tile show it in plain words: "Posts
go out by themselves", "You press Post it when it is time", or what is left to
fix with a button that opens that step. Connect says Ready only with zero
blockers. Leaving early stays allowed; the tile then says what is left.
No change to who may approve, to passcodes, or to what the publisher checks.

Built (MC-1301). A website first shipped as `post_it`: its release needed a person's
**Publish now**. Since 2026-12-25 (Ron) it is `automatic`: an approved time, or the
campaign's Autopilot, releases it from `desk_tick` like any other account. A service Clayrune has no account type for is saved by Connect as
reference information only, so it has no route to show until it can be an account.

### Unit 2: Post it
At the due time of a `post_it` version: one phone and Inbox notice per version,
taken down when it is posted, skipped or rescheduled (`mc/health_notice.py` has
the one-notice-per-condition behaviour). Its link opens that post with one main
button, **Post it**: the fill-in route where one exists (Instagram, YouTube),
otherwise copy text, media ready, and the network's own post page opened. Add
the LinkedIn fill-in route. The person always presses the network's final
button. Also a notice for `failed`, `held` and `unknown_outcome`.

Built (MC-1301 unit 2A): `mc/desk_due_notice.py` (checked every 60 s),
`static/js/desk-post-link.js`, `static/js/desk-v1-post-it.js`. Also told: an approved
post stopped until someone acts, and a dated post sent back to review. A by-hand post
just approved is told only if still waiting 5 minutes later.

Built (MC-1301 unit 2B): `mc/desk_assisted_linkedin.py` (steps, limits),
`mc/desk_assisted_linkedin_pane.py` (browser side). It fills in by-hand (`manual`) LinkedIn
accounts that name their own browser profile; the account record is not changed. A Company Page
opens its own admin screen, a personal profile the feed, and another name on the composer stops
the run before anything is typed. If it stops, the card offers copy text and open the page again.
**Not yet run against the live signed-in LinkedIn**: every address and control name is unverified
(listed in the route module).

### Unit 3: Autopilot sends pictures and video
Allow attachments for accounts whose API route carries media and whose media
permission is granted. Keep every other refusal. Files are bound at release, as
per-post approval does today. Update `docs/DESK_AUTOPILOT_CONTRACT.md`.
Security review before merge. Turning Autopilot on stays a human click.

Built (MC-1301 unit 3): `mc/desk_autopilot_media.py`,
`mc/desk_autopilot_agreed.py`, `static/js/desk-v1-autopilot-files.js`. A grant
switched on before this sends no file until it is switched on again.
New pictures or video wait for the person once: only file content they approved
for that campaign goes out by itself, and only from an account with "Pictures
and video" saved (not possible for LinkedIn pages yet).

### Unit 4: the calendar stays full
Each running campaign keeps at least 7 days of dated posts ahead. Below that,
the Desk agent drafts the next ones; the person gets one notice if posts are
waiting on review and the runway is under 7 days. Drafting spends allowance, so
it is a per-campaign switch with a visible limit.

Built (MC-1301 unit 4): `mc/desk_keep_ready.py` (switch, checks, timer),
`mc/desk_keep_ready_runway.py` (days ready and slots),
`mc/desk_keep_ready_draft.py` (the run), `mc/desk_keep_ready_notice.py`,
`mc/blueprints/desk_keep_ready_routes.py`, `static/js/desk-v1-keep-ready.js`.
Checked every 5 minutes. A run is one tool-free model call made as the Desk
agent, not an agent session: it has no tool to approve, publish or change
anything with, and it does not appear in the agent log. It needs an engine that
can switch every tool off (Claude, Gemini or Qwen).

### Unit 5: LinkedIn personal profile, automatic
Publisher support for the member route (`linkedin-member-api` in the profile).
Connect walks through the app setup. Pages stay `post_it` until LinkedIn
approves organization posting.

Scoped 2026-12-24 (not built). LinkedIn's own pages say:
- `w_member_social` is self-serve: add "Share on LinkedIn" (and "Sign In with LinkedIn
  using OpenID Connect", for the member id) to an app the person owns. No review.
- The code exchange needs the client id AND secret. PKCE is not documented for it.
- The sign-in lasts 60 days and self-serve apps get no refresh token, so the person signs
  in again about every two months. Warn ahead of time (reuse the unit 2A notice), and never
  let a post dated after the expiry read as automatic.
- Text, pictures and video are covered by `/rest/posts`, `/rest/images`, `/rest/videos`.
  Listed limit: 150 requests per member per day.

Three facts only a real app can settle. Check them before building:
1. Does the developer portal accept a loopback callback (`http://localhost:<port>/callback`)?
   The docs ask for https. If refused, the sign-in design changes.
2. Is the OpenID `sub` the id that `urn:li:person:<id>` takes?
3. `w_member_social` is documented as write-only, so the upload status check
   (`desk_publish_media_linkedin._await_available`, a GET) may be refused for a member.

Work, once those are known: a `linkedin` sign-in in its own module beside `desk_oauth`
(per account, secret in the body, no refresh, expiry shown); the author as person or
organization in `desk_publish` and the uploader; member rules in `desk_posting_route`,
`desk_accounts.publish_state` and `permission_policy.MEDIA_ROUTES`; a Connect card for the
app setup. The Company Page switch `LINKEDIN_ORG_POSTING_APPROVED` stays off and must not
be what turns the member route on.
