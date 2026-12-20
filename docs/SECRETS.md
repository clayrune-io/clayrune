# Secrets vault

Encrypted credential storage so a Clayrune agent can perform real authenticated
work — logging into an account, posting to a social platform, calling an
authenticated API — without a password ever entering a transcript, a memory
file, a distilled skill, or the git repo.

- Modules: `mc/secrets_store.py`, `mc/vault_restart_handover.py`
- HTTP surface: `mc/blueprints/secrets_routes.py`
- Agent-facing runner: `tools/with-secret.py`
- Tests: `tests/test_secrets_store.py`, `tests/test_secrets_routes.py`

---

## Direct unlock link

`/#unlock-vault` on the dashboard's current origin opens a shared passphrase + dashboard-passcode popup, including on a fresh load or through a phone/tunnel. Locked-vault messages offer **Unlock vault**, and an agent's full dashboard unlock URL renders as that button in chat. The popup reuses `DeskV1VaultGate` and `VaultUnlock.unlock`; no new unlock endpoint or credential persistence is introduced. It closes with confirmation on success (or when already unlocked). The user retries held work; unlocking never submits a paid action. Details: `docs/desk_v1/VAULT_UNLOCK_LINK.md`.

## Where things are stored

Everything lives under `~/.clayrune/` — **outside the checkout**:

| Path | Contents | Mode |
|---|---|---|
| `~/.clayrune/secrets.json` | ciphertext + metadata | 0600 |
| `~/.clayrune/secrets.key` | master key, plaintext, *only* if no OS keyring backend is usable at all | 0600 |
| `~/.clayrune/secrets.key.dpapi` | master key, DPAPI-sealed self-heal mirror — **Windows only**, written whenever the keyring is healthy | 0600 |
| `~/.clayrune/secrets_audit.jsonl` | append-only access log | 0600 |

This is deliberate and is stronger than gitignoring. Clayrune has already been
bitten once by "gitignored but bundled anyway": `build-macos.spec` packaged
`data/SHARED_RULES.md` *because the file was still on disk* after being
untracked. A file that never exists inside the repo cannot be swept in by a
future `git add -f`, build spec, or installer glob.

`.gitignore` still carries defensive patterns (`secrets.json`, `secrets.key`,
`secrets_audit.jsonl`, `data/secrets*`, `*.secrets.json`) to catch a hand-placed
copy or a debug dump.

Override the root with `CLAYRUNE_HOME` (tests use this).

## Crypto

The master key is 32 random bytes held in the OS keyring — Windows Credential
Manager, macOS Keychain, or SecretService on Linux. If no keyring backend is
usable at all (typically headless Linux) it degrades to a plaintext 0600 key
file, and `GET /api/secrets` returns a `key_at_rest_warning` so the UI can say
so.

### The wipe incident and the self-heal mirror (2026-09-14)

A wiped Windows keystore made `keyring.get_password()` return `None` — the
same shape as "never had a key" — so `load_master_key()` minted a fresh key
over live ciphertext with no log line, orphaning 8 of 10 saved logins (the
dry-run `/api/secrets/check` only confirmed a name existed, never decrypted,
so it kept reporting the orphaned entries as fine). Two fixes, both in
`load_master_key()` (`mc/secrets_store.py`):

1. **Fail closed before minting.** If the store already holds sealed secrets
   and no key is found anywhere (keyring empty, no mirror), `load_master_key`
   raises `SecretsUnavailable` instead of silently minting a replacement.
   Minting stays automatic only for a genuinely empty store, and is now
   always logged. `is_readable(name)` / `list_secrets(check_readable=True)`
   actually attempt a decrypt, so `/api/secrets` can no longer report an
   orphaned entry as fine.
2. **A self-heal mirror, scoped to what the OS can actually protect.** A
   first attempt at this mirrored the master key into a plaintext 0600 file
   on *every* successful keyring read, on every OS — durable, but a silent
   at-rest downgrade: the key would sit in plaintext next to the ciphertext
   it protects, forever, even on a perfectly healthy box. The shipped design
   instead scopes the mirror to what each OS actually offers:
   - **Windows**: sealed with **DPAPI**, user scope (`CryptProtectData` /
     `CryptUnprotectData` via `ctypes.windll.crypt32` — no new dependency,
     `pywin32` is not required). Written to `secrets.key.dpapi` on every
     successful keyring read. A pre-existing plaintext `secrets.key` is
     removed only after the DPAPI mirror is written **and** read back to
     confirm it holds the same key — never before, so a verification failure
     leaves the plaintext copy in place rather than deleting the only
     working mirror on a guess.
   - **macOS/Linux**: there is no OS primitive equivalent to DPAPI here —
     Keychain/SecretService already *are* the keyring backend in use, so
     there is nothing further to seal a local file with. **No mirror is
     written** while the keyring is healthy; a wipe with nothing to self-heal
     from fails closed (case 1 above) instead of degrading at-rest security
     to cover for it. Any plaintext mirror found on such a box (e.g. left
     over from the first, since-revised fix) is removed the next time the
     keyring is confirmed healthy — it has no self-heal benefit left to
     justify the exposure.
   - **No keyring backend at all**: unchanged from before this mirror
     existed — the plaintext 0600 key file is the sole copy, and
     `key_at_rest_warning` fires for exactly this case.

