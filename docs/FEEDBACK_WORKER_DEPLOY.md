# Deploy the feedback Worker

The dashboard defaults to `https://feedback.clayrune.io/v1/feedback`. The Worker
accepts JSON POSTs from any origin without credentials. It caps the message at
8 KiB of UTF-8 and the entire JSON request at 64 KiB. A filled `website` field
returns success without sending. Cloudflare's Rate Limiting binding allows
approximately five valid submissions per client IP per minute at each Cloudflare
location. Cloudflare supplies the IP in `CF-Connecting-IP`. The Worker only
sends plain text to `hello@clayrune.io` and does not log feedback text or email
addresses. [Cloudflare Rate Limiting](https://developers.cloudflare.com/workers/runtime-apis/bindings/rate-limit/)

## Prepare the Cloudflare account

1. In the account for `clayrune.io`, open **Compute → Email Service → Email
   Routing**. Confirm that the inbound rule for `hello@clayrune.io` is active and
   reaches the feedback inbox. Under **Destination Addresses**, confirm that
   `hello@clayrune.io` itself is listed as **Verified**. If absent, add that
   exact address, open its verification email in the feedback inbox, and
   confirm the address. An active inbound routing rule alone does not verify
   the address for the Worker. If verification cannot be completed, keep the
   app on its email fallback and stop before deploying.
   [Cloudflare destination address setup](https://developers.cloudflare.com/email-service/configuration/destination-addresses/)
2. Confirm that `clayrune.io` is onboarded for email use and that it can send
   from `feedback@clayrune.io`. The binding restricts the recipient and sender
   to the two addresses above. Check that rate limit namespace `99901` is free
   in the account. Set `namespace_id` in the local Wrangler config to an unused
   integer if necessary. [Cloudflare send bindings](https://developers.cloudflare.com/email-service/configuration/send-bindings/)
3. Confirm `feedback.clayrune.io` is available in the zone. The `[[routes]]`
   entry asks Wrangler to attach that custom domain and provision its DNS and
   TLS certificate. Keep `workers_dev` and preview URLs disabled.
   [Cloudflare custom domains](https://developers.cloudflare.com/workers/configuration/routing/custom-domains/)

## Deploy and send one test

From the repo root in PowerShell, run the unit tests. Copy the template for the
first deployment. If you already have a local `wrangler.toml`, review it against
the template and preserve your account-specific settings.

```powershell
node --test workers/feedback/test/worker.test.mjs
Copy-Item workers/feedback/wrangler.toml.example workers/feedback/wrangler.toml
npx wrangler@4 login
npx wrangler@4 whoami
npx wrangler@4 deploy --dry-run --config workers/feedback/wrangler.toml --outdir (Join-Path (Get-Location).Path '_scratch/mc999-worker-dry-run')
npx wrangler@4 deploy --config workers/feedback/wrangler.toml
```

Use Wrangler 4.36.0 or later. Verify that `whoami` shows the account for
`clayrune.io` before deploying. In **Workers & Pages → clayrune-feedback →
Settings → Domains & Routes**, confirm that `feedback.clayrune.io` is active.
Keep Cloudflare Access off this public feedback endpoint so localhost and tunnel
installs can reach it without credentials.

On a dashboard running MC-999, open **Send feedback**. Replace the prefill with
`MC-999 deployment check` and enter an email address you control in the optional
field. Click **Send** once. Verify that the modal says **Feedback sent.** and the
feedback inbox receives one email addressed to `hello@clayrune.io` with the exact
test body and the entered Reply-To. The modal confirms acceptance by the Worker.
Inbox receipt verifies delivery through Cloudflare Email Routing.

## Override or roll back

An install can set `feedback_worker_url` in its Clayrune `config.json` to an
alternate HTTPS endpoint. Set it to `""` and relaunch Clayrune to use the mail
app directly on that install. Remove the override to restore the default.

To roll back an update, select a known-good version under **Workers & Pages →
clayrune-feedback → Deployments** and roll back to it. To withdraw direct send
from all installs, remove the `feedback.clayrune.io` custom domain from the
Worker's **Domains & Routes**. Clayrune will fall back to the mail app. Remove
the route from your local Wrangler config before another deploy so Wrangler does
not reattach it. Keep the existing inbound `hello@clayrune.io` routing rule in
place for email drafts and mail sent directly to that address.
