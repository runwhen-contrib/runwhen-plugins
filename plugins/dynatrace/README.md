# Dynatrace

Connects RunWhen to a Dynatrace environment through the Environment API v2: agents read problems, monitored
entities, events and metrics, and react to problems as they open and close. Nothing in this plugin writes
to Dynatrace.

## Connect

1. In Dynatrace, open **Access tokens › Generate new token** and select the scopes `problems.read`,
   `entities.read`, `events.read` and `metrics.read`.
2. Store the token under the key `apiToken` in a Kubernetes Secret, a Vault path or a file.
3. Create a connection with the `api-token` method and the environment URL, scheme and host only
   (`https://<environment-id>.live.dynatrace.com`). The check reports each scope granted or denied.

Managed and ActiveGate URLs (`https://<host>/e/<environment-id>`) are not supported in 0.1.0.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `dynatrace` | Access-token connection; `check` reads the token's scopes (`apiTokens/lookup`) |
| discovery | `dynatrace` | `service` and `host` resources named by entity ID, `hosted_by` and `calls` edges |
| event | `problem.changed` | `created` and `closed` by polling every minute; `updated` on merges through an optional Custom integration problem notification |
| skill | `dynatrace-problems` | `list-problems`, `get-problem` (evidence, impact, comments) |
| skill | `dynatrace-entities` | `find-entities`, `get-entity` (properties, Smartscape relationships) |
| skill | `dynatrace-events` | `list-events`, `get-event` (deployments, config changes, restarts, availability) |
| skill | `dynatrace-metrics` | `list-metrics`, `query-metrics` |
| skill | `dynatrace-explore` | `api-get`: one GET of an allow-listed `/api/v2` read path (explore task) |

## Develop

```
rwtask validate plugins/dynatrace
python -m pytest plugins/dynatrace/tests/unit -q
rwtask test connector-dynatrace --plugin-dir plugins/dynatrace     # also discovery-dynatrace, event-dynatrace-problem, dynatrace-problems, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 212 (a simulated Dynatrace SaaS environment);
the others are hand-written from Dynatrace's documentation, which each file's header says.

## Not yet verified against a live Dynatrace environment

The fixtures cover these from the vendor's documentation; a real system may differ.

- The token lookup path of the check against a real environment (recorded against rw-sut only).
- A `denied` verdict from a real 403 (the SUT's only token has every scope the plugin uses).
- Webhook delivery: the Custom integration payload, the bearer header and the merge notifications.
- Behaviour against Managed (`/e/<id>` base path, assumption 2) and against rate limiting.
- The sync push of discovery to a real platform (`RW_SYNC_CREDENTIAL`).
