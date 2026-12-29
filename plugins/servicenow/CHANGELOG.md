# Changelog

## 3.1.2

- Writes no longer take a 200 at its word, or a 5xx or a timeout as "not written". ServiceNow drops a
  field a field-level ACL does not grant (or the table does not have) and still answers 200, and it can
  commit a write and lose the answer (a 503, a proxy or REST quota timeout):
  - `resolve-incident` checks the state in the answer: a 200 that leaves the incident open (the
    connection user may not set `state`, `close_code` or `close_notes`) is now `permission_denied`
    instead of reporting the incident resolved.
  - `add-work-note`, `add-comment` and both conversations read the journal back after a 5xx or a
    timeout: a note that landed is reported (no duplicate on retry), one that did not raises the
    original error saying a retry is safe. A 200 after which no note exists and the record was not
    updated by the connection user is `permission_denied` (a field ACL dropped `work_notes`).
  - `add-comment` (the skill) matches the entry it reads back by its text, so it no longer reports
    an earlier comment as the one it wrote.
- The Table API client tells the three 403s apart (`details.kind`: `acl_read`, `acl_write`,
  `data_policy`); a "Data Policy Exception" (a mandatory field missing or unknown, e.g. a close code the
  instance does not have) is now `invalid_input`, not `permission_denied`. A 429 carries a hint to wait
  for Retry-After; nothing retries within a run. 5xx and timeouts on a write carry
  `details.write_may_have_landed`.
- client.py documents how the Table API answers (200s that did not do what was asked, the 403 kinds,
  404 under a read ACL, 429, ambiguous 5xx), for future revisions. Checked against rw-sut's ServiceNow
  mock, which follows a real instance and grades a run's calls (rw-sut docs/servicenow-desk.md).
- No new tasks, inputs or permissions; requests are unchanged, so recorded fixtures replay as before.

## 3.1.1

- `incident.assigned` (`poll-assigned`) and `incident.sla_warning` (`poll-sla-warnings`) no longer stall
  when one read of maxPages x 100 records cannot get past a single `sys_updated_on` second. Before, a bulk
  update or import that gave more than maxPages x 100 incidents the same update time made every run read
  the same first pages and return the same cursor, so the records after them were never delivered; a cut
  read whose remaining rows were all in the cursor's own second stalled the same way. Now a run that
  maxPages cut short returns a keyset cursor, `YYYY-MM-DD HH:MM:SS|<sys_id>` of the last record emitted,
  and the next run reads the rest of that second after that record, then everything newer
  (`...sys_updated_on>{t}^NQ...sys_updated_on={t}^sys_id>{id}`, the same ordered keyset `incident.work_note`
  uses). A run that was not cut still returns a plain time and the next run reads that second again,
  as before. Plain-time cursors stored by earlier versions keep working; a keyset cursor is refused
  (`invalid_input`) by 3.1.0 and earlier, so a rollback should clear the trigger's cursor.
  `poll-sla-warnings` now also holds back the newest second of a cut read, like `poll-assigned`.
  Event versions (`<sys_updated_on>#<sys_mod_count>`) are unchanged.
- No new tasks, inputs or permissions.

## 3.1.0

- The `ticket-agent` template sets `concurrency: 5` on its three subscriptions (`incident.assigned`,
  `incident.sla_warning`, `incident.work_note`), so up to five incidents are worked at once instead of one. An
  incident that arrives while five are being worked is skipped, not queued, and is worked only if a later event
  for it arrives. Needs a papi that accepts `concurrency` in subscriptions.yaml (468-platform `v13/finesse`) and
  runwhen-capability with the matching schema; an older papi refuses the template.
- No new tasks, inputs or permissions.

## 3.0.0

- Breaking: auth method `user` is removed. It read one key, `credentials`, holding `<username>:<password>`, a
  workaround for papi holding one secret key per plugin connection; papi has taken per-field credential
  references since 468-platform#4567, so `basic` (keys `username` and `password`, the same user) is the default
  again and `oauth-password` can be connected too. `user` existed in 2.1.0 and 2.2.0 only, neither tagged; move
  a connection on it to `basic` with a reference to a Secret (or RunWhen store entries) with the two keys.
- No new tasks, inputs or permissions.

## 2.2.0

- Incident events (`incident.assigned`, `incident.updated`, `incident.sla_warning`) of an incident in the
  Resolved, Closed or Canceled state carry `resolution`: the state, close code and close notes as text
  (`State: ...`, `Close code: ...`, `Close notes: ...` lines), cut to 2000 characters, when the incident has
  a close code or close notes. RunWhen's learning runs take a captured closed case's reference answer only
  from the payload keys `resolution`, `comments` and `worklog`, so until now every ServiceNow case arrived
  without one. `close_code` and `close_notes` stay in the payload unchanged.
  Work notes stay in `journal` only, with no `worklog` key: on an incident RunWhen worked, the newest
  are often its own agent's, and repeating them would grow a poll's output.
