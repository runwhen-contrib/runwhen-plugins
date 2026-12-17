# Changelog

## 0.2.0

- Declare the problem subject and its existing event identity field for the conversation v2 SDK. No permission changes.

## 0.1.2

- Use connector/connection terminology in plugin content. No permission changes.

## 0.1.1

- The problem notification's setup step writes its custom payload example with a space before the closing
  brace, so papi's template check doesn't read `}}` as an unmatched placeholder (papi refused 0.1.0's upload).

## 0.1.0

- New plugin for Dynatrace (Environment API v2, SaaS).
- Connector `dynatrace`: credential type `dynatrace/api-token` (`DT_ENVIRONMENT_URL`, `DT_API_TOKEN`), auth
  method `api-token` (an access token from a Secret, Vault or a file, plus the `environmentUrl` input).
  Permissions are token scopes (`{scope: problems.read}`); `check` reads the token's scopes with
  `POST /api/v2/apiTokens/lookup` and falls back to one read per scope where the lookup is missing.
- Discovery: `service` and `host`, named by entity ID, with `hosted_by` and `calls` edges from Smartscape,
  every 30 minutes; `entityFilter` and `maxItems` settings.
- Event `problem.changed` (subject `problem`): a poll every minute emits `created` and `closed`; an optional
  Custom integration problem notification adds `updated` for merges. Match fields: managementZone,
  severityLevel, impactLevel, tag, rootCauseEntityType.
- Read-only skills: `dynatrace-problems` (list-problems, get-problem), `dynatrace-entities` (find-entities,
  get-entity), `dynatrace-events` (list-events, get-event), `dynatrace-metrics` (list-metrics,
  query-metrics) and the explore task `dynatrace-explore/api-get`.
- Required token scopes: problems.read, entities.read, events.read, metrics.read.
