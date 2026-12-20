#!/usr/bin/env python3
"""Operator mailer — send plain text plus styled Markdown HTML via Gmail SMTP.

Used by the Clayrune night-shift maintenance schedule to email the reviewer a
summary of each run. Stdlib only; no third-party deps.
Use --plain-only to omit HTML. Rendering failures log and fall back to text.

Credentials (never committed) are read from, in order of precedence:
  1. Environment: NIGHT_MAIL_USER, NIGHT_MAIL_APP_PASSWORD, NIGHT_MAIL_TO,
     NIGHT_MAIL_HOST, NIGHT_MAIL_PORT
  2. JSON config at ~/.clayrune/night-mail.json:
       {
         "user": "you@gmail.com",
         "app_password": "abcd efgh ijkl mnop",   # Gmail App Password (2FA req'd)
         "to": "you@example.com",
         "host": "smtp.gmail.com",   # optional, defaults to smtp.gmail.com
         "port": 587                  # optional, defaults to 587
       }

Gmail requires an App Password (https://myaccount.google.com/apppasswords),
NOT your normal account password. See tools/night-review/README.md.

Agent sessions try agent-mail first (tools/night-review/agent_mail_route.py) and fall
back to the SMTP path below on any failure; --smtp-only skips it.

Exit codes: 0 = sent, 2 = credentials missing / invalid args, 1 = send failed,
            3 = accepted by SMTP but --verify could not find it in the mailbox,
            4 = refused, the ~/.clayrune/mail_paused kill switch exists,
            5 = refused, running under pytest without MC_LIVE_MAIL_TESTS.
"""
from __future__ import annotations

import argparse
import json
import os
import smtplib
import socket
import ssl
import sys
import time
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

# Support both direct script execution and file-based imports by callers/tests.
sys.path.insert(0, str(Path(__file__).resolve().parent))

CONFIG_PATH = Path.home() / ".clayrune" / "night-mail.json"
# No default recipient: the address is this operator's, not the project's.
# Set "to" in ~/.clayrune/night-mail.json (or NIGHT_MAIL_TO), else we fall back
# to "user" (mail yourself), else --to is required.
DEFAULT_TO = ""
DEFAULT_HOST = "smtp.gmail.com"
DEFAULT_PORT = 587


# Waits between attempts when the host name will not resolve. 2026-09-22 the
# nightly competitor pass lost its email to "[Errno 11002] getaddrinfo failed"
# (WSATRY_AGAIN: the resolver got no usable answer) twice, two seconds apart,
# while nslookup and a later Python run both resolved smtp.gmail.com fine.
# nslookup asks the DNS server directly; getaddrinfo goes through the Windows
# DNS Client cache, which briefly remembers a failed lookup, so an immediate
# retry repeats the failure. Spacing retries out rides past a transient blip.
# Only gaierror is retried: it fires before any connection exists, so no
# message can have reached Gmail and a retry cannot send a duplicate.
_RESOLVE_RETRY_WAITS = (10, 30, 90)


def _smtp_connect(host: str, port: int, *, waits=_RESOLVE_RETRY_WAITS,
                  sleep=time.sleep) -> smtplib.SMTP:
    for wait in (*waits, None):
        try:
            return smtplib.SMTP(host, port, timeout=30)
        except socket.gaierror as e:
            if wait is None:
                raise
            print(f"[send_mail] cannot resolve {host} ({e}); retrying in {wait}s",
                  file=sys.stderr, flush=True)
            sleep(wait)
    raise AssertionError("unreachable")


def _load_config() -> dict:
    """Read the JSON config, then overlay any env vars (env wins)."""
    cfg: dict = {}
    try:
        if CONFIG_PATH.exists():
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    except Exception as e:
        print(f"[send_mail] warning: could not read {CONFIG_PATH}: {e}",
              file=sys.stderr)
    for key, env in (
        ("user", "NIGHT_MAIL_USER"),
        ("app_password", "NIGHT_MAIL_APP_PASSWORD"),
        ("to", "NIGHT_MAIL_TO"),
        ("host", "NIGHT_MAIL_HOST"),
        ("port", "NIGHT_MAIL_PORT"),
    ):
        val = os.environ.get(env)
        if val:
            cfg[key] = val
    return cfg


