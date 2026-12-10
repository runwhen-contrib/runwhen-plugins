# xMatters

Connects RunWhen to an xMatters (Everbridge) instance through the REST API v1: agents read the events
(alerts) xMatters sent, who they notified and how those people responded, the groups and who is on
call, and react to alerts as they start and end. Nothing in this plugin writes to xMatters.

## Connect

1. In xMatters, add a user with the role **REST Web Service User** (Users › Add User). To read who
   an event notified (user deliveries) and an event's audit trail, ask xMatters Support to add the
   `ability.act.HistoricalDataAccess` permission to one of its roles.
2. Store its user ID and password as one key, `credentials`, holding `<user ID>:<password>`, in a
   Kubernetes Secret, a Vault path or a file (the platform holds one key of a plugin's credential; the
   password may contain `:`). An API key works too: `x-api-key-<key>:<the key's secret>`.
3. Create a connection with the `basic` method and the instance URL, scheme and host only
   (`https://<company>.xmatters.com`; the plugin adds `/api/xm/1`). The `oauth-password` method trades
   the same user for a short-lived bearer token instead; it also takes the instance's OAuth client ID
   (Workflows › OAuth).

The check looks the user up (`GET /people/{username}?embed=roles`) and reports each resource rule
granted, denied (HTTP 403) or unverified with one small read.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `xmatters` | Basic (user or API key) or OAuth password-grant connection; `check` reads the user's roles and probes each resource |
| discovery | `xmatters` | `group` resources (on-call, broadcast and dynamic groups) named by id, with type, status, site and supervisors |
| event | `alert.changed` | `created`, `closed` and `deleted` for xMatters events, by a state-diff poll every minute; match by targeted group, form, workflow, priority, submitter |
| skill | `xmatters-events` | `list-events`, `get-event`, `list-event-deliveries` (who was notified, on which device, how they responded) |
| skill | `xmatters-groups` | `list-groups`, `get-group` (supervisors, members), `get-on-call` |
| skill | `xmatters-explore` | `api-get`: one GET of an allow-listed `/api/xm/1` read path (explore task) |

## Develop

```
rwtask validate plugins/xmatters
python -m pytest plugins/xmatters/tests/unit -q
rwtask test connector-xmatters --plugin-dir plugins/xmatters     # also discovery-xmatters, event-xmatters-alert, xmatters-events, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 212 (a simulated xMatters instance that
serves events and the OAuth token endpoint); the others are hand-written from the xMatters REST API
reference, which each file's header says.

## Not yet verified against a live xMatters instance

The fixtures cover these from the vendor's documentation; a real system may differ.

- `denied` verdicts from a narrower user (the SUT's one user can read everything it serves), and the
  historical-data permission's 403 on user-deliveries and audits.
- The person lookup with roles, groups, on-call, user deliveries and audits (rw-sut serves groups only).
- `embed=targetedRecipients` on `GET /events` (recorded before rw-sut served it, so the recorded
  fixtures carry an empty `targetedGroups`), and the form/plan/targetedRecipients filters.
- That `GET /people/{username}` resolves for a REST user whose web login differs from its user ID
  (the check then falls back to the credential's name).
- OAuth token lifetime against long tasks (discovery has a 600 s timeout; tokens last ~10-15 min).
