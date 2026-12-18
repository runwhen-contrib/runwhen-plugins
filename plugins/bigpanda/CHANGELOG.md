# Changelog

## 0.2.0

- Declare the incident subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.1.2

- Use connector/connection terminology in plugin content. No permission changes.

## 0.1.1

- The webhook's setup step writes its body example with a space before the closing brace, so papi's template
  check doesn't read `}}` as an unmatched placeholder (papi refused 0.1.0's upload).

## 0.1.0

- New plugin for BigPanda (REST API v2.0: Environments and Incidents v2).
- Connector `bigpanda`: credential type `bigpanda/api-key` (`BIGPANDA_API_URL`, `BIGPANDA_ENVIRONMENT_ID`,
  `BIGPANDA_API_KEY`), auth method `api-key` (a User API key or Service Account key from a Secret, Vault or a
  file, plus the `apiUrl` and `environmentId` inputs). Permissions are `{resource: environments|incidents,
  access: view|full[, environment]}`; `check` probes `view` rules with one read each and reports `full`
  rules unverified.
- Discovery: `environment`, named by environment id, every 30 minutes.
- Event `incident.changed` (subject `incident`): a poll every minute down the newest-change-first search
  emits `created`, `updated` and `closed`; an optional Notifications Webhook v2 source re-fetches the
  incident it names. Match fields: severity, status, host, check, sourceSystem, incidentTag.
- Read-only skills: `bigpanda-incidents` (list-incidents, get-incident), `bigpanda-environments`
  (list-environments, get-environment) and the explore task `bigpanda-explore/api-get`.
- Required BigPanda permissions: View incidents on the connection's environment, Manage Environments (View).
