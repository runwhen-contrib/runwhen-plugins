# ServiceNow

## Connecting

The `user` auth method is the default: one secret key, `credentials`, holding
`<username>:<password>` of a dedicated connection user (split on the first `:`, so the password may
contain one). `basic` takes the same user as two keys, `username` and `password`, and
`oauth-password` mints a token with the password grant; both need a credential with several keys,
which papi does not hold for a plugin connection yet.

## Finding prior fixes

`snow-ticket-ops/find-similar-incidents` searches Resolved and Closed incidents by keyword (short
description, description, close notes) and/or configuration item, and returns their close notes and
the KB numbers those cite. `snow-ticket-ops/search-knowledge` searches published `kb_knowledge`
articles. Both are encoded-query `LIKE` searches, so they work without the instance's text index.
The connection user needs read access to the knowledge bases teams record fixes in.

## Conversations

`conversations/work-notes` appends internal work notes on an existing incident. Its
`open` target is `{sys_id: <immutable incident ID>}`. Progress and final messages
are work notes; `incident.work_note` replies continue the same incident conversation.

`conversations/comments` is a separate customer-visible stream. It appends
comments and can notify the caller. It has no inbound reply event, and never treats
an internal work note as a customer reply. Administrators must configure this
conversation explicitly; the ticket agent uses the internal conversation through
`say` and cannot choose a customer-facing destination as a tool.

Both use the opaque key `instance-hostname/sys_id`. The SDK declaration is
`subjects.incident.key: [instance, sys_id]` on the connector. Events carry these fields at
the top level of their payload; conversation open tasks return them in `keyFields`.
The credential's canonical instance is authoritative; recorded tests supply a
synthetic `instance` setting. No plugin code parses a key from a different vendor.

Journal appends are non-idempotent. Work notes retain the existing reserved
operation correlation marker and reconcile a visible identical operation.
Customer comments contain no internal marker; a bounded preflight inventories up to 100
existing comment IDs before appending. Readback must match the intended text, incident
and connection user, and must have an ID absent from that inventory. An incomplete
inventory refuses before writing; ambiguous or delayed readback reports no created object. On an ambiguous append or delayed readback,
inspect the journal before retrying. There is no exactly-once guarantee.
The snapshot excludes known old entries; source visibility delays and simultaneous
identical posts by the same account can still prevent proving which append owns a new row.
Neither conversation edits an earlier journal entry; progress is another append.

## Upgrading to 1.0.0

The agent-facing `snow-ticket-ops/add-work-note` and `snow-ticket-ops/add-comment`
tasks are removed. Republish agents and subscriptions with the corresponding
conversation configured. Incident event subject keys now include the instance
hostname, so existing open incident subjects must be restarted with the new key.
`resolve-incident` and other field-changing operations remain skills with approval.

Offline fixtures are synthetic. Live vendor checks and deployment are separate
from these recorded SDK tests.

## Closed incidents

An incident event whose incident is Resolved, Closed or Canceled carries `resolution`: its state,
close code and close notes as text, cut to 2000 characters (omitted when the incident has neither a
close code nor close notes). RunWhen's learning runs read it as a closed case's reference answer.