Each value is sealed with **AES-256-GCM**, a fresh 12-byte nonce, and the
secret's own name as additional authenticated data — so a ciphertext cannot be
moved between entries. `tests/test_secrets_store.py::test_ciphertext_is_bound_to_its_name`
pins that.

Set `CLAYRUNE_SECRETS_KEY_BACKEND=file` to force the file backend (useful on
boxes where the keyring prompts interactively, which would hang a headless
server).

## Using a secret from an agent

### Saved entries in Desk Setup (MC-1113)

Shared provider fields accept a typed string or a metadata-only reference
`{"name": "saved-app", "part": "username"}` / `{"name": "saved-app", "part": "value"}`.
The picker uses `GET /api/secrets` metadata, never a dispensing endpoint. Desk-wide
connections have no project identity and offer global sources only. `clean()` and
backup import enforce the same source restrictions: no project-scoped, TOTP,
`oauth.*` or server-internal entries. Server resolution still enforces the actual
consumer's project scope and unattended policy.

`mc/secret_field_refs.py` owns these bindings. A human-passcode-approved provider Save
stores `field_refs` on the existing canonical vault entry, with no ciphertext/value
copy for a referenced slot. A mixed key pair may retain an encrypted typed value or
the ordinary typed username beside its referenced slot. `get_secret_value` and
`get_username` resolve bindings at use time. The source's value policy remains in
force; the username part retains the existing username policy below. Both require
an unlocked vault when used as a referenced Setup field. Creation walks the
existing dependency graph and refuses cycles before any binding is written.

`health()` and readability/status probes use metadata and `_open`-style decrypt
checks, never the dispensing resolver. They do not audit, increment `use_count`,
change `last_used_at`, rewrite the store or call `register_dispensed`. X token
metadata includes `app_id_sha256`, a SHA-256 fingerprint of the bound Client ID,
so status compares app identity without dispensing/parsing the token record.
An older token with no fingerprint and a referenced Client ID asks for sign-in
again to confirm the app. Real token/publish use still resolves live sources and
checks the token's actual bound Client ID. The Client ID itself is not returned.

The same resolver covers start-held, Save, token client authentication, refresh and
engine/MCP consumers. Missing, empty, damaged or out-of-scope sources produce one
plain reconnect sentence and a value-free log. No failure falls back to the former
canonical value. Source changes invalidate a previous key verification. A changed
X Client ID blocks even a fresh access token and asks for sign-in again; a changed
secret is read on the next token call. Authorization for a referenced app opens in
the server's browser pane and returns only its session ID to Setup, keeping the
resolved identifier out of the Setup JSON response and pane session URL metadata
(which retains `about:blank`). Existing human proof, pane
profile ownership and held-authorization claims remain unchanged.

Choosing a different saved entry can rebind existing canonical details only when
the Save's fields carry boolean `confirm_replace: true`. Review explains that
Save replaces the saved key and offers a checkbox. The existing `scope` and
`allow_unattended` remain unchanged, regardless of the new form defaults.
The provider's compensating undo stack restores the earlier record on failed Save;
rollback refuses to overwrite an intervening edit. Source credentials and policies are never changed; real dispensing still updates source usage counters.
Typed-only saves retain their existing behavior. Encrypted backups preserve bindings
as metadata instead of freezing their resolved values into copies. Import checks
the complete resulting source graph before writing, independent of archive order.
An unknown source name is retained as a broken binding (reconnect); it is never
silently redirected. Names still resolve to the same-named entry on the target
machine. Ineligible known sources and cycles are refused.

Reference the credential by **name**; the server resolves it at the moment of
use. Placeholder syntax is `{{secret:name}}`.

The general-purpose path is `tools/with-secret.py`, which injects values into a
child process's environment:

```bash
python tools/with-secret.py \
    --user REDDIT_USER=reddit.password \
    --env  REDDIT_PASS=reddit.password \
    --project mission_control \
    -- python tools/post_reddit.py --subreddit selfhosted
```

### The username lives on the same entry

A login has two halves, so one entry carries both: the encrypted value plus an
optional **username**, referenced as `{{user:name}}`. Keeping them together is
the point — two entries (`site.user` + `site.password`) can drift apart, and
nothing would notice until a login failed.

The username is stored as **metadata, not ciphertext**, and is returned by
`GET /api/secrets` and shown in the list. That is deliberate: it is an
identifier the site itself displays back to you, and it is what tells two
accounts on the same site apart. (Precedent: a TOTP entry's `account` is
already returned in the clear.) Scope is still enforced on `{{user:…}}`;
`allow_unattended` is not, because the password half of the same login carries
that gate — an unattended run that learns the username still cannot log in.

