# Agent-owned browser tabs (MC-1079, MC-1228)

Browser tab ownership lives in `mc/browser_agent_tabs.py`. Desk profile selection lives in `mc/desk_browser_profiles.py`.

## API contract

A managed caller can launch into an already-open named profile after a person enables Operate and approves that profile. A manual chat can also launch using its own approved IP addresses. `POST /api/browser/launch` opens or reuses a guarded background tab for the verified caller using the same policy as `/api/browser/act`. Omitting the URL opens a blank guarded tab or returns the caller's existing tab.

```json
{"session_id":"agent-tab-...","target_id":"CDP-target-id","agent_tab":true,"reused":true,"url":"https://example.com/","profile":"main"}
```

Use the returned `session_id` for screenshots, elements, actions, and Stop. A managed caller can stop its own lease. The dashboard can still stop the pane, activate or close tabs, answer dialogs and file choosers, use input and Copy, and receive binary and event-stream frames. These dashboard endpoints refuse attributed agents. They also refuse unresolved attribution while Operate is enabled. With Operate off, an unresolved dashboard caller can use its existing controls. A missing Origin alone does not prevent dashboard controls, including frame GETs.

Stop closes only the owned target and its CDP connections. A failed close retains the handle for retry; it never falls back to closing the browser. Closing the pane drops its handle connections; named browser teardown continues to close Chromium gracefully to flush cookies. Handles are runtime-only and disappear on server restart.

An existing unresolved stream ends when it next tries to send after Operate is enabled. Launch uses dashboard browser metadata when caller attribution has no managed owner. A bare launch request requires a verified managed owner. Dashboard launches into an already-open profile continue to navigate the visible tab. The server has a separate internal background-tab helper for trusted workflows.

Chat browser markers render **Open in browser pane** and **Attach browser pane** buttons. A click opens the shown URL or attaches the existing pane. Live output and transcript replay only render the controls.

Raw `/api/browser/read` requires a dashboard caller or a managed session with a server-recorded manual trigger. The check runs before the pane or agent-tab lookup and applies independently of the steward fence. Unattended text reads use the separately authorized `/api/browser/read-digest`. Pick and hover require Origin and use the shared dashboard gate.

## Unattended browser controls

This feature defaults to off on every server start. Search Settings for
**Unattended browser operate** and save through the dashboard passcode prompt.
Operate requires Chromium CDP over an anonymous pipe. On Windows, macOS and
Linux, ordinary pane launches use a pipe by default. A `browser_cdp_pipe: false`
setting or a launch that requires port-aware proxy flags uses a WebSocket.
Enable refuses while a WebSocket pane is running, and each managed operation
also checks the selected pane's transport. Open the profile in the dashboard
before starting a managed lease.

Turning off Operate or clearing the profile's domain list takes effect without
a passcode. A verifier mismatch clears both the switch and every domain grant.
An already authenticated LAN dashboard can still submit a standalone reduction
with its existing session cookie if the auth file is damaged.
The switch and domain grants live in server memory. Existing on-disk values
grant no authority. The dashboard passcode verifier is pinned at boot and
refreshed after an authorized passcode change. Operate checks both the pinned
and current on-disk verifier. The installed server and initial dashboard
passcode store are part of the trusted bootstrap. The vault restart pipe has
no independent proof for granting Operate, so restart clears both approvals.

### Security boundary

The pane guards Clayrune routes against hostile page content and overreach by
attributed callers. A local process running as the same OS user can access
the signed-in profile outside these routes and can change the boot-time
verifier before a cold start. Protecting that bootstrap and separating agent
OS identities requires a separate isolation design.

Screenshots and element maps report `target_id` and `document_id`. Coordinate
and selector actions must echo both fields. A different visible tab or main
document returns HTTP 409 with `error: "stale"`. Element refs belong to the
document that issued them. Full-page captures restore capture-induced viewport
movement only while the capture's scroll position still matches. Intervening
dashboard input or scroll invalidates the click mapping. The PNG still returns
with `mapping_valid: false` and a null `input_mapping`.

Dropdown actions confirm the selected option before firing events. A committed
action reports `committed`, `post_event_value`, and `options_rebuilt` in its
success response. If an input handler reverts the selection, the action skips
the subsequent synthetic change event.

`/api/browser/screenshot`, `/api/browser/elements` and `/api/browser/act` use
the separate **Agent operate** grant. The first request to a running pane
reserves a tab for the verified managed caller, in the same Chromium profile.
Starting with `act` and `action:"navigate"` supplies its initial URL explicitly.
Manual chats can use that policy for managed navigation or use **Allow a
chat**. With neither path in use, attended controls using a pane ID still
follow the visible dashboard tab. The returned session ID identifies the
guarded tab for later calls.