def _verify_delivered(user: str, app_password: str, message_id: str,
                      tries: int = 5, gap: int = 20) -> bool:
    """Read the mailbox back and confirm `subject` is really there.

    WHY: smtp.send_message() only proves Gmail ACCEPTED the message. On
    2026-08-28 an escalation printed "sent", exited 0, and never appeared in
    INBOX, All Mail, Sent or any spam folder. An unattended agent had no way
    to know its only channel to a human had silently dropped the message.
    Acceptance is not delivery, so when it matters, check.

    Only meaningful when sending to yourself, which is the night-review and
    steward pattern. Returns True as soon as the message is found.

    MATCHES ON Message-ID, NOT SUBJECT. The first version searched
    `HEADER SUBJECT <the whole subject>` and produced a FALSE NEGATIVE on
    2026-09-01: a message that was sitting in INBOX reported NOT DELIVERED
    because its subject contained an apostrophe. Measured at the time, same
    message, same mailbox:

        "[Clayrune Posy] Jesse's reply: here is the wording..."  -> 0 hits
        "reply: here is the wording"                             -> 1 hit
        "here is the wording, ready to paste"                    -> 1 hit

    Any needle spanning the apostrophe missed; anything after it matched. A
    verifier that cries wolf is worse than none, because the caller re-sends
    duplicates or escalates a delivery failure that did not happen - the exact
    mirror of the silent drop this function exists to catch. Message-ID is
    generated by us, is unique, and is not subject to header encoding or to
    Gmail's tokenisation of punctuation.
    """
    import imaplib
    import time
    needle = (message_id or "").strip()
    if not needle:
        print("[send_mail] verify: no Message-ID to check", file=sys.stderr)
        return False
    for attempt in range(tries):
        try:
            M = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
            try:
                M.login(user, app_password)
                for box in ('"INBOX"', '"[Gmail]/All Mail"'):
                    try:
                        M.select(box, readonly=True)
                        typ, data = M.uid(
                            "search", None,
                            '(HEADER Message-ID "%s")' % needle)
                        if typ == "OK" and data and data[0].split():
                            return True
                    except Exception:
                        continue
            finally:
                try:
                    M.logout()
                except Exception:
                    pass
        except Exception as e:
            print("[send_mail] verify: IMAP check failed: %s" % e,
                  file=sys.stderr)
        if attempt < tries - 1:
            time.sleep(gap)
    return False


def can_verify(host: str, user: str, to_addr: str) -> bool:
    """--verify reads the mailbox back over Gmail IMAP, logged in as the sender.

    That only proves anything when the SMTP host is Gmail and the message went
    to the sender's own mailbox. Anywhere else the message is delivered and the
    check waits out its retries, then calls a good send NOT DELIVERED."""
    return ((host or "").strip().lower() in ("smtp.gmail.com", "smtp.googlemail.com")
            and (to_addr or "").strip().lower() == (user or "").strip().lower())


def build_message(subject: str, body: str, user: str, to_addr: str, *,
                  message_id: str | None = None, plain_only: bool = False) -> EmailMessage:
    """Build MIME parts without credentials, file writes or network access."""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    # Keep the exact needle used by delivery verification and reply matching.
    if message_id:
        mid = message_id.strip()
        msg["Message-ID"] = mid if mid.startswith("<") else f"<{mid}>"
    else:
        msg["Message-ID"] = make_msgid(domain="clayrune.local")
    msg.set_content(body)
    if not plain_only:
        try:
            import md_html

            msg.add_alternative(md_html.render(body), subtype="html")
        except Exception as e:
            print(f"[send_mail] HTML rendering failed; sending plain text only: {e}",
                  file=sys.stderr, flush=True)
    return msg


