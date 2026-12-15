# Changelog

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
