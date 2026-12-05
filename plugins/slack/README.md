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
`slack:slack-messages/working-status` for a deterministic pre-model working reply. Check outputs do not update those inputs automatically.

Configure the event instance with the Slack app's **Signing Secret** as provided verification
material, and set Slack's **Request URL** to its minted webhook URL. The platform edge's audited
`slack` profile verifies timestamped signatures, answers challenges and extracts only typed
message references. Tokens stay on the runner. The task refetches the specific occurrence,
rejecting mismatched editor/version/authority. Ordinary bot messages without a human `user` ID
are excluded; an app's own message with its authenticated `user` ID is marked `self`. Self events
retain routing and timeline IDs with an empty message body, so private account-link proofs are
not copied from Slack back into stored source events. Human message text is preserved.

## Replies and identity

`post-message` returns a `slack/message` ledger object, whose ID is `<channel>:<timestamp>`.
Use that object for `update-message` and `react`. Reply in the source channel and root thread;
updates affect messages authored by this bot. The platform must authorize each sender and must
apply the normal write policy to all reply/status/reaction/account-link tasks. The template
starts with approval for all writes and installs no auto policy. `working-status` reads only the
admitted envelope's team/channel/thread IDs, posts fixed “Working…” text, and returns the message
object for the final update. There is no five-second status guarantee while approval is pending.

An unlinked actor gets a deterministic private DM containing an authenticated RunWhen account
link before any model turn. The platform dispatches `send-account-link` with `actorId` and
`signInUrl`; this task is not part of the agent template's write allowlist. It opens only that
actor's DM and posts fixed link-first wording. Never send the bearer link in a shared channel.
An email match alone is not a confirmed identity link.

A post timeout/5xx/malformed response can mean the message already exists: reconcile before
retrying. `operationId` accepts a stable UUID passed as Slack's `client_msg_id`; it is a
reconciliation identifier, not an exactly-once promise. A 429 fails without immediate retry.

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