- No new tasks, inputs or permissions.

## 2.1.0

- New read tasks in `snow-ticket-ops`, so an agent can find a fix someone already wrote down:
  `search-knowledge` (published `kb_knowledge` articles by keyword, with their text as plain text)
  and `find-similar-incidents` (Resolved and Closed incidents by keyword and/or configuration item,
  with close code, close notes and the KB numbers they cite). Both are encoded-query `LIKE`
  searches, which every instance answers: every keyword first, then the most keywords, newest first.
- **Permission increase:** read on `kb_knowledge` (`search-knowledge` declares it; the permission
  schema now lists the table, and the check reads it with `sysparm_limit=1`). The setup steps say
  the connection user must be able to read the published articles of the knowledge bases teams
  record fixes in. `find-similar-incidents` declares read on `incident`, which the connection
  already needed.
- New auth method `user`, now the first and the default: one secret key, `credentials`, holding
  `<username>:<password>` (split on the first ':'). papi holds one key of a plugin connection's
  credential, so `basic` (keys `username` and `password`) and `oauth-password` could not be
  connected through it. `basic` and `oauth-password` are unchanged; existing connections keep
  working. papi lists methods shorter names first, which puts `user` first there too.

## 2.0.0

- Breaking: declare connector subject fields and explicit conversation v2 targets. Agent templates configure conversations explicitly.

## 1.0.1

- Post the first incident work note or customer comment from the conversation key and connection when no state was saved. Cached state cannot redirect delivery to another incident.

## 1.0.0

- Conversation operations list their tasks explicitly; credential types come from each task, with no default or fallback binding.

- BREAKING: conversation open and post require the harness operationStartedAt timestamp. Journal reconciliation continues to use provider correlation markers.

- BREAKING: move `snow-ticket-ops/add-work-note` to the `incident` conversation and
  `snow-ticket-ops/add-comment` to the separate, customer-visible `incident-comment` conversation.
  Existing agents must republish their conversation configuration; the template now speaks with `say`.
- BREAKING: incident conversation keys include the canonical instance hostname (`instance/sys_id`).
- Internal work notes retain stable operation correlation; customer comments remain append-only and
  ambiguous outcomes must be inspected before retry. Customer comments have no inbound reply event.
- Resolve and other incident field changes remain approval-controlled skills.


## 0.3.2

- Use connector/connection terminology in plugin content. No permission changes.

## 0.3.1

- Remove retired agent-template write declarations so the plugin validates with the current SDK.
- Task permissions and approval-policy behavior are unchanged.

## 0.3.0

- Add poll-based `incident.work_note` conversations, journal-specific occurrence versions,
  immutable actor attribution, and a bounded overlap scan for late-visible journal rows.
- Correlate `add-work-note` appends with their journal objects. An optional stable `operationId`
  allows a visible prior result to be reconciled without another append; ambiguous writes still
  require reconciliation before retry. Customer-visible `add-comment` stays separate.
- The ticket agent subscribes to addressed work notes and requires approval for all three writes,
  including internal work notes. Review the copied template and its approval policies before use.
- **Permission increase:** journal conversation polling requires readable `sys_journal_field`
  attribution/content, `sys_user.user_name` and immutable `sys_user.sys_id`, plus incident state and
  assignment-group fields. Table access alone does not establish field/record ACL coverage.

## 0.2.1

- The `ticket-agent` template's model is `primary: chat` (was `primary: standard, helpers: [fast]`): `standard` is not a
  platform tier and `fast` can be Azure-only, so agents created from the template fell back to a model the
  gateway refused (502).

## 0.2.0

- Plugin format v2 (D158 D159 D160 D162): the connector, discovery and platform tasks move out of
  `integration/` and the `*-base` skills into `connectors/`, `discovery/`, `events/` folders; each item carries its own `lib/`. **Breaking:** task refs
  change (`snow-base/check` is `connector-servicenow/check`; the four poll and refetch tasks move to `event-servicenow-*`), and the connection is the resource root: resource paths are `servicenow/connections/<connection>/...`, the
  root type `instance` and the `root.canonicalKey` outputs are gone.
- `events/*/event.yaml` declare `matchFields` (and `incident.updated` `followUps: true`, replacing `updates:`); the
  refetch task takes `ref` (was `id`); the poll and refetch tasks no longer take `principal` (a `principal` setting
  holds it for recorded runs; a live run reads `SNOW_USERNAME`). The agent template subscribes with `event:`.
