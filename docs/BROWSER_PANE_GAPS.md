# Browser pane — gap list vs. a real browser

## 2026-12-28: sound and passkeys (MC-1315 part c)

Measured on Windows build 26300 with the real pane launcher, CDP pipe and
`--headless=new`. Installed Chrome was 159.0.8154.113 and Playwright Chromium
was 151.0.7922.34. Each run used a fresh throwaway profile, a secure-context
`http://localhost` page and trusted input. The probes left the Runtime domain
disabled. The two engines ran in parallel. Tones lasted 0.9 seconds per source
at about −60 dBFS. Host output was measured on the browser process tree's
Windows render session using the default multimedia endpoint meter, without
listening to or recording the host mix. [Windows audio metering](https://learn.microsoft.com/en-us/windows/win32/api/endpointvolume/nf-endpointvolume-iaudiometerinformation-getpeakvalue)

| Probe | Installed Chrome 159 | Playwright Chromium 151 |
|---|---|---|
| Media without a gesture | `play()` rejected with `NotAllowedError`. AudioContext suspended | Same |
| Media after a click | `play()` resolved. Media advanced about 0.37 s in 0.4 s | Resolved and advanced 0.36–0.37 s |
| Web Audio after a click | Context running. Clock advanced about 0.40 s | Running. Clock advanced 0.40–0.41 s |
| Host render endpoint | Unmuted session, peaks 0.000916 for media and 0.001 for Web Audio | Same |
| Same launch with `--mute-audio` | Both peaks zero. Media time, element mute/volume and context state still behaved as above | Same |
| `Page.startScreenRecording({audio:true})` | Target audio in AV1/Opus fragmented MP4. Header alone at 2.4 s, media after stop | Command absent |

### Sound today and options

The page's observations match Chrome's documented fresh-origin autoplay
behavior. A headed control was not run. [Chrome autoplay policy](https://developer.chrome.com/blog/autoplay)

The pane sends JPEG frames to the viewer, with no audio track. Both engines
send unmuted sound to the host's default audio endpoint. A remote viewer hears
nothing through the pane while people at the host can hear the page at ordinary
volume. The mute flag is one launch-line change for a fresh browser instance.
It also silences local playback, sibling and agent tabs in the same process,
and Chrome 159's DevTools recording. Choosing silence only for an exclusively
remote pane takes scoping and lifecycle work because local and remote viewers
can share an already-running instance.

| Route | Windows headless | macOS and Linux headless | Latency, bandwidth, dependencies and risk |
|---|---|---|---|
| Native CDP tab recording | Chrome 159 measured. One visible tab was recorded while a sibling and a real background agent-read tab played distinct tones in the same Chromium. All three reported successful playback. Decoded audio contained the target's 431 Hz signal. The 877/1031 Hz bins were 83/103 dB below it. Under `--mute-audio`, the recording decoded to silence. Chromium 151 lacks the command. | Source uses the target's Chromium audio group and compositor, with screen-capture and AV1/libaom build gates. The source suggests support on both platforms for capable builds. Measurements were Windows-only. | Before stop, `IO.read` returned only the 36-byte MP4 file-type header at 2.4 s. After stop, two quiet test clips averaged 62–117 kbit/s total, 48–99 kbit/s Opus, before transport/base64. Live playback and tunnel latency are unmeasured. Chrome needs no extra installation to capture. The probe used ffprobe/FFmpeg only to inspect recorded bytes. Live use would need reliable fragment delivery, media demux or compatible viewer decoding, lifecycle limits and a separate host-suppression strategy. Medium investigation, large live feature. [Chromium implementation](https://chromium.googlesource.com/chromium/src/+/main/content/browser/devtools/protocol/media_recorder.cc) |
| Packaged MV3 extension, `chrome.tabCapture` into an offscreen document | API and full-headless extension support documented. Capture was not measured on either engine. | Same documentation applies to full desktop Chromium builds. Capture on both platforms is unmeasured. | Audio-only stream is tab-scoped and Chrome suppresses local playback of that tab by default. Runs outside the site's JS world and needs no Runtime domain, but page-level detectability and capture of protected media are unverified. Needs an installed extension and a trusted human start tied to the current tab, then Opus encoding/transport and viewer playback. Stable Chrome 137+ removed unpacked command-line loading. Automatic deployment and invocation in the pane need validation. Design budget 80–250 ms on LAN and 64–128 kbit/s stereo Opus plus framing and network overhead. Large. [Tab capture](https://developer.chrome.com/docs/extensions/reference/api/tabCapture) · [Headless extensions](https://playwright.dev/docs/chrome-extensions) · [Chrome installation change](https://developer.chrome.com/blog/extension-news-june-2025) · [Opus rates](https://www.rfc-editor.org/rfc/rfc7587.html) |
| OS process capture or a dedicated audio sink | Host output verified. WASAPI application loopback can include one process tree (Windows build 20348+). Capture itself is unmeasured. Default endpoint loopback mixes all apps. | macOS 14.2+ Core Audio process taps need audio-recording consent. ScreenCaptureKit filters audio by app. Linux PipeWire/PulseAudio can monitor a dedicated sink with a running user audio service. Both documentation only. | A browser process tree or audio sink includes all tabs routed there, including agent tabs. Chromium's audio service was a child in the Windows probe. Meets isolation only with a dedicated browser/audio boundary for the visible tab, which changes tab and signed-in context handling. Needs native capture code or a configured user audio service, plus encoding and transport. Same Opus bandwidth and LAN latency budget as extension, with OS-specific startup and buffer cost unmeasured. Large and high risk. [Microsoft loopback](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/) · [Core Audio taps](https://developer.apple.com/documentation/CoreAudio/capturing-system-audio-with-core-audio-taps) · [ScreenCaptureKit](https://developer.apple.com/videos/play/wwdc2022/10156/?time=341) · [PipeWire loopback](https://docs.pipewire.org/page_module_loopback.html) |

Page-side media hooks or `getDisplayMedia()` require a page-visible API or
change the page's media behavior, and general CDP screencast and Media events
carry images and diagnostics. These routes do not meet the requirements.
Neither tab-level candidate has established invisibility to every site.
Cast mirroring requires a Cast sink and does not expose a track to the pane.
[Cast protocol](https://chromedevtools.github.io/devtools-protocol/tot/Cast/)

An eventual stream needs a viewer gesture for playback, explicit ownership of
the selected human tab, revocation on switch or disconnect, and measured A/V
offset and tunnel bandwidth. Uncompressed 48 kHz stereo 16-bit PCM would
consume 1.54 Mbit/s before framing.

**Recommendation for Dave.** Consider scoped host mute as the small privacy
fix. For remote listening, test the extension's audio-only design first
because it can suppress host playback while retaining a per-tab stream. Keep
CDP recording as a Chrome-only candidate if fragment cadence and independent
host suppression can be demonstrated. An OS mix is unsuitable for the
shared-browser design.

**Decided 2026-12-28.** Throwaway panes launch with `--mute-audio`. Saved
profiles stay audible on the host. Streaming a tab's sound to the viewer is
not being built yet; test the extension route first if it is picked up.
Passkeys get a User Guide note, with no in-pane notice, because no reliable
signal says when a native prompt is open.

### Passkeys today and options

The page saw `PublicKeyCredential` on both builds.
`isUserVerifyingPlatformAuthenticatorAvailable()` and
`isConditionalMediationAvailable()` both returned true. On both builds,
`getClientCapabilities()` returned true for `conditionalCreate`,
`conditionalGet`, `userVerifyingPlatformAuthenticator`,
`passkeyPlatformAuthenticator`, and `hybridTransport`. Those answers do not
establish that the pane can display or control a native prompt.

| WebAuthn request | Installed Chrome 159 | Playwright Chromium 151 |
|---|---|---|
| Platform `create()`, resident key and UV required | Windows Security opened “Save your passkey” on the host for the localhost fixture. The page returned `AbortError` at 1,212 ms. The OS dialog stayed open after abort and browser exit. | `NotAllowedError` at 22 ms. Recorded no new dialog during this request. Chrome's concurrent dialog was already present at Chromium's host baseline, so this does not establish Chromium behavior with an idle Windows broker. |
| Cross-platform `create()`, resident key and UV required | `NotAllowedError` at 4 ms | `NotAllowedError` at 18 ms |
| Discoverable `get()`, UV required | `NotAllowedError` at 41 ms | `NotAllowedError` at 50 ms |
| `get()` with USB transport hint and synthetic credential ID | `NotAllowedError` at 3 ms | `NotAllowedError` at 18 ms |
| Conditional `get()` with a passkey autofill field | Pending until test abort, `AbortError` at 1,209 ms | Pending until test abort, `AbortError` at 1,213 ms |
| Page input after each result | Trusted click beacon in 1.5–3.1 ms | Trusted click beacon in 1.3–1.9 ms |

Each credential call had a 1.2 s page-side abort and a 3 s request timeout
hint. Neither engine returned a credential. The input desktop stayed
`Default` during polling. The other calls ran while the Chrome platform
create dialog could still occupy the Windows credential broker. The Chrome dialog remained on the host after the
browser exited, outside the screencast. Windows refused the targeted close and
UI Automation access. The dialog remained visible after targeted input. The fixture never selected
Continue and no credential was saved. The operator was asked to cancel the
specific localhost prompt. The probe used only localhost on Windows. Real security keys, remote phones,
macOS and Linux authenticators are unmeasured. The probe does not measure how
long a site without an abort waits or whether a provider-specific sign-in
works.

| Option | Size and limits |
|---|---|
| Explain the limitation and offer the site's own alternate sign-in flow or open the verified site on the viewing device | Small. A static help/status notice is feasible now. A prompt-specific notice needs a reliable native event. Page capability checks would yield false positives, and the measured Windows dialog appeared outside the pane. A sign-in on the viewing device creates a separate browser session unless the site explicitly supports a handoff. |
| Cancel the pending request | Medium investigation. The site can abort its own promise. The probe demonstrates that page abort and browser close did not dismiss the OS dialog. The documented CDP WebAuthn domain handles virtual authenticators. No native observation or cancel command was identified. A dashboard cancel should promise native dismissal only after an authenticated, request-bound browser/OS control proves it. |
| Use the viewing device's authenticator for the remote session | Large and security-sensitive. Native FIDO hybrid QR requires browser UI, a compatible phone, and BLE proximity to the browser host, so a tunnel alone does not make it work. A supported remote desktop with native WebAuthn redirection is a separate deployment option, with client/host constraints. No remotely completing in-pane flow was verified. [WebAuthn](https://www.w3.org/TR/webauthn-3/) · [FIDO hybrid](https://fidoalliance.org/passkeys/) · [Microsoft redirection](https://learn.microsoft.com/en-us/azure/virtual-desktop/redirection-configure-webauthn) |
| DevTools virtual authenticator | Small for a disposable test fixture, unacceptable as a remote sign-in substitute. Enabling the domain changes authenticator behavior, even with `enableUI`. It stores exportable private keys and can simulate presence and verification, changing what the relying party's result proves. The probe did not enable it. [Chromium handler](https://chromium.googlesource.com/chromium/src/+/main/content/browser/devtools/protocol/webauthn_handler.cc) · [WebAuthn CDP schema](https://chromedevtools.github.io/devtools-protocol/tot/WebAuthn/) |

**Recommendation for Dave.** A clear limitation notice is the smallest
honest offer. Defer a Cancel control and remote completion until a supported
native ceremony path is proven, including cleanup after abort.

## 2026-12-28: native save picker notice (MC-1315)

At 390 and 1280, Chrome 159 and Playwright Chromium 151 expose
`showSaveFilePicker` and reject it with `AbortError` in the pane. The legacy
DevTools file-chooser event has no input node or chooser request ID. Both builds
returned `-32601` for `Page.handleFileChooser`. A newer [DevTools protocol](https://chromedevtools.github.io/devtools-protocol/tot/Page/#method-handleFileChooser)
documents that command, but neither installed engine can give the page a
native handle over this route.

The actual [browser-fs-access](https://github.com/GoogleChromeLabs/browser-fs-access)
0.40.0 library chose its native branch in all four cases and propagated
the rejection. An explicit catch followed by a Blob and download anchor
delivered the file in all four cases. Feature detection alone can leave a
web app without its download fallback.

The pane reports an unavailable native picker in the active human tab.
The event also covers other native File System Access choosers because these
engines do not identify the type. Repeated requests share a five-second
notice limit. The existing HTML file input flow and normal download path
continue to handle uploads and website fallback downloads.

## 2026-12-28: fullscreen fits the pane (MC-1315)

On Chrome 159 and Playwright Chromium 151 at a dashboard width of 1280,
a native fullscreen request initially enlarged the page from 1120×685 to
1920×1024. The pane now fits the fullscreen viewport and frame back to
1120×685. The browser can report the initial larger size until its native
fullscreen event is processed and a resize follows. At width 390, the
existing phone viewport already kept the page at 390×732.

Setting window bounds while fullscreen exited fullscreen on both engines.
Updating screen dimensions alone changed the reported screen while leaving
the large viewport. A target-local viewport override sized both the page
and the screencast. Clearing it on exit alone restored the fullscreen
compositor size even though the browser window bounds were back to normal.
Restoring the visible size after clearing the override also restores the
page's original viewport and screen readings. Escape, the site's exit and
the dashboard's Exit fullscreen button all use Chromium's native exit.

## 2026-12-28: mail and app links (MC-1315)

Device handoff remains unavailable. At 390 and 1280 on Chrome 159 and
Playwright Chromium 151, same-tab anchors and scripted navigations to an
unregistered app scheme emitted Page navigation notifications.
Target-blank links emitted a window-open notification. The HTTP redirect
emitted notifications for its HTTP URL. Fetch interception at request and
response stages paused the HTTP request and its 302 response, but produced no
pause for the app URL in any of those cases. Without a browser-side gate
that can hold the launch before the host sees it, a dashboard confirmation
would be too late. The test did not invoke a registered local handler.

A future device handoff needs an explicit scheme allow-list limited to known
protocols. A refuse-list alone would let newly installed operating system
handlers through. Any browser-side interception also needs to cover direct
links, scripts, popups, frames and redirects before emitting a dashboard
prompt. No forwarding rule was added.

## 2026-12-28: print to PDF (MC-1315)

The dashboard's **Print to PDF** control and Ctrl+P save through the pane's
existing download path. An isolated-world observer catches trusted top-level
site prints immediately after a dashboard click or activation key. Neither
path uses a printer on the server. It requires a named profile and a
human-controlled web tab.

| Trigger | Chrome 159 | Playwright Chromium 151 |
|---|---|---|
| Pane control and Ctrl+P at 390 and 1280 | PDF delivered | PDF delivered |
| Site print button at both widths | Native beforeprint, then CDP reports a busy print job | Native beforeprint, then PDF delivered |

Chrome 159 stays busy after the site's own print request. A delayed retry
and a probe with the disable-printing flag returned the same CDP error. No
print-preview target appeared. The pane reports the busy job. Reloading
restores the pane control, verified at both widths. Other tabs and documents
are excluded, and the page still sees Chromium's native window.print.

Print and fullscreen share a context-scoped DevTools binding in the top
frame's isolated world. The pane reattaches it on cross-document navigation
and history restoration and drops replies from the previous document. This
setup leaves the Runtime domain disabled. The smoke checks that console
serialization invokes neither the page's Error stack formatter nor its
Proxy key trap, and that the binding is absent from the page's window.

## 2026-12-28: date and time controls (MC-1315)

The dashboard shows a picker for open native date, time, date-and-time, month
and week controls. It reads the focused field in an isolated world, closes its
Chromium popup, and uses Chromium's own editable segments to enter the choice.
The site can receive intermediate trusted events, as it does during direct
keyboard editing. The pane checks the final value and reports a rejected edit.
The picker is limited to human-controlled tabs.

Colour is still open. Native arrow and RGB keyboard edits produced trusted
intermediate values on both engines. Tab stops varied across runs and locales,
and the probes did not find a reliable way to target and verify an arbitrary
colour through the popup.

## 2026-12-28: address on a failed load (MC-1315)

When a top-level navigation ends at Chromium's error document, the address bar
shows the address reported in the frame's `unreachableUrl`. The pane's live
document URL still identifies the error document for reads and access checks.
Each tab has its own failed address and a successful navigation clears it.

## 2026-12-27: dropdown menus and permission measurements (MC-1315)

The pane displays the options from an open native `<select>` on desktop and phone. Chromium commits the choice through its own menu, producing trusted `input` and `change` events. Selects that already display their options in the page, including multiple-selection lists, keep their native controls. Initial measurements on installed Chrome 159 and bundled Chromium 151 found that native date-popup arrows generated intermediate page `input` events and plain text insertion into a date field left the value empty.

On the two engines, fresh permission queries reported `prompt`, but a native notification request returned `denied` and location returned error 1. A DevTools grant for a loopback test origin changed the permission query to `granted` for all five kinds in both the visible tab and a same-origin agent background tab in the same browser context. After the grant, location timed out after 2.5 seconds, and each engine enumerated one video input and four audio inputs on the Windows host. The probe did not open media streams, read clipboard data, display a notification, or return coordinates. Location, camera, microphone, notifications and clipboard read remain refused. Browser-context grants would reach the agent tab that shares the signed-in profile.

### HTTP sign-in

In both engines a top-level Basic or Digest challenge generates a Network 401 with `WWW-Authenticate` while Fetch is disabled. The existing Network observer identifies the challenge and the dashboard names the origin. After a person submits the prompt, the reader enables Fetch for that exact document GET and disables it when the retry answers. Other document methods receive a dismissible notice. Subresource, embedded-frame and proxy sign-in have no dashboard prompt. Agent-controlled tabs keep their separate Fetch lease and receive a human-only refusal notice. Chromium can reuse sign-in state across tabs in the same browser context. The pane omits the answered tab's traffic from the auth trace after sending the values to Chromium.

Ordinary navigation benchmark on Windows, 40 warm loads per arm and engine. Each loopback document loaded 12 uncached resources. The baseline was the picker-only commit. **Fetch enabled zero times in 160 navigations.**

| Engine | Pane command to load marker, median / p95 | Chromium load event, median / p95 |
|---|---|---|
| Chrome 159 | 38.40 / 69.54 → 40.18 / 63.92 ms | 18.35 / 20.70 → 19.45 / 26.12 ms |
| Playwright Chromium 151 | 31.17 / 141.65 → 30.94 / 136.00 ms | 22.80 / 29.25 → 22.25 / 26.67 ms |

## 2026-12-27: measured against installed Chrome (Ron: "behave more like real browser")

Baseline before the dropdown and HTTP sign-in changes above. Method: the real `_launch_browser`, throwaway profiles, a local page. The same
probe ran in the pane on its bundled Chromium 151, in the pane on installed
Chrome 159 (`MC_BROWSER_CHROMIUM`), and in a normal headed Chrome 159.

**Identity.** The pane runs Playwright's Chromium 151 while current Chrome is
159. Pointing it at the installed Chrome removes every difference found except
the reported screen size:

| | Pane, Chromium 151 | Pane, Chrome 159 | Normal Chrome 159 |
|---|---|---|---|
| Brand | Chromium 151 | Google Chrome 159 | Google Chrome 159 |
| Protected video (Widevine) | no | yes | yes |
| Speech voices | 4 | 23 | 23 |
| languages | en-US | en-US, en | en-US, en |
| formFactors | empty | Desktop | Desktop |

`browser_default_ua._full_version` returns None for the installed Chrome layout
(its manifest is in the version subfolder), so no `--user-agent` is passed and
shared workers would say HeadlessChrome again, the MC-1090 failure. Fix that
before switching engines.

A cookie and localStorage saved by 151 survived opening in 159 and going back
to 151 (Windows only; macOS and Linux keep the key under a different name for
Chrome and Chromium, not measured).

**Behaviour.** Same result on both engines:

| Feature | In the pane |
|---|---|
| Dropdown (`<select>`) | works by keyboard, but the open list is never drawn |
| Date picker | the calendar is never drawn |
| Location, notifications, camera, clipboard read | denied at once, the user is never asked |
| HTTP sign-in box (basic auth) | never asked, blank page |
| Save file picker | aborted |
| Print | returns at once, nothing happens, no message |
| `mailto:` and app links | nothing happens, no message |
| Drag and drop, PDF viewer, pointer lock | work |
| Fullscreen | the page is told 1920x1024 whatever the pane size |

See the [2026-12-28 sound and passkeys measurements](#2026-12-28-sound-and-passkeys-mc-1315-part-c).

Build order: (1) installed Chrome, (2) dropdowns and date/colour pickers,
permission questions, HTTP sign-in, (3) save, print, app links, fullscreen,
(4) sound and passkeys, after measuring.

## 2026-10-07: Google "This browser or app may not be secure" is back, pipe cause

Cause: the CDP pipe transport (`f01d0d6a`, 2026-10-05, backlog 6b313cb6)
launches Chromium with `--remote-debugging-pipe`, which turns on Blink's
AutomationControlled feature. Every tab then reports `navigator.webdriver ===
true`; the port transport MC-976 was measured on reports `false`. Google's
sign-in refuses that browser at the identifier step.

Fix: `_launch_browser` adds `--disable-blink-features=AutomationControlled`
(`_NO_AUTOMATION_MARKER`). The pipe stays; only that marker is turned off.

Measured with the real `_launch_browser`, an ephemeral profile and a made-up
address on accounts.google.com (stops before any password):

| Launch | navigator.webdriver | Google result |
|---|---|---|
| pipe (shipped default) | true | 3/3 "Couldn't sign you in" |
| port | false | 1/1 reached account lookup |
| pipe + flag | false | 3/3 reached account lookup |

`tools/smoke/browser_pane_ua.py` asserts `webdriver false` in root and popup,
but had crashed on `session['port']` (None for a pipe session) since the pipe
landed, so it never reached that check. It now uses the session's own
transport: rc=1 without the flag, rc=0 with it. `browser_pane_handoff.py`
had the same crash; past it, its first click landed too early on a pipe
session (popup never opened, flag or not; the pane itself opens cross-origin
popups fine, measured 3/3), so it now waits 1s like the UA smoke.

Two later fixed-code runs reached a text CAPTCHA instead of account lookup:
Google rate-limiting after nine identifier submissions from this IP in a few
minutes, not the browser rejection. Testing stopped there. The mobile pane
also reports `webdriver false` with the flag (fingerprint page, no Google).

Other tells still present, not shown to matter at Google's identifier step:
`outerWidth/outerHeight` 0x0, `screen` 800x600, no WebGL (`--disable-gpu`),
`Chromium` rather than `Google Chrome` brand. Running headed with the window
off-screen (`--window-position=-32000,-32000`) produced no screencast frame
at all, so headed mode is not a drop-in alternative.

## 2026-09-26: popup completion follow-up (MC-976)

The older gap table below is the pre-tabs baseline, not current status.
Popup tabs now attach to the original Chromium target. No replacement
window is created by the pane. `Target.targetDestroyed` and
`Target.detachedFromTarget` remove closed tabs and return focus to their
opener (`_handle_target_closed` in `mc/blueprints/browser_routes.py`). The
frontend renders that tab list from SSE (`static/js/browser-pane.js`).

**Confirmed defects and fixes:**

- Opening a second popup forcibly closed an existing live sibling. The
  pruning introduced in merge `748be4f` treated shared `openerId` plus
  `canAccessOpener` (or a blank URL) as proof of an abandoned attempt. It
  is not: independent windows and auth helper windows can share an opener.
  Removed automatic sibling pruning. Chromium still reuses named windows,
  pages can close their own windows, and users can close pane tabs.
- Returning to an opener without navigation left `session['live_url']`
  pointing to the popup. Fresh opener frames then carried the wrong address
  in SSE. `_switch_active_tab` now restores the selected tab's URL, including
  `about:blank` when appropriate.

**Reproduction and validation:**

`python tools/smoke/browser_pane_handoff.py` runs the real blueprint and
Chromium in an explicitly ephemeral profile against a local two-origin
fixture. On the pre-fix code, it passed the ordinary postMessage/self-close
flow but failed with `opening a sibling destroyed the first live popup`.
It also observed the popup address on fresh opener frames. With the fixes:

- Cross-origin postMessage and acknowledgement arrive; `window.close()`
  removes the popup, focus returns, and fresh opener frames arrive.
- A cross-origin iframe opens its own popup, forwards its result, and
  navigates the parent across origins to a `COOP: same-origin` page.
- Concurrent popups survive; the first can still deliver its result and
  close without destroying its independent sibling.
- `python -m pytest tests/test_browser_routes.py -o addopts='' -q`:
  **157 passed**. The obsolete tests requiring destructive sibling pruning
  were replaced by the real-browser overlap regression.

**Limit:** this does not establish the cause of the reported blank Google
popup after LinkedIn authentication. Authentication reportedly succeeded
and a manual LinkedIn refresh revealed it. The ordinary and iframe handoff
worked before these fixes. No authenticated Google flow was executed, no
existing profile was inspected or changed, and this local fixture is not a
substitute for a successful GSI sign-in test. Google's
[GSI setup documentation](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid#cross_origin_opener_policy)
also identifies COOP as a possible communication failure; that is a
provider/site hypothesis here, not a measured diagnosis. Do not bypass
COOP or force reloads/close windows based on a blank screen.

For a later user-authorized integration retry: load the patched backend,
close and reopen the pane normally with the same named profile (never
delete it). Existing authentication should be checked by visiting LinkedIn,
without signing out just to exercise this fix. On the next legitimate
Google login, expect the popup to close and its opener to regain focus. If
it remains blank, capture console/network/lifecycle evidence during that
attempt before refreshing; the provider-specific failure remains open.

## Original baseline (historical)

Tested live against the running Clayrune server (port 5199) via
`/api/browser/launch` + `/api/browser/input` + `/api/browser/read`, driving a
throwaway pane session against a local test page
(`newtab-link` / `window.open` / `alert()` buttons) and `example.com`. Not
from reading code alone — each verdict below names what was actually
observed. Ranked by how much it breaks the "feels like a real browser"
experience.

| # | Item | Status | Evidence | Size |
|---|------|--------|----------|------|
| 1 | New tabs / `target=_blank` / `window.open` popups | **missing** | Clicked a `target=_blank` link and a `window.open()` button; page origin never changed (expected — target is a new tab) but no way to see or reach the new tab exists. `grep` for `Target.*` CDP methods in `browser_routes.py`: zero matches — no `Target.setAutoAttach`, no second view. The new tab opens in a Chromium target the pane never attaches to; it's invisible and unreachable. | L |
| 2 | JS dialogs (`alert`/`confirm`/`prompt`) | **missing** | Clicked an `alert('hi')` button; the pane never froze and `/api/browser/read` kept returning live page text — consistent with headless Chromium auto-dismissing the dialog with no CDP listener installed (`grep` for `javascriptDialogOpening`: zero matches). Ron gets no dialog, no way to answer "OK/Cancel", and any page gated on a `confirm()` silently proceeds as if cancelled. | M |
| 3 | Right-click / context menu | **missing** | No `contextmenu` handling in `browser-pane.js` or `Input.dispatchMouseEvent` with `button: 'right'` in `browser_routes.py`. A right-click on the `<img>` only ever produces the *host* page's context menu (Clayrune's own), never the target page's (no "Open in new tab", "Inspect", "Copy link"). | M |
| 4 | File upload dialogs | **missing** | No `Page.setInterceptFileChooserDialog` / `Page.fileChooserOpened` anywhere in `browser_routes.py`. Clicking an `<input type=file>` inside the pane opens Chromium's native OS file picker on the **server's** desktop, invisible to Ron, blocking the page until something dismisses it. | L |
| 5 | Auth popups (Google/GitHub OAuth windows) | **missing** | Direct consequence of #1 — OAuth flows are exactly `window.open()` to a second origin. Confirmed via the same test as #1: no second target ever surfaces. Every third-party login inside the pane is currently a dead end. | L (shares work with #1) |
| 6 | Copy out of the page (page selection → host clipboard) | **partial** | `POST /api/browser/selection` exists and returns the page's selected text (confirmed by reading `browser_routes.py`), but there's no UI affordance in the pane to trigger a copy (no Ctrl+C wiring, no "copy selection" button) — paste-in (`browser-paste.mjs`) is fixed and working, copy-out is one-directional and manual only. | S |
| 7 | Keyboard shortcuts / IME composition | **missing** | No `compositionstart`/`compositionupdate` handling in `browser-pane.js` (grep: zero matches) — CJK/IME input can't compose inside the pane, only land as raw keydowns. Browser-level shortcuts (Ctrl+F find-in-page, Ctrl+L focus address bar as the *page* sees it) also aren't forwarded — only whatever `Input.dispatchKeyEvent` passes through raw. | M |
| 8 | HiDPI sharpness | **not verified this session** | Screencast is capped at `VIEW_W+chrome × VIEW_H+chrome` JPEG frames (quality 55) with no `deviceScaleFactor` override visible in `_run_cdp`; on a HiDPI display this will look soft compared to a real browser window. Not re-tested live this pass (no HiDPI display available to compare against) — carried over from reading the capture path. | S |
| 9 | Address bar / back / forward / reload | **working** | Live-tested: address input at `browser-pane.js:145` accepts a URL and Enter navigates; back/forward/reload buttons wired to `_bpSend({type:'back'|'forward'|'reload'})` at lines 215-217, routed to `history.back()/forward()`/`Page.reload` in `browser_routes.py:_input_commands`. No gap. | — |
| 10 | Scroll smoothness / frame rate | **working** | Live-tested via `wheel` events (`browser-pane.js:283`) forwarded as CDP `Input.dispatchMouseWheel`; screencast re-arms correctly and frames kept advancing through scrolling and multiple navigations in this session. Perceived smoothness is JPEG-screencast-over-SSE, not a native paint path, so it will never be pixel-identical to a real window, but nothing is broken. | — |

## Not it — print

Not tested live this pass (no printable test page reachable without leaving
the sandboxed local test server); `Page.printToPDF` isn't referenced anywhere
in `browser_routes.py`, so it's presumed missing on the same basis as #1–#4,
but that's a code-absence inference, not an observed failure, so it's left
off the ranked table above rather than reported as confirmed.