`POST /api/secrets/check` reports `no_username` when text references
`{{user:x}}` on an entry that has none, so a dry run catches it before the
command runs.

### Entry types (Login / API key / API key pair / Token)

The add/edit form opens with a **Type** step and shows only that type's fields.
The choice is stored as `entry_type` on the entry — metadata only, never part of
the ciphertext, returned by `GET /api/secrets` — and is validated server-side
against an allowlist (`mc/secrets_store.py` `ENTRY_TYPES`; anything else is a
400). It is separate from `kind` (`password` / `totp`), which says what the
*value* is to the server; `entry_type` says what the human is storing and changes
no dispensing behaviour. It travels through the same human-only, passcode-gated
`POST` / `PATCH` as every other field — there is no other write path.

| Type | Fields | Username slot |
|---|---|---|
| `login` | Username (optional) + Password; an `otpauth://` link pasted as the value makes it a 2FA seed | the username |
| `api_key` | one field, "API key" | none — a stored username is dropped on save |
| `api_key_pair` | "Key ID" (required) + "Key secret" | **the Key ID** |
| `token` | one field, "Token" | none — a stored username is dropped on save |

Storage stays **one entry**: a key pair's Key ID uses the existing `username`
slot, so `{{user:name}}`, `--user VAR=name` and `secrets_store.get_username`
(which `mc/desk_engines.py` reads for Higgsfield) work unchanged, and the Secret
half is still `{{secret:name}}`.

Entries saved before this have no `entry_type`. They are **read** as `login` when
they carry a username or are a 2FA seed, otherwise `api_key` — reported with
`entry_type_inferred: true`. The server never writes the guess back: a PATCH that
omits the type keeps whatever is stored, including "nothing". The form does send
one: it opens on the inferred type and Save writes the type shown, so the first
edit from the UI freezes the guess into the record (the chip is visible and can
be changed first). A 2FA seed is always `login`,
whatever type a request names.

Desk generation engines lock the type: Higgsfield is an `api_key_pair`, Gemini
and OpenAI are `api_key` (`credential.entry_type` in `GET /api/desk/engines`).
They keep their own wording ("API key ID" / "API key secret") over the type's.

Other injection shapes for tools that don't read env vars:

| Flag | Effect |
|---|---|
| `--user VAR=name` | inject the username stored with a secret |
| `--stdin gh.token` | pipe one secret to the child's stdin (`gh auth login --with-token`) |
| any arg containing `{{secret:x}}` | resolved in place before exec |
| `--unattended` | explicit opt-in to unattended treatment (see below — omitting it no longer implies attended) |
| `--raw` | stream child output unmodified (interactive commands only) |

Child output is scrubbed of any dispensed value before it is echoed, so a
chatty tool that prints its own password cannot leak it into the transcript. If
a secret cannot be resolved the child is **never started** (exit 2) — a missing
credential must not silently become an anonymous login attempt.

## Two-factor codes (TOTP)

Most real logins need a second factor, so the vault generates them —
`mc/totp.py`, tests in `tests/test_totp.py`.

**There is no "sync with Google Authenticator", and none is needed.** Google
Authenticator is not a service; it is a client for an open standard (TOTP,
RFC 6238). It and Clayrune hold the same shared seed and each derive the same
6-digit code from the current 30-second window, independently and offline.
Nothing is fetched from Google. Correctness is pinned against the RFC 6238
reference vectors — agreeing with those is what "agrees with the phone" means.

Three ways to get a seed in, all through the same **Value** field:

