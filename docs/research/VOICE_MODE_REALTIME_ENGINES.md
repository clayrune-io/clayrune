# Voice mode for Clayrune agents: realtime speech engines (2026-12-17)

Research only. No code, signups or spend. Asked by Dave for Ron: full-duplex
voice from the Android Capacitor app and the desktop browser, with barge-in,
natural turn-taking and emotion in both directions, talking to agents whose
"brain" is a Claude Code / Codex CLI session that takes seconds to minutes per
turn.

**Verdict:** the assumed architecture (a realtime speech model as the live
front, relaying work to the slow agent session and speaking results back) is
correct, and it is now what the vendors themselves ship. Anthropic does exactly
this in Claude Code voice calls, but offers no API for it. For v1 use
**OpenAI GPT-Live-1.1 with client delegation**: about **$36 to $45 a month**
at 30 min/day. What we give up: documented emotion recognition (no current
realtime API documents it) and Gemini Live 1's price (about 4x cheaper, but
not full duplex).

## Method and coverage limits

- Primary vendor pages were read on 2026-12-17 (OpenAI developer docs and
  pricing, Google AI Studio docs/changelog/pricing, Anthropic changelog, docs
  and help center, ElevenLabs pricing/docs/changelog, Hume, Sesame, Kyutai).
  Third-party blogs were used only to locate pages; where they disagree with
  the vendor page, the vendor page wins and the blog is not cited as fact.
- Some long vendor pages were read through a summarising fetch tool, not
  verbatim. Claims resting on such a summary are marked **[S]**.
- Nothing was run. No latency was measured. Vendor latency claims are
  marketing until we measure them on the phone over the tunnel.
- Not covered: Azure/AWS realtime voice, Cartesia, Deepgram Voice Agent,
  Ultravox, Retell/Vapi/Bland orchestration platforms. Absence here is not
  evidence they are worse.
- **Older than 6 months** is flagged with (OLD).

## 1. Engines

