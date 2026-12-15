# Instagram publishing and Reels: what's wrong today and what to change

Researcher, 2026-12-14. Read-only research for Dave (session 8c446066bcce). No code changed, nothing posted, no sign-ins.

## Verdict

The first thing to fix is the content, not the publishing route. Every promo film the Desk can attach is a 1920x1080 landscape video. Meta recommends 9:16 for Reels "to avoid cropping or blank space". The only Instagram post on record is one of these films, and its caption carries a URL. The assisted pane route has never been run against the real Instagram site.

Switching to the official API costs $0 and needs no App Review for Ron's own account, but the account must be Creator or Business first. Third-party Instagram MCP servers are young (0 to 24 stars), so building our own Desk route, as we did for X, is the better path.

## 1. What actually goes wrong today (local evidence, thin)

Source: `data/desk.json`, read 2026-12-14 ~19:55 PST; `docs/_journal/3688085739a9-instagram-assisted-post.md`; `mc/desk_assisted_instagram.py` (commit ef6caad5).

- **One Instagram piece exists, ever.** `piece-605ef5e1` "The wall (Instagram)", version `v-59448866` on `acct-426dc0a1` (`ran_levi7`, capability `assisted`, profile `main`). It was approved by a human at 2026-12-15T03:33Z (19:33 PST, about 15 minutes before this research was requested). It has `receipt: null`, `failure: null`, `by_hand: true`, and the version `body` is empty, so the post uses the piece body.
- **No failure is recorded.** The data store holds no assisted-run outcome. I found no `[desk_assisted_post]` lines in `data/*.log`, but the server log may live elsewhere. **Dave should get Ron's own account of what "not working great" means.** The data cannot tell whether the problem is the fill-in, the reach, or the look.
- **The selectors were never run on the live site.** The module header says so ("written from memory of the current web UI"). The October journal ends with "Selectors still unverified against the real site". Any change to Instagram's markup ends the run at `step_failed`, and Ron finishes by hand.
- **The asset is the wrong shape for Reels.** `promo-the-wall.mp4` is H.264 1920x1080, 23 s, AAC 48 kHz. All 15 films in `docs/_campaign/films/mp4/` are 1920x1080 (18 to 31 s). Their HTML sources use a fixed 1920x1080 stage. The Desk's only reshaping tool is `crop_square` (1:1) in `mc/desk_stitch.py`, and there is no 9:16 output. A centre crop of a 1920x1080 frame to 9:16 leaves 608x1080 and cuts off most of the on-screen UI and text.
- **The caption puts a URL ("clayrune.io/demo") in body text.** Instagram does not make caption URLs clickable. This is widely documented, but I did not confirm it against an Instagram primary source in this pass.
- **Account type is unknown.** Neither the Desk account record nor the permission policy states whether `ran_levi7` is personal or professional. Dave's brief calls it personal.

## 2. Publishing: official API vs the assisted pane

All facts below are from Meta's developer docs, fetched 2026-12-14. The pages show no last-updated date, only changelog notes from Mar and Jul 2025.

