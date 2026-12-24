# Clayrune v2.7.0

Everything since v2.6.0, December 18 to December 23, 2026. Full detail is in `CHANGELOG.md`.

After updating, restart Clayrune and reload any open dashboard tab.

## Before you update

- Clayrune now refuses requests that arrive under a host name it does not know. `localhost`, IP addresses, this machine's own name and the remote-access address keep working. If you use a reverse proxy or your own DNS name, add it to `MC_ALLOWED_HOSTS`.
- Opus 5.6 and Sonnet 5.6 need Claude Code 2.1.354 or newer.
- The learning system no longer writes skill and preference proposals. Skills you already installed stay.

## Chats

- **Move a chat to another vendor.** The model menu lists every signed-in vendor. Pick a Codex, Gemini or Qwen model and your next message runs there, in the same chat, with the conversation so far. Clayrune never moves a chat by itself.
- Unsent words, and the picks on a half-filled answer card, survive a page reload.
- A message never goes out without its attached file. If an upload fails, your words and files return to the box with the reason. After a reload during an upload, the words come back and the files need attaching again.
- Every code block has a **Copy** button.
- Project headers, message boxes and Send buttons carry the project's color, so you can see which project you are messaging.
- **Make this a regular chat** turns a scheduled or dispatched chat into one you can continue normally. It asks for the dashboard passcode.
- The chat says when Claude's safeguard moved it to another model.
- Popped-out chats no longer block other requests, and Stop tells you when it did not get through.

## Agents and the Floor

- Answer a waiting agent's question, or approve its plan, from **Waiting on you** or the Floor without opening the chat.
- A deleted agent stays in a bin for 30 days, with a **Restore** button in **Personas**.
- The list of working agents says since when one has been quiet.
- A parent chat hears correctly how its agents ended, including when one waits for a usage limit or a server restart cuts it off.
- A chat that is waiting on its own command or a long hook is no longer ended as hung.

## Learn

- New practice lessons: your project's main agent, more than one chat, agents working side by side, the backlog, when an agent needs you, handing work over, work on a timer, and running a workflow. The Floor lesson now covers making your own agent.
- Practice does not run a model or change your projects.
- Lessons work on a phone, and going ahead of a step no longer gets one stuck.

## Models and usage

- Claude Opus 5.6 and Sonnet 5.6 are in the model lists.
- Codex runs at `xhigh` and `max` effort when the chosen model supports them.
- The Usage report has a **Background calls** section: what Clayrune ran behind the scenes, on which vendor, and the tokens when known. For Codex it compares OpenAI's own daily count with what Clayrune recorded.
- The Claude usage bar stays current while Claude is idle.
- Clayrune warns you from 10 days before a Claude sign-in ends, with a **Renew** button.

## Workflows and schedules

- Answer a workflow's approval step on screen, and see what each step of the last run produced.
- One failed read of the schedules file can no longer delete your schedules.
- Daily, weekly and cron times stay right across a clock change.
- You get a notice when a schedule stops working, when a restart is needed, or when commits have waited over a day to be pushed.
- A background job cut off by a server restart is reported to the chat that started it.

## On a phone

- A video or sound opens over the chat with a **✕** and a **Download** link. Back closes it and leaves you in the chat.
- **Hide reply text in notifications** keeps the text in the Clayrune inbox. Off by default.
- The open chat's back arrow is full size.

## The Desk and browser pane

- **Fill in on Instagram** and **Fill in on YouTube** open the right browser profile themselves, and still stop before Share or Publish.
- Higgsfield scenes with pictures render again, and its results are read correctly.
- A site's own "Copy link" button in the browser pane reaches the clipboard of the device you are on.

## Security

- The skill import scan blocks a skill that decodes hidden content and runs it as code.
- Vault values are masked in chat text and in transcripts shown by Clayrune.
- Project pages opened in Clayrune run in a sandbox.
- The remote-access connector's key is no longer on its command line.
- Temporary MCP settings files, which can hold a server's token, are deleted when their run ends.

## Installers and Windows

- The Windows shortcut can replace a server that hangs. It asks first, and only ends the server of its own folder.
- On Windows, an agent's background command can no longer stop the server from answering.
- After a restart, every open page comes back by itself.
- Project folders with a space, dot or accent in the path find their Claude memory and chats. If you have such a project, make a new backup after updating.
