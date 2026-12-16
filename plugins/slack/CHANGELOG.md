# 2.0.0

- Breaking: declare connector subject fields and explicit conversation v2 targets. Agent templates configure conversations explicitly.
- Move incoming webhooks to one-way notifications.

# Changelog

## 1.0.1

- Add recorded post and update examples that start with no saved conversation state. The current SDK requires the post example. No change to how the plugin behaves.

## 1.0.0

- Conversation operations list their tasks explicitly; credential types come from each task, with no default or fallback binding.

- Breaking: remove `slack-messages/post-message`, `slack-messages/update-message`,
  `slack-messages/react`, and `slack-messages/working-status`. Their replacements are
  `conversation-thread/post`, `conversation-thread/update`, `conversation-thread/ack`, and
  `conversation-thread/working-status`; source replies use `say`.
- Breaking: thread subjects now use `team/channel/root_ts`; normalized events add `root_ts`.
- Add API thread open with supplied summary root and full report replies, bounded reconciliation,
  and source-authority checks for replies, updates and acknowledgments.
- Add post-only `incoming-webhook` credentials and `open-webhook`; webhook delivery returns no
  thread key and shows a supplied Continue link. Ambiguous writes require manual inspection.
- Add approval-required `notify-channel/notify` for judgment-based posting elsewhere.
- Require stable `operationStartedAt` on open, post and update. Reconcile bot-owned operation
  metadata from five minutes before that start, accepting an early match and failing closed on
  incomplete searches. Verify existing roots separately from bounded reply searches.
- Record intended-payload digests in bot-owned Slack metadata for normalization-safe retry.
- Breaking: notify has no operationId; it sends one approved message, refuses oversize text and
  never reads history or automatically retries an ambiguous result.
- Permission increase: conversation tasks require bounded channel/thread history reads; notify
  requires only chat:write.


## 0.1.1

- Remove retired agent-template write declarations so the plugin validates with the current SDK.
- Task permissions and approval-policy behavior are unchanged.

## 0.1.0

- Runner-held Slack connector and same-team bot/reader authentication check.
- Reference-based mention, DM and thread events with actor/version binding and bounded history/replies polling.
- Self echoes keep timeline IDs but omit all message text, including private account-link bearer URLs.
- Policy-gated post, ledger update, reaction, deterministic working-status and private account-link tasks; approval-first agent template.
- Initial scopes: app_mentions:read, channels:history, im:history, chat:write, im:write;
  private channels additionally groups:history and reactions additionally reactions:write.