| Paste this | Result |
|---|---|
| `otpauth://totp/…` | one code generator (this is what the enrolment QR encodes — use the site's "can't scan it?" link) |
| `otpauth-migration://offline?data=…` | every account at once, from Google Authenticator's *Transfer accounts → Export* QR |
| a bare base32 seed | one code generator (pick "2FA" explicitly) |

Grouped, lowercase, and padded seeds are all accepted — sites print them
inconsistently, and rejecting a correct paste over formatting is a bad trade.

Reference a code with `{{totp:name}}`, or inject one:

```bash
python tools/with-secret.py --env GH_PASS=github.password \
                           --totp GH_OTP=github.totp -- python tools/login.py
```

If the current code has under 5 seconds left, the runner waits for the next
window rather than handing out one that expires mid-form.

`{{totp:name}}` yields a **code**; `{{secret:name}}` on the same entry yields the
**seed** (for re-enrolling elsewhere). They are separate keywords on purpose —
substituting a seed into a login form would fail confusingly, and generating a
code where a seed was wanted would too.

`POST /api/secrets/totp/<name>` checks a code you read off your phone and
returns only whether it matched. It never returns our own code: a route that
minted live second factors would be exactly the plaintext hole the rest of this
design refuses.

### The tradeoff, stated plainly

Storing the TOTP seed beside the password **collapses two factors into one** —
anything that can read the vault can now produce both. That is inherent to
unattended 2FA automation, not a flaw in this implementation; every CI system
holding an OTP seed makes the same trade.

It is made visible rather than hidden: TOTP entries are a distinct `kind`, the
UI badges them, and `allow_unattended` can be turned off per secret. For a
high-value account — a bank, a domain registrar, the Apple developer account —
the right answer is usually to leave 2FA un-automated and let the agent ask.

HOTP (counter-based) is deliberately unsupported: handing out codes without
tracking the counter would desynchronise the account.

## Policy controls

Per secret:

- **`scope`** — `global`, or a single `project_id`. A project-scoped secret is
  invisible to, and unreadable by, every other project.
- **`allow_unattended`** — when false, steward and scheduled cycles are refused;
  only an attended session may use it.

Per Ron's 2026-08-01 decision, agents may use secrets unattended by default.
The per-task gate lives in the agent rules; these flags are the backstop for
credentials that should never be touched by an autonomous cycle.

**`allow_unattended=False` is enforced against what the server knows about the
caller, not against anything the caller sends (MC-923, rebuilt by MC-1179 P10,
2026-11-17).** The first fix (MC-923) looked up the `trigger_type` of a session
id the caller supplied: `CLAUDE_CODE_SESSION_ID`, or the `claude_session_id`
field of the exec routes' body. Both are caller-controlled (a command-line
prefix sets the variable), so an unattended cycle that named a manual chat's id
was classed attended and was handed the secret. The server now attributes the
calling process itself, with the same OS-caller attribution `/agent/dispatch`
and `/agent/send` use (`mc/caller_attribution.py`: loopback peer port, owning
PID, parent chain, the process Clayrune spawned for a managed session), and
reads the `trigger_type` it recorded on that session's own record
(`mc/secrets_caller_attended.py`). Only `manual` is attended. A caller it
cannot attribute to a managed session (a person's own terminal, a process the
agent detached from its session, no `psutil`, a session the server no longer
holds) is **unattended** for such a secret: an inability to prove "attended" is
"unattended". The `claude_session_id` body field and `CLAUDE_CODE_SESSION_ID`
are no longer read for this.

`POST /api/secrets/exec` and `POST /api/secrets/exec-stream` decide this
themselves from the request's connection. `tools/with-secret.py`, which reads
an unlocked vault in its own process, asks `GET /api/secrets/caller-unattended`
(loopback only, never through the tunnel) over its own connection; the answer
is about that connection's process and says nothing about any other session.
An unreachable server is unattended. `--unattended` remains a valid explicit
opt-in, can only add strictness, and cannot be defeated by omission.

**Allowing a secret to run unattended is one deliberate act, never a prompt per
use.** A person flips `allow_unattended` on the secret once in the vault UI
(that change is the only moment a passcode is asked: `PATCH /api/secrets/<name>`).
After that an unattended run, a scheduled cycle or a steward uses the secret
with no passcode and no per-use step. Using a secret never asks for one, so an
attended chat and an unattended run on a secret that allows it keep working
exactly as before.

Detection is NOT wired into `get_secret_value()` itself, deliberately: the
human-facing Vault panel (`PATCH /api/secrets/<name>`, the TOTP-verify probe)
calls it directly from inside the Flask server process, where there is no
calling CLI to attribute. Any *other* future CLI-spawned consumer should call
`detect_effective_unattended()` itself, the same way `with-secret.py` does.

**Residual, stated plainly.** Attribution cannot see through a process the agent
launches fully detached (its parent chain broken before it reaches the session
process): that caller is unattended, which fails safe. Code that imports
`mc.secrets_store` in its own process and passes `unattended=False` is outside
this check; the key file is readable by every process of the user, so no check
on this surface stops it. A passphrase-locked vault closes that, since every
agent read then goes through the server.

## What this does and does not protect against

**Does:** keeps credentials out of the durable, exfiltrating surfaces —
transcripts, `MEMORY.md`, distilled artifacts, logs, the repo — and makes every
access auditable.

**Does not:** sandbox the agent. An agent with a shell can read anything this
process can read. That is a property of giving an agent a shell, not a flaw in
the vault. The real gate is the per-task agent rules plus the two policy flags
above.

An agent may *use* a credential; **only a human may create one.** There is no
agent-facing write path. This mirrors the learning-system authority guard
(CLAUDE.md): machinery must never be able to expand the agent's own capability
set.

## Passphrase lock (MC backlog 503edfe4)

Agents run as the same OS user as the server, so a master key the server can
read unattended, an agent can read too — the keyring/DPAPI/file backends
above all share that property. The passphrase lock closes it: the key is
never written to disk unwrapped. It exists in plaintext only in a
process-memory variable (`mc.secrets_store._unlocked_key`), set by a
**human-only** unlock call or verified restart handover, and can leave memory before "the life of
the process": an idle auto-lock and a manual "Lock now" control (MC-949
follow-up, both below) can relock it before a restart ever happens. The
server starts **locked** on a cold start until a human unlocks it from
the dashboard (Settings → Vault). **Exception, approved 2026-10-16:** an
already-unlocked server can pass its key directly to its own replacement on
Restart or Update, as described below. A cold start or reboot stays locked.

