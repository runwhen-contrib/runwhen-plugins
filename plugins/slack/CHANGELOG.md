# Changelog

## 0.1.1

- Use the agent package `writes_without_approval` policy. Only tasks listed here may skip approval when the connection policy is also `auto`; every other write asks for approval. Requires the December 2026 agent-version backend contract.

## 0.1.0

- Runner-held Slack connector and same-team bot/reader authentication check.
- Reference-based mention, DM and thread events with actor/version binding and bounded history/replies polling.
- Self echoes keep timeline IDs but omit all message text, including private account-link bearer URLs.
- Policy-gated post, ledger update, reaction, deterministic working-status and private account-link tasks; approval-first agent template.
- Initial scopes: app_mentions:read, channels:history, im:history, chat:write, im:write;
  private channels additionally groups:history and reactions additionally reactions:write.
