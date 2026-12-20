# Changelog

## 0.3.1

- `check` with no rules no longer passes when the default probe (`GET /api/v2/status`) answers 404 or 405: it
  reads alerts (matching nothing) instead, and fails with not_found when neither is served, permission_denied
  when alerts are refused. A refused or failed status probe already failed it.

## 0.3.0

- Breaking: auth method `basic` reads the keys `username` and `password` in place of one key, `credentials`,
  holding `<username>:<password>`. That one key was a workaround for papi holding one secret key per plugin
  connection; papi has taken per-field credential references since 468-platform#4567. Re-point an existing
  connection's reference at a Secret (or RunWhen store entries) with the two keys. The environment the auth script
  writes is unchanged, so tasks and fixtures are too.

## 0.2.0

- Declare the alert subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.1.0

- New plugin for Prometheus Alertmanager (API v2).
- Connector `alertmanager`: credential type `alertmanager/http` (`ALERTMANAGER_URL`, `ALERTMANAGER_AUTH_HEADER`), auth
  methods `basic` (one secret key, `credentials`, holding `<username>:<password>`), `bearer-token` (key
  `bearerToken`) and `none` (an open server; needs universal 1.1.3 or later), each with the inputs `serverUrl` and
  an optional `contextPath`. Permissions are API families (`{api: alerts}`: status, receivers, alerts, silences);
  `check` proves each with one cheap GET and returns the version and cluster status.
- Event `alert.firing` (subject `alert`, keyed by fingerprint): a state-diff poll of /api/v2/alerts every minute
  emits `created` when an alert starts firing unsuppressed and `closed` when it resolves. Match fields: alertname,
  severity, namespace, service, team, receiver, label (`name=value`). The webhook task `parse-notification`
  (Alertmanager's webhook_config payload) ships with fixtures; its source waits for papi to accept a webhook
  without a ref (D143).
- Read-only skills: `alertmanager-alerts` (list-alerts, list-groups), `alertmanager-silences` (list-silences,
  get-silence), `alertmanager-status` (get-status, with the running configuration as an artifact) and the
  explore task `alertmanager-explore/api-get`. No writes: silences are not created or expired.