| Engine | Full duplex | Barge-in | Emotion in | Emotion out | Tools / delegation | Price | Source (date) |
|---|---|---|---|---|---|---|---|
| **OpenAI GPT-Live-1.1** | Yes: "can listen while it speaks" | Yes; "may keep speaking briefly after an interruption" | Not documented | Delivery steerable by prompt ("a whisper or an animated explanation"); ~30 voices + custom voices | `function_calling`; **Responses delegation** or **client delegation** (your app is the backend) | $0.05/min active, $0.02/min standby (WebRTC only), billed per second; WebRTC start bills 15 s | [pricing](https://developers.openai.com/api/docs/pricing), [model](https://developers.openai.com/api/docs/models/gpt-live-1.1), [guide](https://developers.openai.com/api/docs/guides/live); 1.1 + standby in [changelog](https://developers.openai.com/changelog) 2026-11-19 |
| OpenAI GPT-Live-1 | Yes | Yes | Not documented | As above | As above | Same | GA 2026-09-10; **deprecated, shutdown 2027-06-01** ([model page](https://developers.openai.com/api/docs/models/gpt-live-1)) |
| OpenAI gpt-realtime-2.1 / -mini | Half duplex (VAD turn-taking) | Yes (VAD) | Not documented | Voice + instructions | Function calling; no async option found in Realtime docs (async `async: true` is documented only for the Responses API) | Per token: $32 in / $64 out per 1M audio tokens (mini $10/$20); cached in $0.40 | [pricing](https://developers.openai.com/api/docs/pricing), [async tools](https://developers.openai.com/api/docs/guides/async-tool-calling) |
| **Google gemini-live-1** | Not claimed (VAD half duplex) | Yes: generation cancelled when VAD detects interruption | Affective dialog **not supported** | 2,000+ preset voices, 70+ languages; no tone control found | Async (`NON_BLOCKING`) functions by default; scheduling `INTERRUPT`/`WHEN_IDLE`/`SILENT` (not when thinking level is set); text turns can be injected | Per token: audio in $3/1M (~$0.005/min), out $12/1M (~$0.018/min); free tier exists | [changelog](https://aistudio.google.com/docs/changelog) GA 2026-12-16, [pricing](https://aistudio.google.com/docs/pricing), [capabilities](https://aistudio.google.com/docs/live-api/capabilities), [tools](https://aistudio.google.com/docs/live-api/tools) |
| Google gemini-live-duplex-1 | Yes: "one continuous full-duplex timeline", backchannels | "Smooth barge-in" | "Not applicable (native full-duplex prosody)"; nothing explicit | Preset voices, English-optimised | Async functions only; **tools over ~20 s "can cause filler speech or made-up answers"**; **no mid-session text/context injection** | $0.09/min billed per second **including silence**; standby $0.02 "coming soon" | v1beta 2026-12-16; [duplex guide](https://aistudio.google.com/docs/live-api/duplex), [model](https://aistudio.google.com/docs/models/gemini-live-duplex-1) |
| Google gemini-4-live / 3.8-live | No | Yes | Affective dialog marked **removed** | Voices | Non-blocking default | Same token rates as live-1 | released 2026-12-02 / 2026-09-15, [models](https://aistudio.google.com/docs/models) |
| Google gemini-2.5-flash-native-audio-preview-12-2025 (OLD) | No | Yes | **Only Google model with affective dialog** | Yes | Sync + async | $3 / $12 per 1M | shutdown 2027-03-31 ([models](https://aistudio.google.com/docs/models)) |
| **Anthropic** | Claude app voice mode: barge-in yes ("just start talking. Claude will stop and listen") | Yes | Not documented | Not documented | Claude Code voice calls "pass your requests to the session"; approvals stay on screen | Included in Pro/Max/Ultra/Team; **no developer speech API** | [Claude Code changelog](https://claude.com/changelog/voice-conversations-in-claude-code) 2026-12-15, [desktop docs](https://code.claude.com/docs/en/desktop#talk-to-claude-in-a-voice-call), [help](https://support.claude.com/en/articles/11101966-use-voice-mode), [release notes](https://platform.claude.com/docs/en/release-notes/overview) (no speech entries Dec 1 to 17) |
| ElevenLabs Agents | Cascade (STT + LLM + TTS), "proprietary turn-taking model" | Configurable interruption | Not documented | **Eleven v4 "most emotive", audio tags, Expressive mode** (default off since 2026-12-07) | Client tools, MCP, system tools, custom LLM endpoint; `response_timeout_secs` on realtime tools | $0.08/min beyond plan quota, LLM billed separately; Pro $99/mo incl. 1,238 min | [pricing](https://elevenlabs.io/pricing/agents), [docs](https://elevenlabs.io/docs/agents-platform/overview), [changelog](https://elevenlabs.io/docs/changelog) to 2026-12-14 |
| Hume EVI | Unknown | Unknown | Was Hume's selling point | Was Hume's selling point | Unknown | Unknown | EVI docs URL now serves an "Audio Decisions API" page; pricing page lists no EVI ([hume.ai/pricing](https://www.hume.ai/pricing)). A shutdown is reported by one blog, not confirmed by Hume. **Treat as unavailable.** |
| Sesame | n/a | n/a | n/a | n/a | n/a | No developer API found; consumer app only | [sesame.com](https://www.sesame.com); CSM post 2025-02-27 (OLD) |
| Kyutai Moshi / Unmute (open) | Moshi: yes (~200 ms claimed in the 2024 paper, OLD) | Yes | No | No | MoshiRAG adds async retrieval (2026-04-30, OLD) | Self-host GPU; licence not stated on homepage | [kyutai.org](https://kyutai.org), [MoshiRAG](https://kyutai.org/blog/2026-04-30-moshi-rag/), [Moshi paper](https://arxiv.org/abs/2410.00037) |

**Emotion, plainly:** no realtime API read today documents recognising the
user's emotion from their voice. Google removed affective dialog from every
model after the 2.5 preview, which shuts down 2027-03-31. Hume, the vendor
built around it, no longer lists EVI. Speech-to-speech models hear prosody
natively, so some sensitivity is likely, but nobody commits to it. Expressive
**output** is available: GPT-Live by prompt, ElevenLabs v4 most explicitly.

**Is there something better than a front model?** Anthropic's Claude Code
voice call is the same pattern done first-party, and on Ron's subscription it
costs nothing extra. It cannot reach Clayrune: it runs only in the Claude
desktop Code tab and claude.ai/code, not mobile, and has no API or SDK. Worth
Ron trying for direct Claude Code sessions; it is not a Clayrune engine.

## 2. Android WebView and desktop, through the Cloudflare tunnel

Key point: with WebRTC, **audio never goes through the tunnel**. The phone or
browser streams media straight to the vendor. The tunnel only carries a small
HTTPS call to our Flask server to start the session, and the agent-relay
traffic.

- **GPT-Live:** browser POSTs its SDP offer to *our* server; the server calls
  `POST /v1/live/sessions` with the project API key and returns the answer.
  The key stays on the server. WebSocket is a supported alternative (server
  holds the key there too). Works through the tunnel as an ordinary HTTPS
  request. [WebRTC guide](https://developers.openai.com/api/docs/guides/voice-webrtc?api=live)
- **Gemini Live 1 / Duplex:** server creates the interaction and mints a
  token; browser connects directly (WebRTC via Live Interactions, or WebSocket
  with ephemeral tokens, TTL 30 min default, max 20 h). "Never embed your
  long-lived GEMINI_API_KEY in browser or mobile code."
  [Live Interactions](https://aistudio.google.com/docs/live-api/live-interactions)
- **ElevenLabs:** web/React/Kotlin SDKs and a WebSocket API; signed URLs keep
  the key server-side.

**Our Android app (checked in the local `clayrune-mobile` checkout):**
- It loads the dashboard from a remote **https** origin, so `getUserMedia`
  has the secure context it needs.
- `RECORD_AUDIO` is declared in `AndroidManifest.xml`.
- Capacitor's `BridgeWebChromeClient.onPermissionRequest` maps
  `AUDIO_CAPTURE` to a `RECORD_AUDIO` runtime request. Android requires that
  callback ([PermissionRequest](https://developer.android.com/reference/android/webkit/PermissionRequest)).
- **Unproven:** today's in-app dictation uses the native Capacitor
  SpeechRecognition plugin (`static/js/composer-extras.js`), not
  `getUserMedia`, so WebView mic capture has never actually run in our app.
  First spike: open a WebRTC mic stream in the APK.
- **Open risk:** whether a WebView WebRTC call survives screen-off or app
  backgrounding. Hands-free "phone in pocket" use likely needs a native
  foreground service. Not researched to a source; must be tested.
- **Desktop:** fine on `localhost` and the tunnel (both secure contexts).
  **Not on `http://<lan-ip>:5199`**: browsers block `getUserMedia` on plain
  http, so LAN users would need the tunnel or https.

## 3. Handing work to a slow agent and talking while it waits

Patterns real products ship, all dated December 2026 unless flagged:

1. **Explicit handoff with spoken and silent channels (OpenAI client
   delegation).** The voice model emits `session.delegation.created` (metadata
   only; the app builds the task from the transcript). The app returns
   `session.commentary.append` (spoken; the model paraphrases) or
   `session.thinking.append` (silent context), up to 500 tokens each, and may
   send them **at any time**, so progress and late results can be pushed
   unprompted. Backend work continues when the user interrupts; the app
   decides whether to cancel. OpenAI warns: "A spoken promise such as 'I'm
   checking that' does not confirm that backend work has started." No pending
   timeout is documented. [delegation guide](https://developers.openai.com/api/docs/guides/live-delegation)
2. **Non-blocking function calls with scheduling (Gemini).** The function
   result is delivered with `INTERRUPT`, `WHEN_IDLE` (speak when the user
   stops) or `SILENT` (absorb into context). Duplex has the async model but
   warns past ~20 s, and accepts no injected text, so minute-long agent turns
   do not fit it. [tools](https://aistudio.google.com/docs/live-api/tools)
3. **Voice front passes requests to a coding session; approvals stay on
   screen (Anthropic Claude Code voice calls).** The front "keeps the
   conversation going, doing what you ask and reporting back." Permission
   prompts are answered visually, not by voice.
   [changelog](https://claude.com/changelog/voice-conversations-in-claude-code)
4. **Background jobs that outlive the call (ElevenLabs Routines, beta
   2026-12-07, up to 31 days)** for work that should finish after you hang up.

What this means for Clayrune's bridge (design inputs, not a spec):
- The front model owns conversation; the Clayrune session owns work. One
  front per call, routed to one agent session (or to Dave, who dispatches).
- Every handoff gets a Clayrune job id; the front only says "started" after
  our server confirms the dispatch (OpenAI's own warning above).
- Stream agent progress (tool-start events Clayrune already emits) as
  `thinking.append`; speak only milestones, questions and the final result as
  `commentary.append`, kept under 500 tokens (summarise long results; send
  detail to the chat).
- Agent questions (`mc:question`) and permission prompts: speak the question,
  accept a spoken answer for plain choices, keep destructive approvals on
  screen, as Anthropic does.
- Use standby: while the agent grinds and nobody speaks, GPT-Live bills
  $0.02/min instead of $0.05/min.
- Voice transcript and every relayed task should land in the chat log, so a
  dropped call loses nothing.

## 4. Recommendation

**v1 engine: OpenAI GPT-Live-1.1, client delegation, WebRTC.**
- Only GA full-duplex engine with a documented hand-off protocol built for an
  app-owned backend, unsolicited spoken updates, and a cheap idle rate.
- Model-agnostic backend: our Claude/Codex sessions stay the brain; OpenAI
  bills only the voice layer.

**Cost at 30 min/day (~900 min/month), voice layer only:**
- All active: 900 x $0.05 = **$45/month**.
- If a third of each call is idle waiting on the agent: 600 x $0.05 +
  300 x $0.02 = **$36/month**.
- Plus 15 s billed per WebRTC session start (10 calls/day adds about $3.75).
- Agent work runs on Ron's existing Claude/Codex plans; not counted.

Comparison at the same usage (vendor list prices, our arithmetic):
- Gemini Live 1: about $4.50 input + ~$5.40 output (if Ron listens a third of
  the time) = **~$10/month**, before any per-turn context re-billing, which
  the pages read did not settle. Treat as $10 to $30.
- Gemini Live Duplex 1: 900 x $0.09 = **$81/month**, silence included.
- ElevenLabs Agents: Pro plan **$99/month** covers it, LLM extra unless a
  custom-LLM endpoint points at our bridge.

**What we lose versus the best of each:**
- **Emotion in:** nobody documents it today; Gemini 2.5 native audio did and
  dies 2027-03-31. Not a loss specific to GPT-Live.
- **Price:** Gemini Live 1 is ~4x cheaper and has 70+ languages, but it is
  half duplex (VAD barge-in only, no backchannels).
- **Most expressive voice:** ElevenLabs v4 with audio tags is more explicit
  than GPT-Live's prompt steering.
- **Vendor coupling:** a second AI vendor in the loop. GPT-Live-1 already has
  a shutdown date nine months after GA, so expect model churn; keep the
  engine behind a small adapter so Gemini Live 1 can be swapped in.

## Open questions before building

1. Does WebView `getUserMedia` + WebRTC actually work in our APK, and does it
   survive screen-off? (Spike, half a day.)
2. GPT-Live maximum session duration: not found; only a 128k-token context
   window with an engine replacement past 90%.
3. End-to-end latency phone -> OpenAI -> our server -> agent -> back:
   unmeasured.
4. Privacy: Ron's voice and agent summaries go to OpenAI. Needs Ron's
   explicit OK, and a per-project opt-out for anything sensitive.
5. Whether Gemini Live 1's per-token billing re-charges accumulated context
   each turn (decides whether it is $10 or $30/month).