The browser-level guard waits for recursive child auto-attach, network,
cache-bypass, service-worker-bypass and Fetch acknowledgements before resuming a
paused lease target. A recursive attach failure revokes its lease. Other setup
failures close a held popup or revoke the lease for a root or frame.
The guard checks HTTPS requests against the domain grant and adds a policy for
script connections, images, workers, and downloads before the response renders.
Reconstructed responses still use Chromium's local-network access checks.
Document bodies are capped at 16 MiB each, 24 MiB across a lease and 64 MiB
across the server process. The guard admits up to four pending documents per
lease and sixteen per process. Excess responses are aborted.
The human tab keeps its normal network and download behavior.

### Manual chat IP grants

**Allow a chat** creates an in-memory approval for a registered manual
session and a named profile. It reuses that profile's guarded tab
transport without using the unattended Operate switch. The same exact IPv4
or IPv6 address must pass approval, frame and intercepted request checks.
The checks refuse loopback, unspecified, link-local and the server's
interface addresses and apply the Clayrune origin block. HTTP and HTTPS
are supported. DNS names are deferred. The grant survives turn status
changes and is available to the owning chat's CLI process tree. Viewing,
approving and revoking grants require the dashboard passcode. A grant expires
in four hours and ends on revocation, session removal or replacement, a change
away from the manual trigger, profile removal or replacement, or server restart.
Recreating the profile under the same name requires a fresh approval. The lease
closes when it loses authority.

The page reader adds the lease tab to the tab strip and routes agent commands
to it even while the dashboard displays another tab. The lease uses the same
profile and cookies. Closing the tab, revoking or changing its operate domains,
turning Operate off, or leaving it idle for two minutes ends the lease. A lease
keeps ownership of detached tabs until Chromium reports destruction. The agent
control routes require a lease connection to use a leased target even when it
is visible in the dashboard. The reader rechecks each queued command before
dispatch and rechecks the page IP for input on chat-granted tabs. Disable and
file publication use the same lock. Commands already sent to Chromium can finish.
The dashboard streams and input require a resolved dashboard caller while a
chat-granted tab is visible. An unresolved stream closes if such a tab becomes
visible after the stream opens.

Unattended actions use a selector or element reference. Native key, hover,
coordinate-click and custom-control typing requests are refused because their
recipient can change between inspection and dispatch. Dialogs stay with the
tab that opened them and appear when that tab is selected in the dashboard.
The dashboard echoes the prompt's generation so a delayed answer to a previous
dialog cannot answer its successor.

## Desk profiles