This is opt-in and additive — a box that has never called `set_passphrase()`
behaves exactly as every section above describes, unchanged. Setting a
passphrase for the first time reuses the existing keyring/file-backend lookup
in `load_master_key()` to find whatever key already protects the store and
wraps it — the legacy key material is never deleted, only joined by the new
wrapped copy at `~/.clayrune/secrets.key.wrapped`.

That file holds the master key twice: once wrapped by a KEK derived
(`scrypt`) from the human's passphrase, once wrapped by a KEK derived from a
160-bit recovery key shown exactly once, at setup time. Either unwrap is
checked against an HMAC fingerprint of the key before being trusted — a wrong
passphrase or recovery key is **detected and refused**, never silently
accepted as a fresh key (the failure mode that produced the 2026-09-14
silent-remint incident this fingerprint scheme was built to catch — see
`docs/_journal/vault-keyring-remint-2026-09-15.md`).

Every read path funnels through `load_master_key()`, so a locked vault fails
closed everywhere at once: `get_secret_value`, TOTP code generation,
`list_secrets(check_readable=True)` (each entry reports `readable: false`
without raising), `GET /api/secrets` (reports `locked: true` and metadata
only). A locked vault fires **one** push notification per lock period
(`_lock_notified`), not one per job that hits it.

The unlock, set-passphrase, change-passphrase, and lock-now routes all refuse
an unattended caller the same way every other vault write route does (see
"Policy controls" above) — an agent that could unlock the vault would defeat
the whole point of a lock it can't read past on its own, and an agent that
could lock it on demand could just as easily unlock it, since both depend on
the same passcode gate to prove a human is asking. The status route
(`GET /api/secrets/vault-lock`) is the one exception: it reveals only
`unconfigured` / `locked` / `unlocked`, never a key or a value, so a job that
hits `VaultLocked` downstream can at least report *why* to a human.

### Keep unlocked across a server restart (2026-10-16)

`vault_keep_unlocked_on_restart` (default `true`, Settings → System → Security,
next to Vault idle auto-lock) retains an existing unlock on a server-initiated
Restart or Update. Turning it off restores the previous restart-lock behavior.
It does not unlock a locked parent or change `vault_idle_lock_minutes`.

`mc.vault_restart_handover.spawn_replacement()` writes exactly 32 bytes into
an anonymous OS pipe before spawning, then closes the writer. The child gets
only the read descriptor via POSIX `pass_fds`, or its Windows handle via
`STARTUPINFO.lpAttributeList.handle_list` with `close_fds=True`. The master key
is never put in a file, environment variable, process argument or log. The
environment carries only `MC_VAULT_RESTART_PIPE`, a descriptor/handle number;
the entry points pop it and mark the handle non-inheritable before startup
subsystems or CLI checks can spawn children.

The shared `server.boot()` consumes the pipe before background jobs start.
Reads are bounded to 10 seconds. The key must be exactly 32 bytes and match
the HMAC fingerprint already stored in `secrets.key.wrapped`, using a constant
time comparison. Only then does the vault reset its idle clock and lock
notification state and append `vault_unlocked` with `method: pipe` and
`reason: restart_handover` to the audit log. Missing pipes, a locked/idle-expired
parent, a disabled flag, setup/read errors, EOF, timeout, malformed frames,
missing/corrupt wrapped files or a wrong fingerprint leave it locked with a
diagnostic that contains neither the key nor arbitrary pipe input.
Receiving a handover also pins passphrase mode for that process, so a wrapped
file that disappeared cannot send later reads into legacy keyring/file lookup
or mint a replacement key. Restore the wrapped file before attempting unlock.

Replacement-path audit:

| Path | Handover |
|---|---|
| `/api/system/restart` on Windows/macOS/Linux | Shared `_perform_server_restart_async` → `spawn_replacement` |
| Git `/api/system/update` | Pull only; the UI's subsequent confirmed `/api/system/restart` uses the same helper |
| Frozen macOS `/api/system/update` | `_spawn_swap` passes the pipe to the bounded swap helper; its first launch runs the verified bundle executable directly, because LaunchServices `open` drops inherited descriptors |
| Swap rollback after the new app was launched | Cold reopen, locked; pipe metadata is one-use |
| `app.py` desktop/frozen and `server.py` | Both capture early and consume through shared boot |
| Autostart, installer, terminal launch | Cold start, no server-created pipe, locked |

No Tauri server launcher remains in the current tracked tree; historical Tauri
notes describe an older launcher. No external launcher, scheduled task, crash
recovery path or credential-management endpoint is given a handover facility.
The first start of a release containing this feature still needs a human unlock
if the outgoing server predates the handover code.

