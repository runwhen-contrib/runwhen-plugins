# Slack

A runner-held Slack connection, one `message.received` event and ordinary reply tasks. Mentions,
direct messages and unmentioned replies in an open thread share one Slack Events API callback.
The event subject is `thread` with key `<team>:<channel>:<root timestamp>`. Match fields are
`channel`, `conversation_type` (`im` or `channel`) and `addressed_bot`.

## Connection and source

Create a Slack app with bot scopes `app_mentions:read`, `channels:history`, `im:history`,
`chat:write`, `im:write`, and optionally `groups:history`/`reactions:write`. Subscribe to
`app_mention`, `message.im`, `message.channels`, and optionally `message.groups`. Invite it to
the selected channels. Keep Socket Mode, interactivity and slash commands off for this release.

Store `botToken` and optional `readToken` only in the connection's runner credential reference.
The reader defaults to the bot token; a separate reader must authenticate to the same team.
Verify the actual tenant's history/thread access. The permission check authenticates both tokens
but reports scope rules unverified because it neither enumerates every conversation nor mutates.
Configure the admin-controlled `eventIdentity` connection input with the checked `authority`
(Slack team ID), `botUserId`, and optional `accountLink.task` set to
`slack:slack-messages/send-account-link`, plus optional `statusReply.task` set to
`slack:conversation-thread/working-status` for a deterministic pre-model working reply. Check outputs do not update those inputs automatically.

Configure the event instance with the Slack app's **Signing Secret** as provided verification
material, and set Slack's **Request URL** to its minted webhook URL. The platform edge's audited
`slack` profile verifies timestamped signatures, answers challenges and extracts only typed
message references. Tokens stay on the runner. The task refetches the specific occurrence,
rejecting mismatched editor/version/authority. Ordinary bot messages without a human `user` ID
are excluded; an app's own message with its authenticated `user` ID is marked `self`. Self events
retain routing and timeline IDs with an empty message body, so private account-link proofs are
not copied from Slack back into stored source events. Human message text is preserved.

## Replies and identity

Source-thread replies use `say`, delivered through `conversations/thread`. Its key is
`{{team}}/{{channel}}/{{root_ts}}`, matching normalized event payloads. The API `open` task
posts the supplied summary as a root, then the full report in bounded thread chunks. With no
summary, the full text is chunked, beginning at the root. It never derives a summary or link.
`post`, `update`, `ack` and deterministic `working-status` verify the authenticated workspace,
source subject/state and actual thread membership; update only changes this bot's messages.
`message.messageId` for an update is the Slack timestamp in that thread. The moved working-status
task retains its event-only input: it verifies the admitted human event and derives stable operation
identity from its durable event ID and canonical source thread.

`notify-channel/notify` posts elsewhere on agent judgment and requires approval in the template.
An unlinked actor receives the unchanged deterministic `slack-messages/send-account-link` private
DM before a model turn; the account-link task is absent from the template's agent write allowlist.

API conversation operations require a stable `operationId` and UTC `operationStartedAt` ending in
`Z`. Retries retain both. Each write searches from five minutes before that operation start,
bounded to twenty pages of fifteen messages. A bot-owned metadata match on any page recovers the
earlier part, even if more history remains. Only a complete search establishes absence; an
incomplete search without a match refuses to write because the message may already be there.
Existing thread roots are checked separately, so older replies do not consume the retry window.
Never change the payload for an existing operation. Intended-payload digests in bot-owned message
metadata handle Slack URL/emoji normalization without accepting changed payloads under the same
operation identity. The timestamp is a search bound and is excluded from the payload digest.
Working status derives its stable start from the admitted source message timestamp.

`notify-channel/notify` sends one message with one `chat.postMessage` call, without history reads,
threads, chunks or an operation ID. It refuses text over 40000 characters before writing and is
not idempotent. An unclear outcome fails with “may have been posted; check the channel”; another
post needs a new approval. Slack rate limits fail without immediate retry.

For post-only delivery choose `incoming-webhook` and store `webhookUrl` in the runner credential
reference. It produces `slack/webhook`, restricted to `conversations/thread:post`. The selected
`open-webhook` task accepts no target, posts the supplied summary (or plain full text when absent)
and any supplied Continue in RunWhen link. It returns an empty objects list, no key and no thread
state: the platform receipt is delivered without holding a conversation. It performs one write,
never automatically retries an ambiguous outcome, and refuses text exceeding Slack's 40000-character
limit before posting. Supply a summary for larger webhook reports. API reports allow up to 64
3500-character chunks; larger reports are refused before any write.

Breaking task IDs in 1.0.0: `slack-messages/post-message`, `slack-messages/update-message`,
`slack-messages/react`, `slack-messages/working-status` move respectively to
`conversation-thread/post`, `conversation-thread/update`, `conversation-thread/ack`, and
`conversation-thread/working-status`. Reconfigure source replies to use `say`.

## Poll fallback

Configure task settings `channels` (explicit IDs), `startAt` (Slack timestamp), and `maxPages`
(1–5, default 1). The default poll interval is five minutes; verify tenant limits before changing
it. Each page is limited to 15 messages. The cursor retains a fixed snapshot upper bound,
resumable pages and up to 200 discovered thread roots. Events and cursor must commit atomically.
A missing continuation token on a truncated page fails without advancing the cursor.

Polling cannot discover replies to parents before the initial history window, and cannot reliably
observe edits/deletions of older messages. Webhook refetch tests cover those edit/version fences;
a single message deletion never closes a thread. Larger installs must use webhooks rather than
exceeding the bounded root set. Files/attachments, modals, slash commands and interactive approval
buttons are not supplied by this plugin. Approval links use the authenticated RunWhen UI.

Sources: [Events API](https://docs.slack.dev/apis/events-api/),
[signing](https://docs.slack.dev/authentication/verifying-requests-from-slack/),
[history](https://docs.slack.dev/reference/methods/conversations.history/),
[replies](https://docs.slack.dev/reference/methods/conversations.replies/),
[postMessage](https://docs.slack.dev/reference/methods/chat.postMessage/).
