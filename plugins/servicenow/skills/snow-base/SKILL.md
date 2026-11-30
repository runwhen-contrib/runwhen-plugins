---
name: snow-base
description: >-
  The ServiceNow integration's own skill, read-only. check verifies the connection
  (the integration user's sys_user record, then incident and task_sla) and is the
  connection's permission check. Use to confirm a ServiceNow connection works or to
  see which tables it can read.
runwhen:
  role: [permission-check]
  appliesTo:
    types: [servicenow/instance]
  tags: [servicenow, permission-check]
---

## When to use

Reach for `check` when a ServiceNow connection is new or a read fails with `permission_denied`.
The platform runs it itself when a connection is confirmed.

It reads `sys_user` for the integration user, then `incident` and `task_sla` with
`sysparm_limit=1`, plus any other table a read rule names, all through the Table API with the
connection's credential (which reaches curl through the environment, never a command line).

## What it tells you

- `access`: one verdict per rule, in input order. A rule is `{table, access}`. `read` is
  `granted` when the table answers, `denied` on an HTTP 403, and `unverified` when the answer
  cannot show it (no sys_user row for the principal). `write` is always `unverified`: the check
  never mutates, so it cannot show the `itil` role's write access.
- `principal`: the integration user (`user_name`, `name`, `sys_id`). The triggers compare
  `user_name` with a record's `sys_updated_by` to mark the platform's own updates as `self`.

An HTTP 401 fails the whole check as `permission_denied`: the credential itself is wrong. An empty
result is not a denial, because ServiceNow ACLs often filter rows instead of refusing the table.
