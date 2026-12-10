# BigPanda

Connects RunWhen to a BigPanda organization through the REST API v2.0: agents read incidents with the alerts
BigPanda correlated into them (hosts, checks, sources, incident tags, AI root cause) and environments, and
react to incidents as they open, change and resolve. Nothing in this plugin writes to BigPanda.

## Connect

1. In BigPanda, give a role **View incidents** on the environments RunWhen should read and **Manage
   Environments** at View, and assign it to a service account (or a user).
2. **Settings › API Keys › New key**: a Service Account Key (or User Key). Copy it; it is shown once.
3. Store the key under the key `apiKey` in a Kubernetes Secret, a Vault path or a file.
4. Create a connection with the `api-key` method, the API host (scheme and host only:
   `https://api.bigpanda.io`, or your region's host) and the id of the environment incident tasks read by
   default. The check probes each permission rule with one read; BigPanda cannot report a key's roles, so
   write-level rules are reported `unverified`.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `bigpanda` | API-key connection; `check` probes `environments` and `incidents` at `view` |
| discovery | `bigpanda` | `environment` resources named by environment id, with name, type and BPQL filter |
| event | `incident.changed` | `created`, `updated` and `closed` by polling the newest changes every minute; optional Notifications Webhook v2 source |
| skill | `bigpanda-incidents` | `list-incidents` (BPQL, folder, time window), `get-incident` (all alerts and tags) |
| skill | `bigpanda-environments` | `list-environments`, `get-environment` |
| skill | `bigpanda-explore` | `api-get`: one GET of an allow-listed `/resources/v2.0` read path (explore task) |

## Develop

```
rwtask validate plugins/bigpanda
python -m pytest plugins/bigpanda/tests/unit -q
rwtask test connector-bigpanda --plugin-dir plugins/bigpanda     # also discovery-bigpanda, event-bigpanda-incident, bigpanda-incidents, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 212 (a simulated BigPanda organization fed by
Netcool-forwarded Zabbix alerts); the others are hand-written from BigPanda's documentation, which each
file's header says.

## Not yet verified against a live BigPanda organization

The fixtures cover these from the vendor's documentation; a real system may differ.

- The real search answer's wrapper (`{"total", "items"}` in the SUT; not shown in the docs) and whether the
  incident carries `last_change` or only `changed_at`/`updated_at`. The client accepts a bare list or
  `items`/`incidents`, and reads all three time fields.
- What a 403 body and a 401 body look like, and whether an environment the key may not see answers 403 or 404.
- Whether `sort_by=last_change` is newest first (assumed; the SUT does it, the docs do not say).
- Whether `last_change` moves on comments, assignments and tag changes or only on alert/status changes (the
  poll emits `updated` for whatever moves it).
- The Notifications Webhook v2 body template and header, end to end.
- `denied` verdicts with a narrower key; a 401 from an expired key.
