# Clayrune v2.6.0

Everything since v2.4.8, November 3 to December 18, 2026. v2.5.0 and v2.5.1 were tagged but never published; their changes are included here. Full detail is in `CHANGELOG.md`.

After updating, restart Clayrune and reload any open dashboard tab.

## The Desk

- The Desk opens on a calendar of your dated posts, by week, month or list. You can write, plan and move posts there, with or without a campaign.
- **To review** is one queue for every post waiting on you, with **Approve** on each and **Approve all** for up to 50 at a time.
- An approval covers exactly what you were shown. If the text, account, time or media changes afterwards, the post goes back to **To review**.
- An approved post keeps trying when a platform is busy or unreachable, and the retries survive a restart. A post that might already be live is never sent again. If the result is unknown, check the account and choose **Did not post** to release the spend held for it.
- Pictures and video can go out on automatic X posts after you turn on **Pictures and video** in the account's Permissions.
- Posts can be published to a website you own.
- Each campaign has an **Autopilot** block, off until you preview it and turn it on with your passcode. Campaigns from earlier versions carry over with Autopilot off.
- Each project has one Desk agent you can talk to from any Desk screen. It can change drafts when you ask, and each change has an **Undo**. It cannot approve or publish.
- New connected accounts start with Read and Post switched off. You choose which permissions to grant.

## Chats and Floor

- Open **N working** in the desktop status row to see who is working across projects and jump to their chat.
- Quick replies sit above every chat box. Edit them in **Settings > Floor defaults > Quick replies**, or per project from its menu.
- Open chats stay where you left them when another chat updates.
- Reports from delegated agents wait until the parent chat is free, and the chat says so if a report could not be delivered.
- A clock marks chats started by a schedule, the steward, the night review or a workflow.
- Incognito chats stay in the list with an `off the record` tag, and memory never reads them. **Forget this conversation** takes a chat out of memory, and can be undone.
- The project lead's chat is listed first. **Lead check-ins**, in Project Profile, lets the lead follow up on overdue work during hours you choose.
- Chat flags a test result as **UNVERIFIED** when it recognizes a command that hides the test runner's exit status.
- The chat composer has a larger emoji picker that remembers your recent picks.

## On a phone

- Project chat lists open faster. The message field keeps focus when you send, and the chat follows the keyboard.
- Back closes what is open in the Desk first, and returns to the dashboard after a chat search.
- **Pair a phone** shows a QR code for the updated Android app when your remote access supports it.

## Long chats and allowances

- The size at which a long Claude chat moves to a fresh context is worked out per chat. You can set limits per character in **Settings > Providers > Per-character rollover limits**.
- Long follow-up instructions and unanswered messages carry over in full.
- Each Claude model family keeps its own weekly allowance, so running out of one leaves the others available.
- **Model tier fallback** can offer a lower tier from the same provider when you reach a limit. Ask is the default.

## Memory

- Clayrune makes a verified daily copy of each project's memory and keeps the latest 14 automatic copies by default.
- Lines Clayrune adds to a project's memory index are kept short. When the index is full, a new automatic line is left out and the log says why. Lines you wrote are never moved.

## Browser pane and agent mail

- In a manual chat, an agent can see and operate the visible browser tab. Unattended use is off by default and needs your passcode, a saved login and an allowed domain.
- You can reply to an agent's email and have the answer reach the conversation that asked. Agent mail is off by default and needs a configured mail service.

## Feedback

- **Send feedback** sends from the dashboard. If delivery cannot be confirmed, it offers an email draft.

## Security

- Only a person using the host computer can set its first dashboard passcode.
- Saving shared or project rules, signing a provider out, opening a terminal for provider sign-in and including vault entries in a backup all ask for the dashboard passcode.
- Agents can no longer create projects or change a project's workspace, agent setup or safety settings.

## Installers and Windows

- Agent commands on Windows start with UTF-8 output, and named time zones now work. The update installs `tzdata` for this.
- The Windows installer links to the exact setup script it runs.
- On macOS, the script installer creates a working launcher in Applications. The packaged Mac app includes the full set of built-in skills.
- Rerunning the script installer stops before a resync would discard tracked edits or local commits.