def _clayrune_home() -> Path:
    """Operator-state dir for the sender ledger.

    Same rule as ``mc.secrets_store.clayrune_home()`` (the source of truth):
    ``CLAYRUNE_HOME`` if set and non-empty, else ``~/.clayrune``. Replicated
    rather than imported because this is a standalone script run with
    ``tools/night-review`` (not the repo root) on ``sys.path``. tests/conftest.py
    (MC-965) sets CLAYRUNE_HOME for the whole suite; before this the ledger
    ignored it and every pytest run appended ``refused`` rows to the
    operator's real ``~/.clayrune/sent_mail.log``.
    """
    override = os.environ.get("CLAYRUNE_HOME")
    if override:
        return Path(override)
    home = (os.environ.get("USERPROFILE")
            or os.environ.get("HOME")
            or str(Path.home()))
    return Path(home) / ".clayrune"


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Send plain text plus styled Markdown HTML via Gmail SMTP.")
    ap.add_argument("--subject", required=True)
    ap.add_argument("--body", help="Inline body text.")
    ap.add_argument("--body-file",
                    help="Path to a file whose contents become the body.")
    ap.add_argument("--to", help="Override recipient (default from config/env).")
    ap.add_argument("--plain-only", action="store_true",
                    help="Send only the original plain-text body, without HTML.")
    ap.add_argument("--verify", action="store_true",
                    help="After sending, reconnect over IMAP and confirm the "
                         "message actually landed. Exit 3 if it did not.")
    ap.add_argument("--message-id",
                    help="Use this exact Message-ID instead of generating one. "
                         "For callers (e.g. question_channel.py) that must know "
                         "the id in advance to match a later In-Reply-To.")
    ap.add_argument("--smtp-only", action="store_true",
                    help="Skip agent-mail and send through Gmail SMTP only.")
    ap.add_argument("--project", help="Clayrune project id for agent-mail "
                    "(default: CLAYRUNE_PROJECT_ID).")
    ap.add_argument("--session", help="Clayrune session id for agent-mail "
                    "(default: CLAYRUNE_SESSION_ID).")
    args = ap.parse_args()

    import datetime as _dt
    import os as _os
    _home = _clayrune_home()
    # The kill switch below also stays pinned to the real ~/.clayrune whatever
    # CLAYRUNE_HOME says (the override is honoured as well): a pause that
    # silently stopped working because the state dir moved would put mail
    # back in Ron's inbox.
    _kill_homes = (Path(_os.path.expanduser("~")) / ".clayrune", _home)

    # KILL SWITCH (2026-09-10). Touch ~/.clayrune/mail_paused and every sender
    # stops, whatever called it. Added after Ron's inbox kept filling through
    # paths I had already "fixed" twice: the only place that reliably stops all
    # of them is the mailer itself. Delete the file to resume.
    if any((_h / "mail_paused").exists() for _h in _kill_homes):
        print("send_mail: refused, ~/.clayrune/mail_paused exists", flush=True)
        return 4

    # PYTEST GUARD. On 2026-09-11 tests/test_tunnel_watchdog.py sent four real
    # "Remote access DOWN" emails to Ron before those specific tests were
    # patched -- the ledger below already recorded PYTEST_CURRENT_TEST but
    # still let the send through. Same gate mc/workflows.py already uses
    # (_notify_approval_waiting / _send_operator_notification, ~lines
    # 1195/1264): refuse under pytest unless explicitly opted in. This closes
    # the class, not just the tests that were already caught.
    under_pytest = bool(_os.environ.get("PYTEST_CURRENT_TEST"))
    live_mail_opt_in = bool(_os.environ.get("MC_LIVE_MAIL_TESTS"))
    refused_for_pytest = under_pytest and not live_mail_opt_in

    # SENDER LEDGER. Every caller is an anonymous subprocess, so nothing
    # recorded WHO sent what. One append-only line per attempt.
    try:
        _home.mkdir(parents=True, exist_ok=True)
        with (_home / "sent_mail.log").open("a", encoding="utf-8") as _fh:
            _fh.write("\t".join([
                _dt.datetime.now().isoformat(timespec="seconds"),
                str(_os.getppid()),
                _os.environ.get("CLAUDE_CODE_SESSION_ID", "-"),
                _os.environ.get("PYTEST_CURRENT_TEST", "-")[:60],
                (args.subject or "")[:100].replace("\t", " "),
                "refused" if refused_for_pytest else "attempted",
            ]) + "\n")
    except Exception as e:
        print(f"[send_mail] sender ledger write failed: {e}", file=sys.stderr,
              flush=True)  # a ledger failure must never stop a real send

    if refused_for_pytest:
        print("[send_mail] refused: running under pytest (set MC_LIVE_MAIL_TESTS=1 "
              "to actually send from a test)", file=sys.stderr)
        return 5

    # Resolve body: --body > --body-file > stdin.
    if args.body is not None:
        body = args.body
    elif args.body_file:
        try:
            body = Path(args.body_file).read_text(encoding="utf-8")
        except Exception as e:
            print(f"[send_mail] cannot read --body-file {args.body_file}: {e}",
                  file=sys.stderr)
            return 2
    elif not sys.stdin.isatty():
        body = sys.stdin.read()
    else:
        print("[send_mail] no body: pass --body, --body-file, or pipe via stdin",
              file=sys.stderr)
        return 2

    # AGENT-MAIL FIRST (MC-1166). An agent session's mail goes to the verified
    # owner through agent-mail; any failure falls through to Gmail below, so a
    # mail is never lost. --to / --message-id name a specific recipient or
    # thread header that agent-mail cannot honour, so those stay on SMTP.
    if not (args.smtp_only or args.to or args.message_id):
        import agent_mail_route

        if agent_mail_route.attempt(args.subject, body, project=args.project,
                                    session=args.session, verify=args.verify):
            return 0

    cfg = _load_config()
    user = (cfg.get("user") or "").strip()
    # Gmail shows App Passwords as "abcd efgh ijkl mnop"; SMTP wants no spaces.
    app_password = (cfg.get("app_password") or "").replace(" ", "").strip()
    # Fall back to the sending account (mail yourself) rather than to any
    # hardcoded address — see DEFAULT_TO.
    to_addr = (args.to or cfg.get("to") or DEFAULT_TO or user).strip()
    host = (cfg.get("host") or DEFAULT_HOST).strip()
    try:
        port = int(cfg.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT

    if not user or not app_password:
        print(
            "[send_mail] Gmail credentials not configured. Set NIGHT_MAIL_USER "
            f"+ NIGHT_MAIL_APP_PASSWORD, or create {CONFIG_PATH}. "
            "See tools/night-review/README.md.",
            file=sys.stderr,
        )
        return 2

    msg = build_message(args.subject, body, user, to_addr,
                        message_id=args.message_id, plain_only=args.plain_only)

    try:
        ctx = ssl.create_default_context()
        with _smtp_connect(host, port) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ctx)
            smtp.ehlo()
            smtp.login(user, app_password)
            smtp.send_message(msg)
    except Exception as e:
        print(f"[send_mail] send failed via {host}:{port}: {e}", file=sys.stderr)
        return 1

    print(f"[send_mail] sent '{args.subject}' to {to_addr}")

    if args.verify and not can_verify(host, user, to_addr):
        print("[send_mail] verify skipped: the mailbox check only works for a "
              "Gmail host sending to the sender's own address", file=sys.stderr)
    elif args.verify:
        if _verify_delivered(user, app_password, msg["Message-ID"]):
            print("[send_mail] verified: message is in the mailbox")
        else:
            print("[send_mail] NOT DELIVERED: Gmail accepted the message but "
                  "it is not in INBOX or All Mail. Treat this send as failed.",
                  file=sys.stderr)
            return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
