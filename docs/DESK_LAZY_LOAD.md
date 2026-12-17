# The Desk loads on first use (MC-1262)

## What loads when

| File | Where it is loaded | Why |
|---|---|---|
| `static/js/desk-v1-loading.js` + `static/css/desk-v1-loading.css` | `index.html` tags (boot) | Paints the Desk home page's loading frame before anything else of the Desk has arrived. No imports, no dependency on the rest of the Desk. |
| `static/js/desk-load.js` | `index.html` tag (boot) | Imports the entry when the Desk opens or another feature calls DeskLoad.ready(). All callers share one promise. |
| `static/js/desk-v1-entry.js` | `import()` from `desk-load.js` | The ONE list of the Desk's scripts (`MODULES`) and stylesheets (`STYLES`). Imports the scripts strictly in list order, which is the order the old `<script>` tags had. |
| everything else `desk-v1-*` | the entry | Not in `index.html`. |

**A new Desk script or stylesheet goes in `desk-v1-entry.js`, never in `index.html`.**
`tests/test_desk_entry.py` fails if a Desk tag reappears in `index.html`, or if a file on disk is unreachable from the entry. `tests/test_desk_v1_flag.py` pins the store-before-shell order.

## Opening the Desk

`openDesk()` (`desk-open.js`) calls `DeskLoad.open()`.

* Desk already loaded: `deskV1Open()`, same JS turn.
* Not yet loaded: a Desk window (the `__desk` modal) opens in the same JS turn with the home page's loading frame (`DeskV1Loading.preloadHTML`), and swaps to the real Desk when the single load settles. A second click does not stack a second window and does not start a second load. Closing the window before the load finishes cancels the swap, not the load.
* The load failed: the same window shows the error with **Try again** (no endless spinner).

Once the real Desk is open, its own gate (`desk-v1-shell.js` `_renderStoreGate`) paints the same frame, with placeholder rows, until the workspace read answers; a failed read shows its error inside that frame with Try again.

## Non-Desk code that needs Desk code

`await window.DeskLoad.ready()` first. Do not `import` a Desk file from a boot-time file: it drags that file (and what it imports) back onto the boot path.
The vault popup, provider presets and browser accounts request the Desk when they need those components.

## Content URLs

The server renders a dashboard import map with a content hash for each static asset. A relative import and a script tag that refer to the same file use one URL and share one module instance. Code creating a link or preloading a module uses window.mcStaticUrl(path) to look up the same URL. The Desk entry uses this for its modules and stylesheets.

The server verifies the hash before sending a one-year immutable response. Bare URLs remain available for direct requests and development fixtures. The shell loads fresh on each navigation and /api/version continues to signal when an open dashboard should reload. One file changing leaves the URLs of the other files stable.

## Try again after a failed load

A browser remembers a failed module fetch per URL. The retry imports the entry as `...?v=<token>&try=N`, and the entry (which keeps what already ran in `window.__deskV1Entry`) re-requests only what failed, under `&try=N`.

## Smokes

`tools/smoke/desk-v1-first-open.mjs` (home frame in the same JS turn, fills in, one slow read does not hold the others, error + Try again) and `tools/smoke/desk-v1-lazy-load.mjs` (zero Desk requests through boot and idle, every Desk file requested once with a content URL, warm open, cold open, failed load + Try again, non-Desk caller).
