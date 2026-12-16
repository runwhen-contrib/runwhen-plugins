# Prometheus

Connects RunWhen to a Prometheus server (or a querier that speaks its HTTP API v1: Thanos, Mimir, a managed
service) for reads: agents run PromQL, read alerts and rule health, check scrape targets, and get the health
signals of a GPU inference rack in one call. Nothing in this plugin writes to Prometheus.

## Connect

Pick the auth method the server takes:

- `basic`: a user from Prometheus's web config (`basic_auth_users`) or the proxy in front of it. Store one key,
  `credentials`, holding `<username>:<password>` (papi keeps one secret key per plugin connection).
- `bearer-token`: a token the proxy in front accepts (oauth2-proxy, kube-rbac-proxy, a gateway), under the key
  `bearerToken`.
- `none`: an open server the runner reaches directly (`http://prometheus-operated.monitoring:9090`); needs the
  universal runtime 1.1.3 or later.

Every method takes `serverUrl` (scheme and host only) and, when Prometheus is served under a path
(`--web.route-prefix`, a proxy path), `contextPath`. The check proves each API family a task needs with one
cheap GET and returns the server's build info.

## What it adds

| Kind | Name | What |
|---|---|---|
| connector | `prometheus` | Basic, bearer-token or open connection; `check` probes each API family (`{api: query}` ...) |
| discovery | `prometheus` | `job` resources (scrape jobs, from `up`), with targets, up and down |
| skill | `prometheus-query` | `instant-query`, `range-query` (bounded series and points, per-series summary), `list-metrics` |
| skill | `prometheus-alerts` | `list-alerts` (firing and pending), `list-rules` (group health, last evaluation errors) |
| skill | `prometheus-targets` | `list-targets` (per job up/down, last error, scrape duration) |
| skill | `prometheus-ai-factory` | `health-signals`: GPU XID and allocatable, BNK TMM CPU/idle/drops/5xx, F5 EPP hit ratio, Dynamo TTFT and queue, Hubble policy drops, InfiniBand errors and flaps |
| skill | `prometheus-explore` | `api-get`: one GET of an allow-listed `/api/v1` read path (explore task) |

Permissions are API families: `status`, `query`, `series`, `metadata`, `rules`, `alerts`, `targets`. Prometheus
itself has no roles; a proxy or a querier that does not serve a path narrows them, and the check says which.

No event source: alerts are better consumed from Alertmanager (the `alertmanager` plugin's `alert.firing`).

## Develop

```
rwtask validate plugins/prometheus
python -m pytest plugins/prometheus/tests/unit -q
rwtask test connector-prometheus --plugin-dir plugins/prometheus     # also discovery-prometheus, prometheus-query, ...
```

Fixtures named `sut-*` were recorded against rw-sut topology 215 (a kube-prometheus-stack Prometheus over an AI
factory rack) in its healthy state and in the scenarios each skill diagnoses; the others are hand-written from
the vendors' documentation, which each file's header says.

## Not yet verified against a live Prometheus

- A real web config, oauth2-proxy or kube-rbac-proxy in front (the 401/403 fixtures are the SUT's and
  hand-written), and the `none` method on a runtime with credential-free auth plans.
- `denied` verdicts from a proxy that refuses some paths, and the 404s of Thanos, Mimir or managed queriers.
- Native histograms, `limit` and `exclude_alerts` on older servers (they ignore unknown parameters), very large
  answers (curl stops at 50 MiB).
- The AI-factory signals' metric names against real DCGM, BNK OTEL, F5 EPP, Dynamo and Hubble exporters (they
  follow the topology's estate conventions).
