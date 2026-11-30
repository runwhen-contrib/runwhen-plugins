---
name: snow-ticket-ops
description: >-
  ServiceNow incident operations through the Table API. Reads: get-incident (with its latest
  comments and work notes), list-assignment-groups, and the trigger tasks poll-assigned,
  get-incident-event, poll-sla-warnings and poll-scheduled-changes. Writes: add-work-note
  (internal), add-comment (customer-visible) and resolve-incident. default-filter is the standard
  subscription filter. Use to read or work a ServiceNow incident, or as the delivery of the
  incident.assigned, incident.updated, incident.sla_warning and change.scheduled triggers.
runwhen:
  appliesTo:
    types: [servicenow/instance]
  tags: [servicenow, incident, ticket, trigger]
---

## When to use

`get-incident` returns one incident by sys_id or number with display values and its last 10
comments and work notes. The writes post to it: `add-work-note` is internal, `add-comment` is seen
by the caller and notifies them, `resolve-incident` moves it to Resolved. Ask before a comment, and
resolve only with evidence the fix worked.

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
- Writes return `objects`: the work note or comment created (its journal sys_id), or the incident
  closed. When the entry cannot be read back the write still happened and the run is `partial`.
- `default-filter` skips an incident opened more than `maxAgeDays` ago or with a priority in
  `skipPriorities`, saying why; else it accepts with the CI and up to five change requests on it
  in the last 7 days, which the agent sees as context.

## Limits

Polls read at most `maxPages` pages of 100 records per run, oldest change first. Timestamps are
UTC (`YYYY-MM-DD HH:MM:SS`, the Table API's own `value`, not the display time zone). Polls read
`sys_updated_on >= cursor`, so the record at the cursor is read again on the next run; its `version`
(update time plus `sys_mod_count`) is unchanged and the platform drops the duplicate.
