# Clayrune v2.7.1

Everything since v2.7.0, December 23 to December 29, 2026. Full detail is in `CHANGELOG.md`.

After updating, restart Clayrune and reload any open dashboard tab.

## Hebrew and Arabic

- Right-to-left replies line up on one right edge. Before, short replies sat against the left side.
- A line that opens with an English word, such as "SPF" or "Reply-To", now reads right to left. Headings, documents, plans and tables follow the same rule.
- Code next to an English word keeps its place in the sentence.

## Before you update

- New browser panes use Google Chrome when it is installed. To keep the bundled browser, set `"browser_pane_prefer_chrome": false` in `config.json`.
- The Documents tab lists plans and the documents agents showed you. **All agent files** brings back the old list. The first read can take a couple of minutes on a very large project.
- A Desk Autopilot that is already on keeps sending text only. Turn it off and on again to include pictures and video.

## Chats

- **Send a waiting message to a new chat.** Its attachments go with it, and the answer comes back to the first chat.
- Waiting messages no longer show twice after the server rebuilds a chat, and an open chat keeps updating after you switch its engine.
- **Load earlier conversation** no longer moves the text you are reading, and skips parts already on screen.
- A command an agent started in the background keeps running when the chat's context rolls over. Not tested on macOS or Linux.
- Typing no longer lags with several projects open.
- The Floor and agent status refresh faster, and a running test suite no longer slows the dashboard on Windows.
- The Floor says when a chat was moved to another agent, and why.

## Browser pane

- Website dropdown menus, date and time pickers, and HTTP sign-in prompts now appear in the pane.
- **Print to PDF** saves a page through a download link. Fullscreen fits the pane.
- Upload links work in every tab you open.
- The pane says when a page is blocked, fails to load, or closes a popup.
- Panes opened without a saved profile are silent on the computer that runs Clayrune.

## Models and memory

- Codex can continue on an OpenAI API key when the weekly allowance is used up, up to a weekly dollar cap. It is off until you turn it on with the dashboard passcode, in **Settings > Agent Providers > Codex**.
- The key box in **Agent Providers** says "saved" only when a key is saved.
- You get one notice when a project's memory index is too long for Claude to load in full.

## The Desk and Studio

- A campaign can keep 7 days of posts ready. Off until you turn it on.
- Website posts you approved with a time go out at that time.
- Autopilot can send approved pictures and video on X, and holds a post the same account already has.
- **Post it** fills in a LinkedIn post, and you press **Post**. Not yet checked against the live LinkedIn site.
- A draft with a set time says when it still needs approval. A post with no text cannot be approved.
- **Agent listings** is a checklist for directories that AI tools read. You submit everything yourself.
- Studio suggests a video model for your scenes, and Higgsfield can render with many more models.

## Projects and safety

- If deleting a project is refused because a file is open, the project, its attachments and its chats all stay.
- A chat warns you when an installed skill decodes hidden content and runs it as code.
- **Release** on a social draft releases exactly what was on screen.
- **Engineering practices...** is a new panel in the project window menu. Nothing is switched on for any project.
