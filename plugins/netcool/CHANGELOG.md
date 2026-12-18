# Changelog

## 0.4.0

- Breaking: auth method `basic` reads the keys `username` and `password` again, in place of 0.2.0's one key,
  `credentials`, holding `<username>:<password>`. That one key was a workaround for papi holding one secret key
  per plugin connection; papi has taken per-field credential references since 468-platform#4567. Re-point an
  existing connection's reference at a Secret (or RunWhen store entries) with the two keys. The environment the
  auth script writes is unchanged, so tasks and fixtures are too.

## 0.3.0

- Declare the alert subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.2.0

- Auth method `basic` reads one secret key, `credentials`, holding `<username>:<password>`, in place of
  `username` and `password`. papi holds one key of a plugin connection's credential (`credentialRef.keys` is
  for its generic integration only, E_INPUT_KEYS), so 0.1.0's two-key credential could not be connected. The
  script splits on the first `:`; a password may contain one. Breaking: rewrite an existing Secret as one key.

## 0.1.0

- New plugin for IBM Tivoli Netcool/OMNIbus (ObjectServer HTTP REST interface, 8.1).
- Connector `netcool`: credential type `netcool/objectserver` (`NETCOOL_OBJECTSERVER_URL`, `NETCOOL_OBJECTSERVER`,
  `NETCOOL_USERNAME`, `NETCOOL_AUTH`), auth method `basic` (an ObjectServer user and password from a Secret, Vault or
  a file, plus the `objectserverUrl` and optional `objectserver` inputs). Permissions are object permissions per
  table (`{table: alerts.status, permission: select}`); `check` proves select with one zero-row read per table and
  reports writes unverified.
- No discovery: alerts.status is high-cardinality and the ObjectServer keeps no node inventory.
- Event `alert.changed` (subject `alert`, follow-ups on): created, updated (severity or acknowledgement), closed
  (cleared) and deleted, from a poll every minute on StateChange plus a cursor of the open alerts. Event
  `alert.escalated`: created when an open alert's severity rises. Match fields: severity, node, alertGroup,
  manager, location, service (all but severity pushed down).
- Read-only skills: `netcool-alerts` (list-alerts, get-alert) and the explore task `netcool-explore/query-table`.
- Required grants: SELECT on alerts.status (alerts.journal and alerts.details for the explore task's journal and
  details reads).
