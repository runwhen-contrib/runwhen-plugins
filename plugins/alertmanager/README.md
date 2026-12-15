# Alertmanager

Connects RunWhen to a Prometheus Alertmanager through its API v2: agents react to alerts as they start firing
and resolve, and read alerts, alert groups, silences and the running configuration. Nothing in this plugin
writes to Alertmanager: no alert is posted and no silence is created or expired.

## Connect

Pick the auth method the server takes:

- `basic`: a user from Alertmanager's web config (`basic_auth_users`) or the proxy in front of it. Store one key,
  `credentials`, holding `<username>:<password>` (papi keeps one secret key per plugin connection).
- `bearer-token`: a token the proxy in front accepts, under the key `bearerToken`.
- `none`: an open server the runner reaches directly (`http://alertmanager-operated.monitoring:9093`); needs the
  universal runtime 1.1.3 or later.

Every method takes `serverUrl` (scheme and host only) and, when Alertmanager is served under a path,
`contextPath`. The check proves each API family with one cheap GET and returns the version and cluster status.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `alertmanager` | Basic, bearer-token or open connection; `check` probes each API family (`{api: alerts}` ...) |
| event | `alert.firing` | `created` when an alert starts firing unsilenced, `closed` when it resolves; a state-diff poll every minute |
| skill | `alertmanager-alerts` | `list-alerts` (matchers, state, receiver), `list-groups` |
| skill | `alertmanager-silences` | `list-silences`, `get-silence` (read only) |
| skill | `alertmanager-status` | `get-status`: cluster, version, uptime, receivers, the configuration (artifact) and its hash |
| skill | `alertmanager-explore` | `api-get`: one GET of an allow-listed `/api/v2` read path (explore task) |

The event's subject is the alert, keyed by its fingerprint. Subscriptions match on `alertname`, `severity`,
`namespace`, `service`, `team`, `receiver` (list) and `label` (every label as `name=value`, e.g.
`node=osl1-r07-gpu03`). `self` is always false.

Alertmanager's webhook (`webhook_config`) posts alerts in full, so its source has no `ref`; papi refuses such a
source until D143. The task that reads it (`parse-notification`) ships with fixtures, and `event.yaml` carries
the source block, commented, ready for when D143 lands.

## Develop

```
rwtask validate plugins/alertmanager
python -m pytest plugins/alertmanager/tests/unit -q
rwtask test connector-alertmanager --plugin-dir plugins/alertmanager     # also event-alertmanager-alert, alertmanager-alerts, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 215 (Alertmanager 0.28 behind kube-prometheus-stack)
in its healthy state and in the scenarios that fire alerts; the others are hand-written from Alertmanager's
documentation, which each file's header says.

## Not yet verified against a live Alertmanager

- A real web config or proxy in front (the 401/403 fixtures are the SUT's and hand-written), and the `none`
  method on a runtime with credential-free auth plans.
- Silences with content (the SUT has none; those fixtures are hand-written), inhibited alerts, an HA cluster's
  `settling` state.
- Webhook delivery (blocked on D143) and the poll against thousands of alerts (its cursor keeps 400 open alerts).
