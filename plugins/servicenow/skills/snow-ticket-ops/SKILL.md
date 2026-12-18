---
name: snow-ticket-ops
description: >-
  ServiceNow incident operations through the Table API. Reads: get-incident (with its latest
  comments and work notes), search-knowledge (published KB articles by keyword),
  find-similar-incidents (resolved and closed incidents by keyword or CI, with their close notes and
  the KB articles they cite), list-assignment-groups, and the trigger tasks poll-assigned,
  get-incident-event, poll-sla-warnings and poll-scheduled-changes. Writes: resolve-incident; journal replies belong to conversations. default-filter is the standard
  subscription filter. Use to read or work a ServiceNow incident, to find out whether it happened
  before and what fixed it, or as the delivery of the incident.assigned, incident.updated,
  incident.sla_warning and change.scheduled triggers.
runwhen:
  appliesTo:
    types: [servicenow]
  tags: [servicenow, incident, ticket, trigger, knowledge]
---

## When to use

`get-incident` returns one incident by sys_id or number with display values and its last 10
comments and work notes. Use `say` for the incident work-note conversation. Customer-visible comments require the separate
`comments` conversation in approved configuration. `resolve-incident` moves the incident to
Resolved with approval; resolve only with evidence the fix worked.

Before working an incident, look for a fix someone already wrote down. `find-similar-incidents`
with a few distinctive keywords from the ticket (component, host, error text) finds resolved and
closed incidents that mention them, with their close notes. `incident: <number>` keeps only those
on that incident's configuration item (and leaves the incident out); with no keywords it lists the
newest ones there. `search-knowledge` finds published knowledge articles by keyword, or by
the KB number a close note cites. A match is a lead, not a diagnosis: confirm the symptom it
describes before applying its fix.

The poll tasks are what the triggers run on a schedule; `get-incident-event` is the refetch after
the Business Rule posts a sys_id to `incident.updated`.

## What each task tells you

- Every incident carries display values (`state: In Progress`, `priority: 2 - High`,
  `assignment_group: DB-Ops`), the CI as `{sys_id, name}`, and `journal`, newest first, each entry
  `comments` (customer-visible) or `work_notes` (internal).
- The poll tasks return `events` (D144 envelopes) and `nextCursor`. With no cursor they read
  nothing and return the current time, so a new trigger starts from now. `poll-assigned` marks an
  incident `closed` in the Resolved, Closed and Canceled states, else `created`; `get-incident-event`
  says `updated` instead of `created`. `self` is true when the connection's own user made the last
  update, so the platform drops its own echoes. `version` is `sys_updated_on#sys_mod_count`.
- `poll-sla-warnings` reports an active SLA at or past `slaWarningPercent` (75) as an `updated`
  incident event with `elapsed_pct` and `sla_name` in the payload. `poll-scheduled-changes` reports
  changes starting within 2 hours as `change` events.
- `search-knowledge` and `find-similar-incidents` return `terms` (the keywords searched: words of 3
  or more characters and "quoted phrases", at most 8), `total`, `more` and `items`. Items holding
  every keyword come first, then those holding the most (`matched` lists which), newest first within
  each. `more: true` means a query filled its page, so older matches may exist: sharpen the
  keywords. A knowledge item has the article as plain text (at most 4000 characters); an incident
  item has its close code, close notes and `kb`, the KB numbers its close notes or description cite.
- `resolve-incident` returns the incident object with action `closed`. Journal delivery and
  its receipts belong to the configured conversation.
- `default-filter` skips an incident opened more than `maxAgeDays` ago or with a priority in
  `skipPriorities`, saying why; else it accepts with the CI and up to five change requests on it
  in the last 7 days, which the agent sees as context.

## Limits

Polls read at most `maxPages` pages of 100 records per run, oldest change first. Timestamps are
UTC (`YYYY-MM-DD HH:MM:SS`, the Table API's own `value`, not the display time zone). Polls read
`sys_updated_on >= cursor`, so the record at the cursor is read again on the next run; its `version`
(update time plus `sys_mod_count`) is unchanged and the platform drops the duplicate.

The searches use encoded-query `LIKE` (substring, case-insensitive), not the instance's text index,
so there is no stemming or relevance score: `restart` finds `restarted`, but `restarted` does not
find `restart`, so prefer stems. They read published articles only (`workflow_state=published`), and incidents in the
Resolved and Closed states opened within `days` (365); a Canceled incident carries no fix.
