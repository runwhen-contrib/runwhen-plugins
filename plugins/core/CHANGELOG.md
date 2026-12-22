# Changelog

## 0.2.0

- Add a `daily-digest` schedule subscription to the triage agent template: weekdays at 11:00 UTC, a fresh
  session per run, and off by default. It has no conversations or notifications; a workspace admin turns it on
  and chooses recipients.
- The digest prompt states counts only from lookups made in the same run, and marks a quiet day `nothing_new`.
- No connectors, discovery, events, or task permissions are added.

## 0.1.0

- Add the triage agent template with member chat, the chat model tier, and four conversation starters.
- No connectors, discovery, events, or task permissions are added.