| Question | Answer | Source |
|---|---|---|
| Personal account? | No. "your app users must have an Instagram professional account" (Business or Creator). | [Platform overview](https://developers.facebook.com/docs/instagram-platform/overview) |
| Facebook Page needed? | Not with **Instagram Login**: "does not require a Facebook Page to be linked". Facebook Login still needs a Page. | [Instagram API with Instagram Login](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/) |
| What can be published | Images, videos, Reels, carousels (Reels not allowed inside carousels), Stories (no stickers), and **trial reels** (`trial_params`, shown to non-followers first). | [Content publishing](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing), [IG User media](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media) |
| Rate limit | "100 API-published posts within a 24-hour moving period". The same page also says 50 in its carousel section. Check `GET /<IG_ID>/content_publishing_limit`. There is also a cap of 400 containers per 24 h. | same |
| Reel spec | MP4/MOV with moov atom first; H.264 or HEVC; 23 to 60 fps; max 1920 px wide; VBR up to 25 Mbps; AAC up to 48 kHz; 3 s to 15 min; up to 300 MB. "recommend 9:16 to avoid cropping or blank space." | IG User media |
| Cover | `cover_url` (JPEG, up to 8 MB, 9:16; otherwise Meta centre-crops to 9:16) or `thumb_offset` in ms. | IG User media |
| Images | JPEG only, 4:5 to 1.91:1, 320 to 1440 px wide, up to 8 MB. | Content publishing |
| Media delivery | Meta fetches a **public URL**. Resumable local upload (`rupload`) is listed only for Facebook Login for Business. With Instagram Login a public HTTPS URL appears to be required (the page implies this but does not say it outright). | Content publishing |
| App Review | Not needed for your own account: "If your app only serves your Instagram professional account ... Standard Access is all your app needs." Advanced Access (other people's accounts) needs App Review and Business Verification. | Platform overview |
| Permissions / token | `instagram_business_basic`, `instagram_business_content_publish`. The long-lived token lasts 60 days and can be refreshed before it expires. | Platform overview |

**Cost to switch.** Meta charges $0. Ron's part is about 30 to 60 minutes, all reversible:
1. Switch `ran_levi7` to **Creator**: Edit profile, then Switch to professional account. It is free and reversible, and content is untouched ([Buffer](https://buffer.com/resources/instagram-account-type/), [Later](https://later.com/blog/instagram-creator-profile/)). Prefer Creator over Business, because secondary sources report that Business accounts get only the commercial music library ([Backstage](https://www.backstage.com/magazine/article/instagram-creator-vs-business-account-79992/)).
2. Create a Meta developer app with the Instagram product and Instagram Login, and add himself as an Instagram tester.
3. Sign in once to grant the two permissions, and store the app secret in the Clayrune vault. Agents cannot create credentials.

Build cost is one builder unit, similar to the X direct route:
- container, then poll status, then publish
- receipt read-back
- a 60-day token refresh
- a public media URL for the asset

For the media URL, the owned-website publish already deploys files to clayrune.io. That could host them, or the route could use Facebook Login and `rupload`, which needs a Page. With the API in place, Instagram becomes eligible for the existing per-campaign release policy, which is API-only by standing position.

**Keep the assisted route** as a fallback for anything the API cannot do, such as licensed music, stickers, and collaborators. Its first real run should be watched live.

## 3. Creation: what performs, and the tools

**What Instagram itself says (primary sources):**
- Reels get less distribution if they are "low-resolution or watermarked", "muted or contain borders", "majority text", or "already been posted on Instagram". Ranking predicts how likely a viewer is to watch to the end and to reshare. ([Mosseri, Instagram Ranking Explained, 2023-05-31](https://about.instagram.com/blog/announcements/instagram-ranking-explained))
- Originality: on 2026-04-30 the original-content ranking was extended from Reels to photos and carousels. Accounts that mostly repost lose recommendations. ([Instagram, Rewarding original creators](https://creators.instagram.com/blog/rewarding-original-creators-on-instagram); [TechCrunch 2026-04-30](https://techcrunch.com/2026/04/30/instagram-restricts-reach-of-content-aggregators-in-new-crackdown/))
- Reels can run up to 3 minutes (Jan 2025). The profile grid became 3:4, and in Mosseri's words most uploads are "9:16 in a video" ([Engadget, 2025-01](https://www.engadget.com/social-media/instagram-swoops-in-with-3-minute-reels-and-rectangular-profile-grids-as-the-tiktok-ban-gets-real-201316339.html)).
- Mosseri's named signals are watch time, likes and sends, with sends-per-reach and likes-per-reach as metrics to track (Jan 2025). Claims that "sends outrank everything" have no primary source I could find ([kabo.sh summary](https://kabo.sh/guides/instagram-ranking-2026), secondary).

**Applied to our films (my inference, not Instagram's words):**
- Use 1080x1920 at 9:16, with UI text kept inside the centre safe area.
- Put the hook in the first second. The current films open on a mood line, so test a version that opens on the product moment.
- Burn in captions that are not "majority text".
- Use our own audio, never a watermark from another app, and never repost the same file.
- Add a 9:16 cover, and say "link in bio" instead of a URL.
- Use trial reels to test two hooks on non-followers.

**Tools, checked 2026-12-14:**

| Tool | Status | Fit |
|---|---|---|
| **video-shotcraft** (installed, `~/.claude/skills/video-shotcraft`) | Real and very active: [27.1k stars, Apache-2.0, last commit 2026-12-14](https://github.com/Vincentwei1021/video-shotcraft). Remotion 4.0.484. | Its documented output is **MP4 1920x1080 only**, with no 9:16 template. The shot cards would work in a vertical composition, but that is unbuilt and unverified. |
| **Remotion** | [Free for individuals and companies of up to 3 people](https://www.remotion.dev/license); otherwise $25/mo per seat. | Ron is covered by the free tier. Setting the composition to 1080x1920 is a configuration change. |
| **Our HTML films + `tools/film-export`** | Fixed 1920x1080 stage. | A vertical version needs a re-layout per film. Cropping is not enough. |
| **Desk Storyboard / `desk_stitch`** | Scenes and durations are stored. ffmpeg (an approved add-on) can join clips and crop to 1:1 only. | Adding a 9:16 crop or pad option is small, but crop alone gives poor results for UI footage (see section 1). |
| [adelaidasofia/instagram-mcp](https://github.com/adelaidasofia/instagram-mcp) | MIT, 24 stars, last commit 2026-12-10, PyPI 0.1.2. | `publish_reel`; Graph API with a Facebook Page and a public URL. |
| [luminarylane/instagram-mcp-server](https://github.com/luminarylane/instagram-mcp-server) | MIT, 1 star, last commit 2026-08-05. | Reels with cover; needs a Facebook Page token. |
| [drashrafsaiyed-cyber/instagram-mcp](https://github.com/drashrafsaiyed-cyber/instagram-mcp) | MIT, 3 stars, last commit 2026-06-08. The fetched page branded a different owner, so check ownership. | Instagram Login, no Page needed. |
| [breakreach/instagram-mcp](https://github.com/breakreach/instagram-mcp), [Blotato](https://www.blotato.com/pricing) | Hosted and paid: $29/mo, 7-day trial, Blotato's trial excludes API and MCP. | Tokens are held by a third party. |

I found no published Claude skill dedicated to Instagram Reels creation. That conclusion comes from one search pass and does not prove none exists. The MCP servers would put a long-lived publish token in an agent's tool surface, outside our vault and approval gates. **I do not recommend adopting them.** They are useful as reference code for our own route.

## 4. Ranked plan (smallest first)

1. **Fix the content and verify the pane: $0 and agent time only.** Build 9:16 1080x1920 versions of the 2 or 3 strongest films. Either re-lay the HTML stage or use a vertical Remotion composition, which is free under the Remotion licence. Each version gets a first-second hook, burned-in captions, a 9:16 cover, and "link in bio" in the caption. Ron runs one watched assisted post so the selectors are proven or fixed. Then he tries trial reels in the app.
2. **Move to the official API: $0 to Meta, about 1 hour of Ron's time, one builder unit.** Ron switches to Creator, creates the Meta app at Standard Access, and stores the secret in the vault. A builder adds a Desk `instagram` direct route that mirrors X: container, then publish, then receipt, then token refresh, with media served from a public URL. Campaigns then release Instagram like X.
3. **Make vertical a Desk output format: one or two builder units.** Add a 9:16 profile to Storyboard/render, with a pad or blurred-fill option beside `crop_square`. Fork video-shotcraft's template into a 1080x1920 composition so agents can produce Reels from shot cards. Add Instagram insights read-back (watch time, sends per reach) so the playbook learns from real numbers.

## Open questions and coverage limits

- What did Ron see go wrong: the fill-in, the reach, or the look? The data does not show it.
- Is `ran_levi7` the account Clayrune should post from? A personal handle converted to Creator becomes public-professional.
- The 50 vs 100 publishing-limit conflict sits on Meta's own page. The live endpoint settles it.
- Instagram's creator help pages failed to load (404 and an empty page), so performance guidance beyond the 2023 ranking post and the 2026 originality post relies on secondary coverage.
