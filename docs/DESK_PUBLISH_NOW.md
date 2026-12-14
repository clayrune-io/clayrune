# Desk Publish now

Publish now releases the displayed version for the selected account after dashboard passcode confirmation. It overrides the scheduled time for that version. Edits to the text, destination or attachment bytes require reviewing the changed post. The action grants no permission to another version, an agent or the scheduler.

| Destination | What happens after the click | What counts as published |
| --- | --- | --- |
| X direct | Send through the account's API. Keep the receipt while X checks the post. | Matching post ID from X, or a person checks the receipt link and confirms. |
| LinkedIn Company Page direct | Send through the API when the app and account have posting access. If access is unavailable, offer to publish this version by hand. | A person checks the platform receipt link when read-back is unavailable. |
| X or LinkedIn by hand, site blog | Show approved text, downloadable files and the destination. Open the X composer, LinkedIn Page or configured blog address. | The person posts there, optionally pastes the permalink and presses **I posted it**. |
| Instagram or YouTube with browser assistance | Show the same task. The person can request browser assistance to prepare the approved media and text, then presses the platform's final button. | The person confirms publication in the task. |
| Instagram, YouTube or TikTok configured read-only | Offer a copy-and-open task. The account keeps its read-only capability. | The person confirms publication in the task. |

A blog has no Desk API publisher. A custom service connection is not a publishing account. A preview or missing account requires selecting an available destination.

Removing a destination from an existing Calendar post archives that copy immediately. Review uses the remaining versions, and their approvals remain in effect.

If X refuses the send, the selected post shows **Publish failed**, the account and the reason. **Reconnect account** opens sign-in for that release. After X confirms the same handle and grants the missing permission, the Desk retries the original approved text and attachments. A different identity, modified post, campaign pause or spending cap stops the retry. A failed release can be reopened in **Calendar → Publishing tasks**.

In **Connections > Edit > Permissions**, the X sign-in section shows the upload permission recorded for that account. **Sign in** opens X authorization for a fresh posting and media grant. This account-only action does not send a post. To resume a failed release immediately, use **Reconnect account** on that post.

X advertises `media` for uploads. The callback checks the returned token scope and account identity before replacing the saved sign-in. A missing scope, a different account or a refused callback leaves the prior sign-in in place. The vault audit records the start, result and recognized returned scopes. [X authorization-server metadata](https://api.x.com/.well-known/oauth-authorization-server)

The sign-in return page is sent before that retry runs, because a video upload can take minutes and the browser waits on the response. The flow stays `resuming` until the publish attempt ends.

Reconnecting alone never confirms a post. The Desk shows the X receipt while verification is pending. If the create response was lost and X may have posted it, check the account and paste the live X post link to record human confirmation.

The post displays the next action for a locked vault, rejected sign-in, platform refusal, invalid text or media, paused campaign, or explicit campaign spending cap. A campaign change requires a separate decision because it affects other posts. The current version continues after the repair and the required human proof. For external billing the person signals when the change is complete.

Manual approvals remain accessible under **Calendar → Publishing tasks**, including older scheduled versions with no saved task. The list also holds accepted sends awaiting confirmation and sends with an unknown outcome. An uncertain send must be checked on the platform before any further posting. Confirmation never sends the post again. A platform receipt or a person-supplied permalink is retained. A by-hand confirmation without a URL identifies the human confirmation and has no inferred link.