New accounts default to configured `browser_default_profile`, or `main`. The first account on a different site shares it. A second same-site account gets a distinct default (X OAuth uses its stable account-id suffix so a held sign-in's profile stays the same across Save). Explicit LinkedIn sharing remains allowed for personal profiles, Pages and unknown destinations.

Saved browser setup/read references remain authoritative. Legacy store binding keeps its old per-account profile names. New OAuth accounts record an internal creation-time `oauth_profile_binding`, independent of the credential reference, so attachment still refuses a corrupted or foreign reference and changing the configured default cannot redirect an existing OAuth binding. Legacy OAuth accounts retain their deterministic profile names. Profile directories are never moved or deleted by this change. OAuth bindings take precedence over separate browser-read/sign-in bindings. Per-account vault naming remains unchanged. Shared default profiles are never a cancelled flow's disposable profile; the Higgsfield singleton engine keeps its existing lifecycle.

The sign-in options metadata includes `default_profile`, selected against workspace accounts. The login screen uses it while retaining explicit choices and saved-account defaults. Connect profile validation accepts the native browser profile contract (up to 64 lowercase letters/digits/dots/hyphens/underscores, no `..`), so configured defaults such as `shared.main` work. Desk's X pane reader selects the established `HiddenTabReader` when the profile is running, rather than treating that as fatal. Actual failure to create a tab can still return `profile_in_use`.

## Verification

New backend tests use temporary profile roots and local HTML only; no account sign-in or operator profile contents are used. Existing pane smokes include public LinkedIn/Google navigation in temporary profiles.

- `pyright mc/browser_agent_tabs.py mc/desk_browser_profiles.py`: rc=0, 0 errors/warnings.
- `node --check static/js/desk-v1-connect-login-step.js`: rc=0.
- `git diff --check`: rc=0.
- Broad post-rebase run: `python _scratch/mc1079_checks.py pytest`: **3060 passed, 2 failed**, 586.23s, rc=1. One assertion enumerating stored fields needed the new independent OAuth binding field (corrected); the other was a transient `non_html_content` result in the real-Chromium WebRTC negative-control probe. No test was skipped or weakened.
- Both failed checks are rerun together with the exact command below; the browser-setup module independently passes 107 checks, and the WebRTC control independently passes its isolated rerun. Latest browser-route/adoption/auth coverage: **245 passed**, rc=0, including the concurrency fix made during the broad run. This is full coverage plus targeted correction, not a claim that the broad run itself returned rc=0.
- Pane smokes: 17 of 18 distinct files pass. `browser-pane-mobile-typing.mjs` returns rc=1 on the real-backend, no-viewport-meta field tap (typing never reaches the field); the unchanged main checkout reproduces the same coordinates and failure. No MC-1079 adoption occurs on that fresh throwaway launch. It remains a separate existing defect. The initial public LinkedIn navigation timeout passed on the branch rerun; baseline also showed this public-site timing failure.
- No operator sign-in, live named-profile modification, server restart, merge, push or deployment was performed.

Pane matrix after rebasing onto master (each command is `node <file>.mjs` from `tools/smoke`; the registered runner passes the equivalent absolute path to Node):

| File | rc |
|---|---:|
| browser-pane-batch-b | 0 |
| browser-pane-binary-stream | 0 |
| browser-pane-coords | 0 |
| browser-pane-fit | 0 |
| browser-pane-ime-shortcuts | 0 |
| browser-pane-maximize | 0 |
| browser-pane-minimize-downloads | 0 |
| browser-pane-mobile | 0 |
| browser-pane-mobile-navigate | 0 |
| browser-pane-mobile-render | 0 |
| browser-pane-mobile-site | 0 |
| browser-pane-mobile-typing | 1 (baseline defect above) |
| browser-pane-real-frames | 0 |
| browser-pane-tabs-dialog | 0 |
| browser-paste | 0 |
| browser-pick | 0 |
| desk-v1-connect-login-step | 0 |
| desk-v1-connect-browser-permission | 0 |

The main checkout's smoke dependency directory was linked with a junction, without installing packages. The junction is removed before the final commit. Dashboard boot smoke is not required here: `static/index.html` is unchanged; the two Connect smokes exercise the edited login UI. Auth-observer integration is also checked with `tests/test_browser_auth_diagnostics.py`.

Exact foreground commands (the scratch runners register their PID with Process Manager before invoking pytest/Node):

```text
python _scratch/mc1079_checks.py pytest
  rc=1; 3060 passed, 2 failed (reasons above)
python _scratch/mc1079_focused.py tests/test_browser_agent_tabs.py tests/test_browser_routes.py tests/test_browser_auth_diagnostics.py -o addopts=-ra -q
  rc=0; 245 passed
python _scratch/mc1079_focused.py tests/test_desk_connect_browser_setup.py -o addopts=-ra -q
  rc=0; 107 passed
python _scratch/mc1079_focused.py tests/test_desk_connect_browser_setup.py::test_a_setup_grants_nothing_and_leaves_the_read_route_alone tests/test_desk_connect_real_chromium.py::test_negative_control_the_old_flag_name_leaks -o addopts=-ra -q
  rc=0; 2 passed in 11.37s
python _scratch/mc1079_checks.py smokes
  rc=1; 17/18 pass, mobile-typing baseline defect
pyright mc/browser_agent_tabs.py mc/desk_browser_profiles.py
  rc=0; 0 errors/warnings
node --check static/js/desk-v1-connect-login-step.js
  rc=0
git diff --check
  rc=0
```

The broad runner's pytest argument list is reproduced here without its local process-registration wrapper, for use from any checkout:

```python
from pathlib import Path
import pytest
raise SystemExit(pytest.main([
    'tests/test_browser_agent_tabs.py', 'tests/test_browser_routes.py',
    'tests/test_browser_agent_read_hidden.py', 'tests/test_desk_browser_profiles.py',
    *[str(p) for p in sorted(Path('tests').glob('test_desk*.py'))],
    '-o', 'addopts=-ra', '-q',
]))
```

## Ron's five-line UI test (after Dave integrates and restarts)

1. Keep the `main` pane on a page and note its address; run an authorized agent launch using `profile:main` to another page.
2. Confirm the pane stays on your page; the agent receives a different `agent-tab-...` handle.
3. Have the agent navigate/read with that handle, then Stop it; your page and browser remain open.
4. Add the first account on a new site: the suggested profile is `main` (or your configured default); add a second on that site: it suggests a separate profile.
5. Reopen an older saved connection: its original profile stays selected; cancel an OAuth setup on `main` and confirm the shared profile remains saved.
