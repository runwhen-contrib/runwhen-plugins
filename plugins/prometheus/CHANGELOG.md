# Changelog

## 0.2.1

- `check` with no rules fails with not_found when the default probe (`GET /api/v1/query`) answers 404 or
  405, instead of passing: nothing else proves the connection. A refused or failed probe already failed it.

## 0.2.0

- Breaking: auth method `basic` reads the keys `username` and `password` in place of one key, `credentials`,
  holding `<username>:<password>`. That one key was a workaround for papi holding one secret key per plugin
  connection; papi has taken per-field credential references since 468-platform#4567. Re-point an existing
  connection's reference at a Secret (or RunWhen store entries) with the two keys. The environment the auth script
  writes is unchanged, so tasks and fixtures are too.

## 0.1.0

- New plugin for Prometheus (HTTP API v1): Prometheus, and the queriers that speak its API.
- Connector `prometheus`: credential type `prometheus/http` (`PROMETHEUS_URL`, `PROMETHEUS_AUTH_HEADER`), auth
  methods `basic` (one secret key, `credentials`, holding `<username>:<password>`), `bearer-token` (key
  `bearerToken`) and `none` (an open server; needs universal 1.1.3 or later), each with the inputs `serverUrl` and
  an optional `contextPath`. Permissions are API families (`{api: query}`: status, query, series, metadata,
  rules, alerts, targets); `check` proves each with one cheap GET and returns the server's build info.
- Discovery: `job` (the scrape job), named by the job, from `count by (job) (up)` and `sum by (job) (up)`,
  every 30 minutes, with the facet `promJobTargets` (targets, up, down).
- Read-only skills: `prometheus-query` (instant-query, range-query, list-metrics), `prometheus-alerts`
  (list-alerts, list-rules), `prometheus-targets` (list-targets), `prometheus-ai-factory` (health-signals: GPU,
  BNK TMM, F5 EPP, Dynamo, Hubble and InfiniBand signals with threshold settings) and the explore task
  `prometheus-explore/api-get`.
