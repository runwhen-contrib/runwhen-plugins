# Changelog

## 0.2.0

- Declare the alert subject and its existing event identity field (`savedSearch`) for the conversation v2 SDK. No permission changes.
- Auth methods accept a Kubernetes Secret or the RunWhen store (the retired vault and file stores are removed).

## 0.1.0

- New plugin for Splunk Enterprise and Splunk Cloud (management REST API).
- Connector `splunk`: credential type `splunk/api` (`SPLUNK_URL`, `SPLUNK_AUTHORIZATION`, `SPLUNK_VERIFY_TLS`), auth
  methods `token` (an authentication token, key `token`, sent as Bearer) and `password` (key `credentials` holding
  `<username>:<password>`, sent as Basic), each with the `managementUrl` and `verifyTls` inputs. Permissions are Splunk capabilities
  (`{capability: search}`); `check` reads the identity's capabilities from `authentication/current-context`.
- Discovery: `index`, `saved-search` (named by its percent-encoded name) and `host` (hosts that sent events within
  `hostWindow`), with `searches` and `sends_to` edges, every 30 minutes; `maxItems`, `discoverHosts`, `hostWindow` and
  `searchTimeout` settings.
- Event `alert.fired` (subject `alert`, keyed by saved search): a poll of triggered alerts every minute emits
  `created`, `updated` and `closed`. Match fields: savedSearch, app, owner, severity.
- Read-only skills: `splunk-search` (search, the explore task), `splunk-alerts` (list-fired-alerts,
  get-alert-results), `splunk-saved-searches` (list-saved-searches, get-saved-search), `splunk-indexes`
  (list-indexes, index-activity) and `splunk-hosts` (list-hosts, host-activity).
- Capabilities used: search, get_metadata, schedule_search (all in Splunk's default `user` role).
