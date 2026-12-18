# Changelog

## 0.3.0

- Breaking: auth method `basic` reads the keys `username` and `password` in place of one key, `credentials`,
  holding `<username>:<password>`. That one key was a workaround for papi holding one secret key per plugin
  connection; papi has taken per-field credential references since 468-platform#4567. Re-point an existing
  connection's reference at a Secret (or RunWhen store entries) with the two keys. The environment the auth script
  writes is unchanged, so tasks and fixtures are too. `access-token` is unchanged.

## 0.2.0

- Declare the alarm subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.1.0

- New plugin for NVIDIA UFM Enterprise (REST API, 6.26).
- Connector `nvidia-ufm`: credential type `nvidia-ufm/rest` (`UFM_URL`, `UFM_API_URL`, `UFM_AUTH`,
  `UFM_VERIFY_TLS`), auth methods `access-token` (a UFM access token under the key `accessToken`, sent as
  `Authorization: Basic <token>` on /ufmRestV3) and `basic` (one key, `credentials`, holding
  `<username>:<password>`, on /ufmRest), both with the `ufmUrl` and `verifyTls` inputs. Permissions are REST
  routes and methods (`{route: /resources/ports, method: GET}`); `check` proves the credential with
  GET app/ufm_version and probes each declared GET route with one read that matches nothing.
- Discovery: `switch` and `host`, named by system GUID, with the `ufmSystem` (model, firmware, software,
  role, port count) and `ufmHealth` (state, severity, open alarms) facets and `connects_to` edges from UFM's
  links, every 30 minutes; `maxItems` setting.
- Event `alarm.changed` (subject `alarm`): a state-diff poll of GET app/alarms every minute emits `created`,
  `updated` (event count grew) and `closed`. Match fields: severity, objectType, objectName, systemName,
  alarmName, eventType.
- Read-only skills: `nvidia-ufm-systems` (list-systems, get-system), `nvidia-ufm-ports` (list-ports,
  get-port, list-unhealthy-ports), `nvidia-ufm-links` (list-links), `nvidia-ufm-events` (list-alarms,
  get-alarm, list-events), `nvidia-ufm-telemetry` (port-telemetry) and the explore task
  `nvidia-ufm-explore/api-get`.
- Required access: a Monitoring Only user (GET on /resources/systems, /resources/ports, /resources/links,
  /app/alarms, /app/events, /app/unhealthy_ports, /telemetry).
