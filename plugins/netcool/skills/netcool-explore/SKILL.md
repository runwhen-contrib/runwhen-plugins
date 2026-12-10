---
name: netcool-explore
description: >-
  Read any allow-listed Netcool/OMNIbus ObjectServer table over the REST interface (alerts.status,
  alerts.journal, alerts.details, alerts.conversions, alerts.objclass, alerts.resolutions, catalog.databases,
  catalog.tables, catalog.columns, master.servergroups, service.status) with an ObjectServer SQL filter,
  column list and order, and get the raw rowset. Use when netcool-alerts does not fit: an alert's journal
  or details, custom columns, the schema. Read-only; never reaches users, permissions or tools.
runwhen:
  appliesTo:
    types: [netcool]
  tags: [netcool, explore, sql]
---

## When to use

- An alert's operator journal: `table: alerts.journal`, `filter: Serial = 3917148`, `orderby: Chrono ASC`
  (Text1 .. Text16 hold the note; UID is who wrote it).
- The probe's raw tokens for an alert: `table: alerts.details`, `filter: Identifier = '<identifier>'`.
- Columns this ObjectServer has (custom ones too): `table: catalog.columns`,
  `filter: DatabaseName = 'alerts' AND TableName = 'status'`.
- Questions netcool-alerts' inputs cannot express: `filter: Tally > 100 AND Severity >= 3`,
  `collist: Node,Severity,Summary,Tally`, `orderby: Tally DESC`.

## What it tells you

- `rowset` is the ObjectServer's answer: `coldesc` (each column's name, type and size; `utc` is epoch
  seconds) and `rows`. `truncated` and `omitted` say how many rows `maxRows` or `maxBytes` cut.
- `filter` is an ObjectServer SQL WHERE clause: = != <> > >= < <=, LIKE takes a regular expression, IN (...),
  NOT, AND, OR, parentheses, 'strings' with '' for a quote, and getdate() - <seconds> for "the last N seconds".
  There is no row limit in the REST interface: narrow with `filter` and `collist` rather than reading a
  whole table.
- Errors come back as task errors with the ObjectServer's message: `invalid_input` for a bad filter or
  column (400), `permission_denied` when the user's role lacks SELECT on the table (403), `not_found` for a
  table this ObjectServer does not have.

## What to try next

- Prefer `netcool:netcool-alerts/list-alerts` and `get-alert` for alerts.status: their outputs are compact,
  typed and named.
