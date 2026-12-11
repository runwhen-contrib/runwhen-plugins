# Changelog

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