Validation: `tests/test_vault_restart_handover.py` exercises real Windows/POSIX
children, rejection/timeout/cleanup and absence of key material in child
environment/arguments/logs; existing restart/update suites cover their route
gates. `tools/smoke/vault-restart-setting.mjs` covers default, save/reopen and
unchanged idle minutes at desktop/mobile widths. A native packaged macOS
update still needs release-platform verification.

### Idle auto-lock and manual "Lock now" (MC-949 follow-up)

Two ways the key now leaves memory before a restart:

- **Idle auto-lock.** `vault_idle_lock_minutes` (Settings → System → Security,
  `config.json`, default 120) — minutes of no credential use before the
  vault relocks itself. Idle is measured from the last successful
  `load_master_key()` read (or the unlock itself), tracked as a monotonic
  timestamp under the module's existing lock. `0` disables auto-lock
  entirely, same convention as every other 0-disables minutes knob in this
  codebase. Enforced in two places so the key can't outlive the window by
  accident: lazily, the next time anything calls `load_master_key()` after
  the window has elapsed (checked and cleared *before* deciding whether to
  hand back the key); and by a background sweeper
  (`mc.secrets_store.start_idle_lock_sweeper()`, started once from
  `server.py`'s `boot()`, server-process only) that ticks every 60s so the
  key is cleared even if nothing reads it in the meantime.
- **Manual lock.** `POST /api/secrets/vault-lock/lock` clears the key right
  now — the "Lock now" button next to the lock state in the Vault window,
  shown only while unlocked. Human-only, same passcode gate as
  unlock/set/change. A no-op (still `200`) if the vault is already locked or
  was never configured.

Either path resets `_lock_notified`, so the next job that hits the newly
relocked vault fires exactly one push alert for the new lock period — the
same once-per-period throttle the restart-triggered lock already relies on.
Both are logged and audited with a `reason` of `idle` or `manual` so a relock
is traceable to which path caused it.

### Residual risk — stated plainly

The passphrase lock raises the bar; it does not remove the "same OS user"
property this document opens with. These things stay true even with the lock
in place:

- **A same-user agent with a raw shell can still rewrite the files the fence
  doesn't see.** `steward/fence.py` only gates tool calls made through *this*
  process's own tool-use path (Claude Code sessions running here). It has no
  authority over a different CLI (Codex, another agent runtime, a plain
  script) invoked with the same OS-user privileges — that process can open
  and overwrite `secrets.key.wrapped`, `local_auth.json`, or the audit log
  directly, with no fence in front of it at all. The vault's guarantee is
  against *this* codebase's own tooled agents, not against every process
  that could ever run as this user.
- **The passphrase itself is the real secret now.** Once set, unwrapping the
  master key is reduced to "does the caller know the passphrase" — nothing
  else, no state on disk, no file to steal, stands between a shell and the
  vault. Guard it accordingly: it is not a password to reuse, share, or store
  in another tool's config.
- **Restart retention extends the unlocked memory window.** A restart no
  longer clears an existing unlock by default. Anonymous pipe buffers and the
  replacement's memory briefly hold the key; the macOS swap helper and its
  trusted utility descendants can inherit the read descriptor until the helper
  exits (bounded by its existing exit/health waits). After its first launch the
  helper removes the descriptor metadata, and rollback reopens locked. A
  same-user debugger, process injection, handle duplication or memory dump can
  still recover a live key; this is not isolation from a hostile OS user.
  Windows also requires a short inheritable-handle window around CreateProcess;
  unrelated legacy spawns that inherit all handles must avoid that window.
  Python byte copies also cannot promise reliable memory erasure. Manual lock,
  idle auto-lock and disabling restart retention remain available. Application
  files still contain only the wrapped key; OS swap, hibernation and crash dumps
  can preserve live-memory bytes and need OS-level protection. A cold reboot
  has no inherited pipe.

One window is structural rather than architectural: **the first-time
`vault-lock/set` call has no prior passphrase to check against** (there is
nothing to check yet), so whoever calls it first *becomes* the passphrase
holder. That window is open from server start until Ron sets the passphrase,
and it closes the moment he does — running `vault-lock/set` immediately after
deploy, before anything else touches the box, is what closes it. The
tamper-evidence notification above exists specifically so a hijack of that
window is visible to him even if he didn't do the setting himself.

## Using a secret when the vault is locked in the caller (MC-979, MC-1047)

After a human unlocks the passphrase-locked vault from the dashboard, the unwrapped key
lives only in the **server's** memory. A `tools/with-secret.py` process an agent starts
cannot read it, so on `VaultLocked` the CLI asks the server to run the child instead,
over loopback with the per-boot token in `~/.clayrune/` (the `X-Clayrune-Exec-Token`
header). The server resolves the secrets and puts them in the child's environment; the
value never comes back over HTTP, only the child's own output, scrubbed of every value the
vault has dispensed.

| with-secret flags | route the CLI uses on a locked vault |
|---|---|
| none of the below | `POST /api/secrets/exec`: one shot, buffered, 600 s default timeout |
| `--raw` and/or `--unset VAR` | `POST /api/secrets/exec-stream` (MC-1047): the server parents the child and relays its stdin/stdout/stderr, for children that need live pipes (an MCP stdio server above all) |

Both routes pass the same gates, in this order: loopback only, no `Cf-*` header (tunnel
traffic also looks like loopback), the per-boot token. The vault's own policy then applies
exactly as it does in-process: the vault must be human-unlocked, per-secret `scope` and
`allow_unattended` are enforced (unattended detection fails closed when the caller sends no
session id). Every read is audited as before, under the consumer `server-exec` or
`server-exec-stream`.

How the streaming route behaves (`mc/secrets_exec_stream.py`; the frames are in
`mc/secrets_exec_stream_wire.py`, the CLI half in `mc/secrets_exec_stream_client.py`):

- **Output** comes back on one long response as `channel, length, payload` frames; stdin goes
  the other way as `POST /api/secrets/exec-stream/<session>/stdin` (`?eof=1` closes it) so
  neither direction waits on the other. The session id is a random capability that exists for
  one child; it sits behind the same three gates.
- **Redaction is stream-aware.** A dispensed value split across two reads is still replaced
  with `[redacted:<name>]`; a chunk that ends in something that could begin a value is held
  back until the next read or the end of the stream. This is an accident guard, not a
  sandbox: base64, hex, percent-encoding and JSON escaping are caught (see the limits
  below), but a child that deliberately transforms a value another way (UTF-16, base32,
  reversing it, a split with a pause) is not, here or on the one-shot route. `--raw` in-process does not redact;
  through the server it does, so a locked vault never gets a weaker scrub than an unlocked one.
- **The child lives and dies with its relay.** If the CLI exits or is killed, the connection
  drops and the server kills the child's whole tree: an idle stream sends a heartbeat frame
  every 5 s so a dead client is noticed without the child speaking, and a session nobody
  attaches to within 20 s is killed too. If the CLI is stopped (Ctrl-C, SIGTERM) it ends the
  session first. When the CLI's own stdin reaches EOF the child's stdin is closed, which is
  how an MCP client says "shut down".
- **Registered with the Process Manager** (`tracked_processes` + the PID ledger) as
  "with-secret child (server-parented)": visible, killable, and reaped by the next boot if the
  server died. On Windows the child also joins a job object whose handle is the server's, so
  closing it, however the server exits, kills the tree. The command shown is what the caller
  typed, with `{{secret:...}}` placeholders unresolved.
- **At most 16 children** at once (HTTP 429 beyond that).
- **The child's environment is the caller's.** The CLI sends its own `os.environ` with the
  request and that is the child's base; then `--unset` names are dropped; then the injected
  secrets are added (so a secret under an unset name still arrives). The server's own
  environment, which carries every provider key it has hydrated, never reaches a child, and a
  request with no `environ` is a 400 rather than a fall-back to the server's. (The one-shot
  `/api/secrets/exec` route still inherits the server's environment.) The environment is
  caller-supplied, so it is as trusted as the caller, which already holds the per-boot token.
- **A locked vault is refused outright**, even when the command references no secret: the
  route runs an arbitrary command, which a human-held lock should gate.
- **A session has a bounded life.** It is ended after `exec_stream_max_age_hours` (a
  `config.json` key read when the session starts, default 24, `0` = no cap; a junk value falls back to 24), with
  an error frame explaining why. It is also ended if the attached reader stops taking output
  for 60 s while a frame is waiting (werkzeug has no send timeout, and a reader that never
  reads would otherwise pin one of the 16 slots forever); that teardown also shuts the
  response socket so the blocked server thread is released. The max age is the backstop for
  a live-but-idle child whose wrapper is still attached.
- **Teardown kills the child first.** Closing the child's stdin waits on the lock a blocked
  stdin write holds, so the kill comes before it and the close is bounded (2 s), never
  required. A stalled stdin write cannot keep a child alive or hang the server's shutdown.
  The write of a `--stdin-secret` value is started last, with the attach deadline already
  running, for the same reason.
- **The server's own log and the audit file never carry a value, and never the resolved
  command line.** Start and end are audited with the pid, the program name AS TYPED
  (placeholders unresolved, so `{{secret:x}}` as argv[0] logs as that, not its value) and the
  exit reason. A failure to start reports the typed program and the OS reason, never the
  resolved path the OS echoes.
- **Redaction limits, stated precisely.** Matches the raw UTF-8 bytes of every value the
  server has dispensed since boot (not only this child's: the table is process-wide) and the
  value as it would appear inside a JSON string (escaped quotes, backslashes, control
  characters, `\uXXXX`, with or without `\/`), which is how an MCP reply carries a token
  containing one. Also matched, the same list `vault.redact` uses (`redaction_forms`):
  percent-encoding (`quote` with and without `/` safe, `encodeURIComponent`'s safe set,
  `quote_plus`, upper- or lower-case hex digits), hex of the UTF-8 bytes (either case), and
  base64 or base64url, padded or not, standalone or embedded at any byte offset inside a
  longer encoded string such as a Basic auth header (for an embedded value the 1-2
  characters at each edge that mix in a neighbour's bits stay; they cannot decode the value).
  Not recognised: UTF-16, base32, MIME-wrapped base64 (line breaks every 76 characters),
  double encoding, or a child that splits or transforms the value on purpose.
  The caller chooses argv, so it can always read its own secret through the child: this is
  an accident guard, not a barrier. Values under 6 characters are not tracked at all.
  The replacement `[redacted:<name>]` is a bare token, so a purely numeric secret that
  also appears as a JSON number (`"id":123456`) would corrupt that message; vanishingly
  rare, noted rather than handled. A partial line that ends in a value's first byte waits
  for the next write or the exit (latency only).
- **Stdin POST body cap (1 MiB)** is enforced on what is read, not on `Content-Length`: a
  chunked body has no length header and used to fall through to Flask's 50 MB limit and be
  buffered whole.
- **On POSIX, a daemonised grandchild that closed its pipes outlives a normal exit** (there is
  no job object off Windows); a stalled-reader or max-age teardown kills the tree, a normal
  exit does not. Same as the one-shot route.
- **The "Vault locked" push** (`/api/secrets/notify-vault-locked`, called by a CLI whose own
  vault is locked) fires only while the SERVER's vault is locked, and once per lock period
  (shared with the in-process notice; an unlock or relock resets it). Without that, every
  credentialed MCP start on an unlocked server would push a false "Vault locked", since the
  CLI always tries its own vault first and relays before falling back to the stream.

### What an MCP server on a passphrase vault needs

The Desk's curated MCP packages (Notion) register `with-secret.py --raw --env VAR=<name> --`.
On a passphrase-backed vault that launch works through this route, so it needs Clayrune
running and the vault unlocked when the agent session starts the server; after a restart,
the server is refused ("Vault locked", with a push) until a human unlocks it.

## HTTP surface

| Verb | Path | Purpose |
|---|---|---|
| GET | `/api/secrets` | metadata + key backend (never values) |
| POST | `/api/secrets` | create or rotate |
| PATCH | `/api/secrets/<name>` | edit metadata / policy |
| DELETE | `/api/secrets/<name>` | delete |
| GET | `/api/secrets/audit` | recent access records |
| POST | `/api/secrets/check` | dry-run a template: which secrets does it use, and would each resolve? |
| GET | `/api/secrets/vault-lock` | lock state (`unconfigured`/`locked`/`unlocked`) — any caller |
| POST | `/api/secrets/vault-lock/set` | first-time passphrase setup — human-only |
| POST | `/api/secrets/vault-lock/change` | rotate the passphrase — human-only |
| POST | `/api/secrets/vault-lock/unlock` | unlock with passphrase or recovery key — human-only |
| POST | `/api/secrets/vault-lock/lock` | lock now, immediately (idle auto-lock also does this in the background) — human-only |
| POST | `/api/secrets/exec` | run a command with secrets injected, server-side, buffered — loopback + per-boot token only |
| POST | `/api/secrets/exec-stream` | the same, streamed: `--raw` / `--unset` on a locked vault (MC-1047) — loopback + per-boot token only |
| POST | `/api/secrets/exec-stream/<session>/stdin`, `/end` | feed or end one streaming child — same gates |

**There is deliberately no route that returns a plaintext value.** (`exec` and `exec-stream`
return a child's own scrubbed output, never a secret.) A value only
ever leaves the process into a child process's environment or a resolved
command — never back over HTTP into a browser tab. That removes the whole class
of "the vault page was left open / screenshotted / proxied" exposure, and it is
pinned by `test_no_route_returns_the_plaintext`.

## Audit log

Every read, write, delete, and denial appends one JSONL record with the
timestamp, secret name, consumer label, project, attendedness, and outcome.
Values never appear — `test_audit_log_holds_no_plaintext` pins that.

```json
{"ts": "...", "event": "read", "name": "reddit.password",
 "consumer": "with-secret", "project": "mission_control", "unattended": false}
{"ts": "...", "event": "denied", "name": "bank.password",
 "consumer": "steward", "unattended": true, "reason": "unattended_blocked"}
```

## Migrating existing plaintext credentials

Two known plaintext stores predate the vault and should move into it:

- `~/.clayrune/night-mail.json` — the Gmail app password used by
  `tools/night-review/send_mail.py` and `tools/mail-mcp/server.py`
- `data/provider_env.json` — per-provider API keys

Both are already gitignored and outside the commit path, so this is a hardening
follow-up rather than an exposure. Not done in the initial build.
