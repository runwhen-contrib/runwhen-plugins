# Changelog

## 1.0.0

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
- Record intended-payload digests in bot-owned Slack metadata for normalization-safe retry;
  reconcile up to 300 messages per history scan. Draft blocker: larger root histories need an
  immutable operation anchor contract to permit duplicate-safe scoped reconciliation.
- Permission increase: conversation and notify tasks require bounded channel/thread history reads.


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
